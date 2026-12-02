"""Export a RoboHome Blender scene with full PBR material channels for OVRTX rendering.

Usage:
  blender --background scene.blend --python src/export_pbr_scene.py -- <out_dir> \
      [--arch-max-tex 2048] [--max-tex 1024] [--write-png]

Writes:
  <out>/meshes/mNNNN_S.obj   world-space triangles per (object, material slot)
  <out>/textures/*.npy       sRGB base colour arrays and linear roughness/normal/metallic arrays
                             (writes *.png alongside when --write-png is passed)
  <out>/export.json          per-part metadata, full PBR material channels, lights, and empties

The source .blend file is opened read-only and never modified.
"""
from __future__ import annotations

import argparse
import json
import os
import struct
import sys
import uuid
import zlib
from pathlib import Path

import bpy
import numpy as np
from mathutils import Euler, Vector

SKIP_COLLECTIONS = {'99_Collision_Proxies'}
ARCH_COLLECTIONS = {'01_Floors', '02_Walls_Lower', '07_Ceiling_TopPlate'}


def _write_png(path: Path, rgb: np.ndarray) -> None:
    h, w, _ = rgb.shape
    raw = b''.join(b'\x00' + rgb[y].tobytes() for y in range(h))

    def chunk(tag: bytes, data: bytes) -> bytes:
        return struct.pack('>I', len(data)) + tag + data + struct.pack('>I', zlib.crc32(tag + data) & 0xFFFFFFFF)

    ihdr = struct.pack('>IIBBBBB', w, h, 8, 2, 0, 0, 0)
    Path(path).write_bytes(
        b'\x89PNG\r\n\x1a\n' + chunk(b'IHDR', ihdr) + chunk(b'IDAT', zlib.compress(raw, 4)) + chunk(b'IEND', b'')
    )


def _upstream(sock, kind: str, depth: int = 0):
    """Return the first upstream shader node of type `kind` feeding `sock`."""
    if not sock.is_linked or depth > 8:
        return None
    node = sock.links[0].from_node
    if node.type == kind:
        return node
    for inp in node.inputs:
        found = _upstream(inp, kind, depth + 1)
        if found is not None:
            return found
    return None


def _extract_mapping(tex_node):
    mp = _upstream(tex_node.inputs['Vector'], 'MAPPING')
    mapping = None
    if mp is not None:
        mapping = dict(
            type=mp.vector_type,
            loc=list(mp.inputs['Location'].default_value),
            rot=list(mp.inputs['Rotation'].default_value),
            scale=list(mp.inputs['Scale'].default_value),
        )
    uv = 'mesh'
    if _upstream(tex_node.inputs['Vector'], 'NEW_GEOMETRY') is not None:
        uv = 'position'
    elif (tc := _upstream(tex_node.inputs['Vector'], 'TEX_COORD')) is not None:
        used = [o.name for o in tc.outputs if o.is_linked]
        uv = 'mesh' if used == ['UV'] else 'coord:' + ','.join(used)
    return uv, mapping, tex_node.projection, tex_node.extension


def _apply_mapping(vec: np.ndarray, mp: dict | None) -> np.ndarray:
    """Apply a Blender Mapping node (POINT/TEXTURE/VECTOR)."""
    if mp is None:
        return vec
    rot = np.array(Euler(mp['rot'], 'XYZ').to_matrix())
    scale = np.array(mp['scale'])
    loc = np.array(mp['loc'])
    if mp['type'] == 'TEXTURE':
        return ((vec - loc) @ rot) / np.where(scale == 0, 1, scale)
    return (vec * scale) @ rot.T + (loc if mp['type'] == 'POINT' else 0)


def main(argv=None) -> int:
    if argv is None:
        argv = sys.argv[sys.argv.index('--') + 1:] if '--' in sys.argv else sys.argv[1:]
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('out', type=Path, help='output directory for meshes, textures, and export.json')
    ap.add_argument('--arch-max-tex', type=int, default=2048, help='max texture size for floors, walls, and ceilings')
    ap.add_argument('--max-tex', type=int, default=1024, help='max texture size for furniture and props')
    ap.add_argument('--write-png', action='store_true', help='also write PNG files alongside .npy arrays')
    ap.add_argument('--binary-only', action='store_true', help='write compact binary .npz meshes only (skip slow ASCII .obj)')
    args = ap.parse_args(argv)

    out = args.out
    out.mkdir(parents=True, exist_ok=True)
    if not args.binary_only:
        (out / 'meshes').mkdir(parents=True, exist_ok=True)
    (out / 'textures').mkdir(exist_ok=True)
    bin_meshes: dict[str, np.ndarray] = {}

    deps = bpy.context.evaluated_depsgraph_get()
    images: dict[str, dict | None] = {}

    def save_image(img, *, is_color: bool = True, max_tex: int = 1024):
        key = f"{img.name}|{'srgb' if is_color else 'raw'}|{int(max_tex)}"
        if key in images:
            return images[key]
        try:
            w, h = img.size
            if w and h:
                im = img.copy()
                span = max(w, h)
                if span > max_tex:
                    im.scale(max(1, round(w * max_tex / span)), max(1, round(h * max_tex / span)))
                W, H = im.size
                px = np.empty(W * H * 4, np.float32)
                im.pixels.foreach_get(px)
                px = px.reshape(H, W, 4)[::-1].copy()
                space = img.colorspace_settings.name
                if is_color and (img.is_float or 'Linear' in space):
                    c = np.clip(px[:, :, :3], 0, 1)
                    px[:, :, :3] = np.where(c <= 0.0031308, 12.92 * c, 1.055 * c ** (1 / 2.4) - 0.055)
                name = f't{len(images):03d}.png'
                arr = (np.clip(px[:, :, :3], 0, 1) * 255 + 0.5).astype(np.uint8)
                np.save(out / 'textures' / (name[:-4] + '.npy'), arr)
                if args.write_png:
                    _write_png(out / 'textures' / name, arr)
                mean = px.reshape(-1, 4).mean(0).tolist()
                bpy.data.images.remove(im)
                images[key] = dict(
                    file=name, mean=mean, size=[W, H], orig_size=[w, h], colorspace=space, is_color=is_color,
                )
                return images[key]
        except Exception as exc:
            print('IMAGE FAILED', img.name, exc, flush=True)
        images[key] = None
        return None

    def extract_material(mat, *, is_arch: bool = False) -> dict:
        max_tex = args.arch_max_tex if is_arch else args.max_tex
        m = dict(
            name=mat.name if mat else None,
            rgba=[0.7, 0.7, 0.7, 1.0],
            roughness=0.6,
            metallic=0.0,
            transmission=0.0,
            emission=[0.0, 0.0, 0.0],
            emission_strength=0.0,
            texture=None,
            roughness_texture=None,
            normal_texture=None,
            normal_strength=1.0,
            metallic_texture=None,
            uv='mesh',
            mapping=None,
        )
        if mat is None or not mat.node_tree:
            return m
        bs = next((n for n in mat.node_tree.nodes if n.type == 'BSDF_PRINCIPLED'), None)
        if bs is None:
            return m
        m['rgba'] = [float(v) for v in bs.inputs['Base Color'].default_value]
        m['rgba'][3] = float(bs.inputs['Alpha'].default_value)
        m['roughness'] = float(bs.inputs['Roughness'].default_value)
        m['metallic'] = float(bs.inputs['Metallic'].default_value)
        if 'Transmission Weight' in bs.inputs:
            m['transmission'] = float(bs.inputs['Transmission Weight'].default_value)
        if 'Emission Color' in bs.inputs:
            m['emission'] = [float(v) for v in bs.inputs['Emission Color'].default_value][:3]
        if 'Emission Strength' in bs.inputs:
            m['emission_strength'] = float(bs.inputs['Emission Strength'].default_value)

        primary_tex = None
        tex = _upstream(bs.inputs['Base Color'], 'TEX_IMAGE')
        if tex is not None and tex.image is not None:
            saved = save_image(tex.image, is_color=True, max_tex=max_tex)
            if saved:
                m['texture'] = saved['file']
                m['texture_mean'] = saved['mean']
                primary_tex = tex

        rtex = _upstream(bs.inputs['Roughness'], 'TEX_IMAGE')
        if rtex is not None and rtex.image is not None:
            saved = save_image(rtex.image, is_color=False, max_tex=max_tex)
            if saved:
                m['roughness_texture'] = saved['file']
                if primary_tex is None:
                    primary_tex = rtex

        ntex = _upstream(bs.inputs['Normal'], 'TEX_IMAGE')
        if ntex is not None and ntex.image is not None:
            saved = save_image(ntex.image, is_color=False, max_tex=max_tex)
            if saved:
                m['normal_texture'] = saved['file']
                nmap = _upstream(bs.inputs['Normal'], 'NORMAL_MAP')
                if nmap is not None and 'Strength' in nmap.inputs:
                    m['normal_strength'] = float(nmap.inputs['Strength'].default_value)
                if primary_tex is None:
                    primary_tex = ntex

        mtex = _upstream(bs.inputs['Metallic'], 'TEX_IMAGE')
        if mtex is not None and mtex.image is not None:
            saved = save_image(mtex.image, is_color=False, max_tex=max_tex)
            if saved:
                m['metallic_texture'] = saved['file']
                if primary_tex is None:
                    primary_tex = mtex

        if primary_tex is not None:
            uv, mapping, proj, ext = _extract_mapping(primary_tex)
            m['uv'] = uv
            m['mapping'] = mapping
            m['projection'] = proj
            m['extension'] = ext
        return m

    parts, skipped = [], []
    objs = [o for o in bpy.context.scene.objects if o.type == 'MESH']
    for oi, obj in enumerate(objs):
        cols = [c.name for c in obj.users_collection]
        is_arch = bool(ARCH_COLLECTIONS & set(cols))
        info = dict(
            object=obj.name,
            entity=obj.get('entity_id'),
            asset=obj.get('asset_id'),
            collections=cols,
            parent=obj.parent.name if obj.parent else None,
            hide_render=bool(obj.hide_render),
            render_visible=str(obj.get('render_visible', '')),
            kind=str(obj.get('kind', '')),
            geometry_role=str(obj.get('geometry_role', '')),
        )
        if SKIP_COLLECTIONS & set(cols) or obj.hide_render:
            skipped.append(info)
            continue
        ev = obj.evaluated_get(deps)
        me = ev.to_mesh()
        me.calc_loop_triangles()
        nt = len(me.loop_triangles)
        if nt == 0:
            ev.to_mesh_clear()
            skipped.append(dict(info, why='empty'))
            continue

        mat_w = np.array(obj.matrix_world)
        co = np.empty(len(me.vertices) * 3, np.float32)
        me.vertices.foreach_get('co', co)
        co = co.reshape(-1, 3).astype(np.float64)
        world = co @ mat_w[:3, :3].T + mat_w[:3, 3]
        tl = np.empty(nt * 3, np.int32)
        me.loop_triangles.foreach_get('loops', tl)
        tv = np.empty(nt * 3, np.int32)
        me.loop_triangles.foreach_get('vertices', tv)
        tm = np.empty(nt, np.int32)
        me.loop_triangles.foreach_get('material_index', tm)
        try:
            cn = np.empty(len(me.loops) * 3, np.float32)
            me.corner_normals.foreach_get('vector', cn)
            cn = cn.reshape(-1, 3)[tl]
        except Exception:
            cn = np.empty(nt * 9, np.float32)
            me.loop_triangles.foreach_get('split_normals', cn)
            cn = cn.reshape(-1, 3)
        norm_m = np.linalg.inv(mat_w[:3, :3]).T
        cn = cn.astype(np.float64) @ norm_m.T
        cn /= np.maximum(np.linalg.norm(cn, axis=1, keepdims=True), 1e-12)
        flip = np.linalg.det(mat_w[:3, :3]) < 0

        uvl = me.uv_layers.active
        if uvl is not None:
            uv = np.empty(len(me.loops) * 2, np.float32)
            uvl.data.foreach_get('uv', uv)
            uv = uv.reshape(-1, 2)[tl].astype(np.float64)
        else:
            uv = None

        pos = world[tv]
        mats = list(me.materials)
        for slot in sorted(set(tm.tolist())):
            sel = np.repeat(tm == slot, 3)
            p = pos[sel]
            n = cn[sel]
            m = extract_material(mats[slot] if slot < len(mats) else None, is_arch=is_arch)
            has_any_tex = any(m.get(k) for k in ('texture', 'roughness_texture', 'normal_texture', 'metallic_texture'))
            if has_any_tex and m['uv'] == 'position':
                v = _apply_mapping(p, m['mapping'])
                if m.get('projection') == 'BOX':
                    a = np.abs(n).argmax(1)
                    t = np.where((a == 0)[:, None], v[:, [1, 2]], np.where((a == 1)[:, None], v[:, [0, 2]], v[:, [0, 1]]))
                else:
                    t = v[:, :2]
            elif has_any_tex and uv is not None and m['uv'] == 'mesh':
                t = uv[sel]
                if m['mapping'] is not None:
                    t = _apply_mapping(np.c_[t, np.zeros(len(t))], m['mapping'])[:, :2]
            elif has_any_tex:
                a = np.abs(n).argmax(1)
                t = np.where((a == 0)[:, None], p[:, [1, 2]], np.where((a == 1)[:, None], p[:, [0, 2]], p[:, [0, 1]]))
            else:
                t = None

            rows = np.c_[p, n] if t is None else np.c_[p, n, t]
            uq, inv = np.unique(np.round(rows, 6), axis=0, return_inverse=True)
            faces = inv.reshape(-1, 3) + 1
            if flip:
                faces = faces[:, ::-1]
            faces = faces[(faces[:, 0] != faces[:, 1]) & (faces[:, 1] != faces[:, 2]) & (faces[:, 0] != faces[:, 2])]
            if len(faces) == 0:
                continue

            name = f'm{oi:04d}_{slot}.obj'
            stem = name[:-4]
            bin_meshes[f'{stem}__v'] = np.ascontiguousarray(uq[:, :3], dtype=np.float32)
            bin_meshes[f'{stem}__vn'] = np.ascontiguousarray(uq[:, 3:6], dtype=np.float32)
            if t is not None:
                bin_meshes[f'{stem}__vt'] = np.ascontiguousarray(uq[:, 6:8], dtype=np.float32)
            bin_meshes[f'{stem}__f'] = np.ascontiguousarray(faces - 1, dtype=np.int32)
            if not args.binary_only:
                with (out / 'meshes' / name).open('w', encoding='utf-8') as fh:
                    np.savetxt(fh, uq[:, :3], fmt='v %.6f %.6f %.6f')
                    if t is not None:
                        np.savetxt(fh, uq[:, 6:8], fmt='vt %.6f %.6f')
                    np.savetxt(fh, uq[:, 3:6], fmt='vn %.5f %.5f %.5f')
                    if t is not None:
                        np.savetxt(
                            fh,
                            np.c_[
                                faces[:, 0], faces[:, 0], faces[:, 0],
                                faces[:, 1], faces[:, 1], faces[:, 1],
                                faces[:, 2], faces[:, 2], faces[:, 2],
                            ],
                            fmt='f %d/%d/%d %d/%d/%d %d/%d/%d',
                        )
                    else:
                        np.savetxt(
                            fh,
                            np.c_[faces[:, 0], faces[:, 0], faces[:, 1], faces[:, 1], faces[:, 2], faces[:, 2]],
                            fmt='f %d//%d %d//%d %d//%d',
                        )
            parts.append(
                dict(
                    info,
                    file=None if args.binary_only else name,
                    bin_key=stem,
                    slot=int(slot),
                    material=m,
                    lo=p.min(0).tolist(),
                    hi=p.max(0).tolist(),
                    triangles=int(len(faces)),
                    vertices=int(len(uq)),
                )
            )
        ev.to_mesh_clear()
        if oi % 50 == 0:
            print('exported', oi, '/', len(objs), flush=True)

    npz_path = out / 'meshes_bin.npz'
    tmp_npz = out / f'.meshes_bin.{os.getpid()}.{uuid.uuid4().hex[:8]}.tmp.npz'
    try:
        np.savez(tmp_npz, **bin_meshes)
        os.replace(tmp_npz, npz_path)
    finally:
        if tmp_npz.exists():
            tmp_npz.unlink(missing_ok=True)

    lights = [
        dict(
            name=o.name,
            type=o.data.type,
            pos=list(o.matrix_world.translation),
            energy=o.data.energy,
            color=list(o.data.color),
            size=getattr(o.data, 'size', None),
            size_y=getattr(o.data, 'size_y', None),
            shape=getattr(o.data, 'shape', None),
            dir=list(o.matrix_world.to_3x3() @ Vector((0, 0, -1))),
        )
        for o in bpy.context.scene.objects
        if o.type == 'LIGHT'
    ]
    empties = [
        dict(name=o.name, pos=list(o.matrix_world.translation), props={k: str(o[k]) for k in o.keys()})
        for o in bpy.context.scene.objects
        if o.type == 'EMPTY'
    ]
    payload = dict(
        source=Path(bpy.data.filepath).name if bpy.data.filepath else '',
        mesh_format='npz' if args.binary_only else 'obj+npz',
        parts=parts,
        skipped=skipped,
        lights=lights,
        empties=empties,
        images=images,
    )
    (out / 'export.json').write_text(json.dumps(payload, indent=1), encoding='utf-8')
    print(
        'EXPORTED parts', len(parts),
        'skipped', len(skipped),
        'triangles', sum(p['triangles'] for p in parts),
        'textures', sum(v is not None for v in images.values()),
        flush=True,
    )
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
