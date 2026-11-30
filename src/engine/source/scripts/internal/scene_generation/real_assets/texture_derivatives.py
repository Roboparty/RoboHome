"""Decode embedded BasisU/KTX2 textures without changing GLB geometry/material slots.

Original assets are read-only. Derivatives have content/provenance receipts and
must still pass the normal Blender geometry/material preparation and saved scene
checks. No extension is stripped without decoding the referenced image first.
"""
from __future__ import annotations

import copy
import hashlib
import io
import json
import os
from pathlib import Path
import struct
import subprocess
import tempfile

from stage_checkpoint import HashMemo, atomic_json, fingerprint, subprocess_timeout

SCHEMA = 'rhg.glb_texture_transcode.v1'
_HASHES = HashMemo()
KTX2 = b'\xabKTX 20\xbb\r\n\x1a\n'


def glb_document(path):
    with Path(path).open('rb') as stream:
        header = stream.read(20)
        if len(header) != 20:
            raise ValueError('truncated GLB header')
        magic, version, total, length, kind = struct.unpack('<5I', header)
        if magic != 0x46546c67 or version != 2 or kind != 0x4e4f534a or length > 64*1024*1024:
            raise ValueError('unsupported GLB container')
        return json.loads(stream.read(length)), 20+length


def plan_candidates(candidates, cache_dir, decoder):
    if not decoder or not Path(decoder).is_file():
        return candidates, {'schema':SCHEMA,'decoder_available':False,'planned_count':0}
    decoder = Path(decoder).resolve()
    identity = {'schema':SCHEMA,'decoder_sha256':_HASHES.digest(decoder),
                'implementation_sha256':_HASHES.digest(__file__)}
    planned = 0
    for row in candidates:
        source = Path(row.get('canonical_path') or '')
        if source.suffix.lower() != '.glb' or not source.is_file():
            continue
        if row.get('runtime_path') and Path(row['runtime_path']) != source:
            continue
        try:
            doc, _ = glb_document(source)
        except (OSError,ValueError,struct.error):
            continue  # The ordinary source importer records the malformed entry.
        if not any('KHR_texture_basisu' in texture.get('extensions',{}) for texture in doc.get('textures',[])):
            continue
        stat = source.stat()
        source_stat = [stat.st_dev,stat.st_ino,stat.st_size,stat.st_mtime_ns,stat.st_ctime_ns]
        key = fingerprint({**identity,'source_path':str(source.resolve()),'source_stat':source_stat})
        target = Path(cache_dir) / key / 'texture_decoded.glb'
        row['texture_derivative_plan'] = {**identity,'source_path':str(source),'source_stat':source_stat,
            'decoder':str(decoder),'target':str(target),'receipt':str(target.with_suffix('.json'))}
        row['runtime_path'] = str(target)
        row['runtime_provenance'] = 'hash_bound_ktx2_rgba32_decode_geometry_and_material_bindings_preserved'
        planned += 1
    return candidates, {**identity,'decoder_available':True,'decoder':str(decoder),'planned_count':planned,
                        'conversion_policy':'selected_sources_and_bounded_preparation_alternatives_only'}


def _decode_image(data, decoder, directory):
    if data[:12] != KTX2 or len(data) < 48:
        raise ValueError('KHR_texture_basisu image is not a valid KTX2 header')
    _, _, width, height, depth, layers, faces, levels, _ = struct.unpack_from('<9I',data,12)
    if depth > 1 or layers > 1 or faces != 1 or not width or not height:
        raise ValueError('Only ordinary 2D KTX2 images are supported')
    if width*height > 64*1024*1024:
        raise ValueError('KTX2 texture exceeds the declared 64-megapixel preparation budget')
    src = directory/'image.ktx2'
    src.write_bytes(data)
    command = [str(decoder),'-unpack','-file',str(src),'-no_ktx']
    process = subprocess.run(command,cwd=directory,capture_output=True,text=True,
                             timeout=subprocess_timeout('RHG_TEXTURE_DECODE_TIMEOUT_S'))
    (directory/'decoder.log').write_text(process.stdout+'\n'+process.stderr)
    if process.returncode:
        raise ValueError('Basis Universal decode failed: '+(process.stderr or process.stdout)[-1200:])
    # RGBA32 is the direct uncompressed output, not a second lossy GPU-format
    # transcode. Select mip 0, face 0, layer 0, retaining alpha and encoded values.
    matches = list(directory.glob('*_unpacked_rgba_RGBA32_level_0_face_0_layer0000.png'))
    if len(matches) != 1:
        raise ValueError('Decoder did not produce exactly one base-level RGBA32 PNG')
    png = matches[0].read_bytes()
    from PIL import Image
    with Image.open(io.BytesIO(png)) as image:
        image.load()
        if image.size != (width,height) or image.mode not in ('RGB','RGBA'):
            raise ValueError('Decoded image dimensions/channels do not match KTX2')
        pixels_hash = hashlib.sha256(image.convert('RGBA').tobytes()).hexdigest()
    return png, {'source_ktx2_sha256':hashlib.sha256(data).hexdigest(),
                 'decoded_png_sha256':hashlib.sha256(png).hexdigest(),
                 'decoded_rgba_sha256':pixels_hash,'size':[width,height],'source_levels':levels,
                 'runtime_level':'base_level_with_Blender_generated_mipmaps',
                 'color_policy':'no_gamma_conversion_no_channel_remapping_no_y_flip'}


def ensure_runtime(candidate):
    plan = candidate.get('texture_derivative_plan')
    if not plan:
        return candidate
    source, target, receipt_path = map(Path,(plan['source_path'],plan['target'],plan['receipt']))
    stat = source.stat()
    if [stat.st_dev,stat.st_ino,stat.st_size,stat.st_mtime_ns,stat.st_ctime_ns] != plan['source_stat']:
        raise ValueError('Source asset changed after texture retrieval')
    source_hash = _HASHES.digest(source)
    decoder_hash = _HASHES.digest(plan['decoder'])
    if decoder_hash != plan['decoder_sha256']:
        raise ValueError('Texture decoder changed after candidate retrieval')
    if target.is_file() and receipt_path.is_file():
        receipt = json.loads(receipt_path.read_text())
        if (receipt.get('source_sha256') == source_hash and receipt.get('decoder_sha256') == decoder_hash
                and receipt.get('implementation_sha256') == plan['implementation_sha256']
                and receipt.get('runtime_sha256') == _HASHES.digest(target)):
            candidate['source_derivation_provenance'] = receipt
            candidate['runtime_sha256'] = receipt['runtime_sha256']
            return candidate
    raw = source.read_bytes()
    original, offset = glb_document(source)
    if len(original.get('buffers',[])) != 1 or original['buffers'][0].get('uri'):
        raise ValueError('Texture conversion requires one embedded GLB buffer')
    length, kind = struct.unpack_from('<II',raw,offset)
    if kind != 0x004e4942 or offset+8+length > len(raw):
        raise ValueError('GLB binary chunk is missing or truncated')
    binary = raw[offset+8:offset+8+length]
    output = bytearray(binary)
    doc = copy.deepcopy(original)
    indices = sorted({texture['extensions']['KHR_texture_basisu']['source']
                      for texture in doc.get('textures',[]) if 'KHR_texture_basisu' in texture.get('extensions',{})})
    target.parent.mkdir(parents=True,exist_ok=True)
    decoded = []
    for index in indices:
        image = doc['images'][index]
        if image.get('mimeType') not in (None,'image/ktx2') or 'bufferView' not in image:
            raise ValueError('BasisU conversion supports embedded KTX2 images only')
        view = original['bufferViews'][image['bufferView']]
        if view.get('buffer',0) != 0:
            raise ValueError('Image refers to a different buffer')
        start,end = view.get('byteOffset',0),view.get('byteOffset',0)+view['byteLength']
        if start < 0 or end > len(binary):
            raise ValueError('KTX2 buffer view is outside the source binary')
        with tempfile.TemporaryDirectory(prefix='decode_',dir=target.parent) as temporary:
            png, proof = _decode_image(binary[start:end],plan['decoder'],Path(temporary))
        output.extend(b'\0'*(-len(output)%4))
        view_index = len(doc['bufferViews'])
        doc['bufferViews'].append({'buffer':0,'byteOffset':len(output),'byteLength':len(png)})
        output.extend(png)
        image.update(bufferView=view_index,mimeType='image/png')
        image.pop('uri',None)
        decoded.append({'image_index':index,**proof})
    for texture in doc.get('textures',[]):
        extensions = texture.get('extensions',{})
        basis = extensions.pop('KHR_texture_basisu',None)
        if basis is not None:
            texture['source'] = basis['source']
        if not extensions:
            texture.pop('extensions',None)
    for key in ('extensionsUsed','extensionsRequired'):
        if key in doc:
            doc[key] = [value for value in doc[key] if value != 'KHR_texture_basisu']
            if not doc[key]:
                doc.pop(key)
    output.extend(b'\0'*(-len(output)%4))
    doc['buffers'][0]['byteLength'] = len(output)
    geometric_keys = ('accessors','meshes','nodes','scenes','skins','animations','samplers','materials')
    if any(doc.get(key) != original.get(key) for key in geometric_keys) or output[:len(binary)] != binary:
        raise ValueError('Texture conversion changed geometry or material channel bindings')
    encoded = json.dumps(doc,separators=(',',':'),ensure_ascii=False).encode()
    encoded += b' '*(-len(encoded)%4)
    result = (struct.pack('<III',0x46546c67,2,12+8+len(encoded)+8+len(output))
              +struct.pack('<II',len(encoded),0x4e4f534a)+encoded
              +struct.pack('<II',len(output),0x004e4942)+output)
    temporary = target.with_suffix('.'+str(os.getpid())+'.tmp')
    temporary.write_bytes(result)
    temporary.replace(target)
    receipt = {'schema':SCHEMA,'source_path':str(source),'source_sha256':source_hash,
               'runtime_path':str(target),'runtime_sha256':hashlib.sha256(result).hexdigest(),
               'decoder_sha256':decoder_hash,'implementation_sha256':plan['implementation_sha256'],
               'decoded_images':decoded,'geometry_prefix_sha256':hashlib.sha256(binary).hexdigest(),
               'geometry_accessors_meshes_nodes_unchanged':True,'materials_samplers_channel_indices_unchanged':True,
               'source_file_modified':False,'formal_acceptance_promoted':False,
               'scope':'texture_encoding_conversion_requires_normal_Blender_preparation'}
    atomic_json(receipt_path,receipt)
    candidate['source_derivation_provenance'] = receipt
    candidate['runtime_sha256'] = receipt['runtime_sha256']
    return candidate
