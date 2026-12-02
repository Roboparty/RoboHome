"""Gym-Anything-aligned multiphysics simulation engine for RoboHome scenes.

Consumes a RoboHome simulation package (`sim_manifest.json` + `home_sim.xml` / `scene_physics.usdc`)
and executes all five physical simulation modalities aligned with Gym-Anything (Newton 1.5 + Warp 1.16
+ MuJoCo 3.11) directly inside the generated scene's rooms, support surfaces, and multiphysics ROIs:

  1. `rigid`     — Newton 1.5 `SolverMuJoCo` (or MuJoCo 3.x) whole-home rigid bodies, hinged door
                   actuation sweeps, and dynamic tabletop clutter settling.
  2. `cloth`     — Newton 1.5 `SolverVBD` GPU cloth solver (draping a woven towel over a tabletop
                   bowl collider + pinned-top window curtain sway under indoor breeze).
  3. `softbody`  — Newton 1.5 `SolverVBD` GPU volumetric tetrahedral Stable Neo-Hookean FEM
                   (deformable pillow/cushion/sponge impact and elastic recovery on bed/tabletop ROI).
  4. `granular`  — Newton 1.5 `SolverImplicitMPM` GPU elasto-plastic continuum MPM (Drucker-Prager
                   granular pile slump and angle-of-repose spreading on kitchen/dining ROI).
  5. `fluid`     — Warp 1.16 GPU incompressible SPH/PBF particle liquid solver with XSPH viscosity,
                   cohesion, tabletop spill plane, and exact axisymmetric vessel SDF walls (pouring
                   liquid into a RoboHome bowl/cup on the dining table or kitchen counter).
  6. `flexcomp`  — Native MuJoCo 3.x `<flexcomp>` verification of exported 2D cloth sheets (napkins,
                   towels, pinned curtains) and 3D tetrahedral soft bodies inside `home_sim.xml`.
"""
from __future__ import annotations

import argparse
import json
import math
from pathlib import Path
import time
from typing import Any

import numpy as np


def _pick_surface(sim_manifest: dict[str, Any], preferred_tokens: tuple[str, ...]) -> dict[str, Any]:
    surfaces = sim_manifest.get('support_surfaces') or []
    for tok in preferred_tokens:
        for s in surfaces:
            tag = f"{s.get('entity_id', '')} {s.get('category', '')} {s.get('room_id', '')}".lower()
            if tok in tag:
                return s
    if surfaces:
        return surfaces[0]
    return {
        'entity_id': 'fallback_table',
        'category': 'dining_table',
        'room_id': 'dining',
        'bounds_xy_m': [-0.6, -0.4, 0.6, 0.4],
        'z_top_m': 0.75,
    }


def _surface_center_and_z(surf: dict[str, Any]) -> tuple[float, float, float]:
    x0, y0, x1, y1 = [float(v) for v in surf['bounds_xy_m']]
    return 0.5 * (x0 + x1), 0.5 * (y0 + y1), float(surf['z_top_m'])


def _write_obj(path: Path, verts: np.ndarray, faces: np.ndarray) -> None:
    lines = ['# RoboHome multiphysics simulated mesh']
    for v in verts:
        lines.append(f'v {float(v[0]):.6f} {float(v[1]):.6f} {float(v[2]):.6f}')
    for tri in faces:
        lines.append(f'f {int(tri[0]) + 1} {int(tri[1]) + 1} {int(tri[2]) + 1}')
    path.write_text('\n'.join(lines) + '\n', encoding='utf-8')


# ---------------------------------------------------------------------------
# 1. Rigid + Articulated Whole-Home Simulation (Newton 1.5 SolverMuJoCo / MuJoCo)
# ---------------------------------------------------------------------------

def run_rigid_articulated_sim(
    sim_dir: Path,
    sim_manifest: dict[str, Any],
    *,
    steps: int = 200,
    dt: float = 0.002,
    use_newton: bool = True,
) -> dict[str, Any]:
    """Step the full RoboHome rigid + articulated house in Newton 1.5 SolverMuJoCo (or MuJoCo)."""
    mjcf_path = Path(sim_manifest.get('mjcf') or (sim_dir / 'home_sim.xml'))
    if not mjcf_path.is_file():
        raise FileNotFoundError(f'Missing home_sim.xml at {mjcf_path}')

    t0 = time.perf_counter()
    backend = 'mujoco'
    if use_newton:
        try:
            import newton
            from newton.solvers import SolverMuJoCo

            if hasattr(newton, 'use_coord_layout_targets'):
                newton.use_coord_layout_targets = True
            builder = newton.ModelBuilder(up_axis=newton.Axis.Z)
            SolverMuJoCo.register_custom_attributes(builder)
            builder.add_mjcf(str(mjcf_path), ignore_names=(), parse_visuals_as_colliders=False)
            model = builder.finalize()
            solver = SolverMuJoCo(model, use_mujoco_cpu=True, use_mujoco_contacts=True)
            s0 = model.state()
            s1 = model.state()
            ctrl = model.control()
            q0 = s0.joint_q.numpy().copy() if s0.joint_q is not None and s0.joint_q.shape[0] > 0 else np.zeros(0)
            for _ in range(int(steps)):
                solver.step(s0, s1, ctrl, None, float(dt))
                s0, s1 = s1, s0
            q_end = s0.joint_q.numpy().copy() if s0.joint_q is not None and s0.joint_q.shape[0] > 0 else np.zeros(0)
            qd_end = s0.joint_qd.numpy().copy() if s0.joint_qd is not None and s0.joint_qd.shape[0] > 0 else np.zeros(0)
            has_nan = bool(np.isnan(q_end).any() or np.isnan(qd_end).any())
            max_vel = float(np.max(np.abs(qd_end))) if qd_end.size else 0.0
            max_disp = float(np.max(np.abs(q_end - q0))) if q_end.size else 0.0
            return {
                'mode': 'rigid',
                'backend': 'newton.SolverMuJoCo',
                'passed': (not has_nan) and (max_vel < 2.0),
                'steps': int(steps),
                'dt': float(dt),
                'body_count': int(model.body_count),
                'joint_count': int(model.joint_count),
                'max_joint_vel': round(max_vel, 5),
                'max_joint_disp': round(max_disp, 5),
                'has_nan': has_nan,
                'elapsed_s': round(time.perf_counter() - t0, 3),
            }
        except Exception:
            backend = 'mujoco_fallback'

    import mujoco

    m = mujoco.MjModel.from_xml_path(str(mjcf_path))
    d = mujoco.MjData(m)
    mujoco.mj_forward(m, d)
    # Apply gentle door actuation impulse to first hinge joint (if any) to verify genuine articulation motion
    door_jnt = next((j for j in range(m.njnt) if m.jnt_type[j] == mujoco.mjtJoint.mjJNT_HINGE), None)
    q_init = float(d.qpos[m.jnt_qposadr[door_jnt]]) if door_jnt is not None else 0.0
    for step_i in range(int(steps)):
        if door_jnt is not None and step_i < steps // 2:
            d.qfrc_applied[m.jnt_dofadr[door_jnt]] = 8.0
        else:
            d.qfrc_applied[:] = 0.0
        mujoco.mj_step(m, d)
    q_after = float(d.qpos[m.jnt_qposadr[door_jnt]]) if door_jnt is not None else 0.0
    has_nan = bool(np.isnan(d.qpos).any() or np.isnan(d.qvel).any())
    max_vel = float(np.max(np.abs(d.qvel))) if d.qvel.size else 0.0
    return {
        'mode': 'rigid',
        'backend': backend,
        'passed': (not has_nan) and (max_vel < 5.0),
        'steps': int(steps),
        'dt': float(m.opt.timestep),
        'body_count': int(m.nbody),
        'joint_count': int(m.njnt),
        'door_sweep_rad': round(abs(q_after - q_init), 4),
        'max_joint_vel': round(max_vel, 5),
        'has_nan': has_nan,
        'elapsed_s': round(time.perf_counter() - t0, 3),
    }


# ---------------------------------------------------------------------------
# 2. Cloth / Drapery Simulation (Newton 1.5 SolverVBD on GPU)
# ---------------------------------------------------------------------------

def run_cloth_vbd_sim(
    sim_manifest: dict[str, Any],
    out_dir: Path,
    *,
    scenario: str = 'tabletop_towel',
    steps: int = 120,
    substeps: int = 4,
    dt: float = 1.0 / 60.0,
    device: str = 'cuda:0',
) -> dict[str, Any]:
    """Simulate real dynamic cloth draping (kitchen towel over bowl or pinned window curtain) via Newton 1.5 SolverVBD."""
    import newton
    import warp as wp
    from newton.solvers import SolverVBD

    t0 = time.perf_counter()
    if hasattr(wp, 'LOG_WARNING'):
        wp.config.log_level = wp.LOG_WARNING
    if hasattr(newton, 'use_coord_layout_targets'):
        newton.use_coord_layout_targets = True
    wp.init()
    dev = device if wp.is_cuda_available() else 'cpu'

    surf = _pick_surface(sim_manifest, ('kitchen', 'dining', 'coffee'))
    cx, cy, z_top = _surface_center_and_z(surf)

    builder = newton.ModelBuilder(up_axis=newton.Axis.Z)
    SolverVBD.register_custom_attributes(builder)
    # Static world tabletop slab collider (`body=-1`) at exact RoboHome support surface height
    builder.add_shape_box(
        body=-1,
        xform=wp.transform(wp.vec3(cx, cy, z_top - 0.025), wp.quat_identity()),
        hx=0.70, hy=0.45, hz=0.025,
    )

    if scenario == 'window_curtain':
        nx, ny = 14, 18
        cell_x, cell_y = 0.035, 0.055
        # Hang vertically in XZ plane (rotate grid around X by +90 deg so local Y becomes +Z, pinning top row)
        rot_q = wp.quat_from_axis_angle(wp.vec3(1.0, 0.0, 0.0), 0.5 * math.pi)
        builder.add_cloth_grid(
            pos=wp.vec3(cx - 0.5 * nx * cell_x, cy, z_top + 0.15),
            rot=rot_q,
            vel=wp.vec3(0.0, 0.45, 0.0),  # gentle indoor breeze impulse
            dim_x=nx,
            dim_y=ny,
            cell_x=cell_x,
            cell_y=cell_y,
            mass=0.004,
            fix_top=True,
            tri_ke=800.0,
            tri_ka=800.0,
            tri_kd=1.5,
            edge_ke=15.0,
            edge_kd=0.5,
            particle_radius=0.008,
        )
    else:
        # Place a static world bowl dome collider on the RoboHome tabletop and drape a 18x14 linen towel over it
        builder.add_shape_sphere(
            body=-1,
            xform=wp.transform(wp.vec3(cx, cy, z_top + 0.045), wp.quat_identity()),
            radius=0.068,
        )
        nx, ny = 18, 14
        cell_x, cell_y = 0.016, 0.016
        builder.add_cloth_grid(
            pos=wp.vec3(cx - 0.5 * nx * cell_x, cy - 0.5 * ny * cell_y, z_top + 0.155),
            rot=wp.quat_identity(),
            vel=wp.vec3(0.0, 0.0, 0.0),
            dim_x=nx,
            dim_y=ny,
            cell_x=cell_x,
            cell_y=cell_y,
            mass=0.0008,
            tri_ke=600.0,
            tri_ka=600.0,
            tri_kd=1.2,
            edge_ke=8.0,
            edge_kd=0.4,
            particle_radius=0.005,
        )

    builder.color()
    model = builder.finalize(device=dev)
    solver = SolverVBD(model, iterations=10, particle_enable_self_contact=True, particle_self_contact_radius=0.008)
    s0 = model.state()
    s1 = model.state()
    ctrl = model.control()
    sub_dt = float(dt) / max(1, int(substeps))

    q_init = s0.particle_q.numpy().copy()
    for _ in range(int(steps)):
        for _ in range(int(substeps)):
            contacts = model.collide(s0)
            solver.step(s0, s1, ctrl, contacts, sub_dt)
            s0, s1 = s1, s0

    q_end = s0.particle_q.numpy().copy()
    qd_end = s0.particle_qd.numpy().copy()
    has_nan = bool(np.isnan(q_end).any() or np.isnan(qd_end).any())
    z_span = float(q_end[:, 2].max() - q_end[:, 2].min())
    y_sway = float(np.max(np.abs(q_end[:, 1] - q_init[:, 1])))
    max_speed = float(np.max(np.linalg.norm(qd_end, axis=1))) if len(qd_end) else 0.0

    # Export simulated cloth mesh (.obj) for visual inspection / downstream rendering
    out_dir.mkdir(parents=True, exist_ok=True)
    tris = model.tri_indices.numpy().reshape(-1, 3)
    obj_path = out_dir / f'cloth_{scenario}.obj'
    _write_obj(obj_path, q_end, tris)
    np.savez_compressed(out_dir / f'cloth_{scenario}.npz', vertices=q_end, faces=tris, init_vertices=q_init)

    deformed_ok = (y_sway > 0.01) if scenario == 'window_curtain' else (z_span > 0.03)
    return {
        'mode': 'cloth',
        'scenario': scenario,
        'backend': f'newton.SolverVBD ({dev})',
        'passed': (not has_nan) and deformed_ok and (max_speed < 10.0),
        'surface_entity_id': surf.get('entity_id', ''),
        'particle_count': int(len(q_end)),
        'triangle_count': int(len(tris)),
        'z_drape_span_m': round(z_span, 4),
        'max_sway_y_m': round(y_sway, 4),
        'max_speed_m_s': round(max_speed, 4),
        'has_nan': has_nan,
        'mesh_obj': str(obj_path),
        'elapsed_s': round(time.perf_counter() - t0, 3),
    }


# ---------------------------------------------------------------------------
# 3. Volumetric Soft-Body FEM Simulation (Newton 1.5 SolverVBD Tetrahedra)
# ---------------------------------------------------------------------------

def run_softbody_fem_sim(
    sim_manifest: dict[str, Any],
    out_dir: Path,
    *,
    steps: int = 100,
    substeps: int = 4,
    dt: float = 1.0 / 60.0,
    device: str = 'cuda:0',
) -> dict[str, Any]:
    """Simulate a volumetric tetrahedral Stable Neo-Hookean soft body (cushion/sponge) on a RoboHome ROI."""
    import newton
    import warp as wp
    from newton.solvers import SolverVBD

    t0 = time.perf_counter()
    if hasattr(wp, 'LOG_WARNING'):
        wp.config.log_level = wp.LOG_WARNING
    if hasattr(newton, 'use_coord_layout_targets'):
        newton.use_coord_layout_targets = True
    wp.init()
    dev = device if wp.is_cuda_available() else 'cpu'

    surf = _pick_surface(sim_manifest, ('dining', 'coffee', 'kitchen'))
    cx, cy, z_top = _surface_center_and_z(surf)

    builder = newton.ModelBuilder(up_axis=newton.Axis.Z)
    SolverVBD.register_custom_attributes(builder)
    builder.add_shape_box(
        body=-1,
        xform=wp.transform(wp.vec3(cx, cy, z_top - 0.025), wp.quat_identity()),
        hx=0.70, hy=0.45, hz=0.025,
    )

    # Squishy 4x4x3 tetrahedral sponge/cushion dropped onto the RoboHome tabletop
    dx, dy, dz = 0.032, 0.032, 0.022
    builder.add_soft_grid(
        pos=wp.vec3(cx - 2.0 * dx, cy - 2.0 * dy, z_top + 0.12),
        rot=wp.quat_identity(),
        vel=wp.vec3(0.0, 0.0, -1.2),
        dim_x=4,
        dim_y=4,
        dim_z=3,
        cell_x=dx,
        cell_y=dy,
        cell_z=dz,
        density=220.0,
        k_mu=1.2e3,
        k_lambda=2.4e3,
        k_damp=1.8,
        particle_radius=0.008,
    )

    builder.color()
    model = builder.finalize(device=dev)
    solver = SolverVBD(model, iterations=12)
    s0 = model.state()
    s1 = model.state()
    ctrl = model.control()
    sub_dt = float(dt) / max(1, int(substeps))

    q_init = s0.particle_q.numpy().copy()
    h0 = float(q_init[:, 2].max() - q_init[:, 2].min())
    min_h_seen = h0
    for _ in range(int(steps)):
        for _ in range(int(substeps)):
            contacts = model.collide(s0)
            solver.step(s0, s1, ctrl, contacts, sub_dt)
            s0, s1 = s1, s0
        q_cur = s0.particle_q.numpy()
        cur_h = float(q_cur[:, 2].max() - q_cur[:, 2].min())
        if cur_h < min_h_seen:
            min_h_seen = cur_h

    q_end = s0.particle_q.numpy().copy()
    qd_end = s0.particle_qd.numpy().copy()
    has_nan = bool(np.isnan(q_end).any() or np.isnan(qd_end).any())
    h_end = float(q_end[:, 2].max() - q_end[:, 2].min())
    peak_compression = max(0.0, (h0 - min_h_seen) / max(h0, 1e-6))
    max_speed = float(np.max(np.linalg.norm(qd_end, axis=1))) if len(qd_end) else 0.0

    out_dir.mkdir(parents=True, exist_ok=True)
    tris = model.tri_indices.numpy().reshape(-1, 3) if model.tri_count > 0 else np.zeros((0, 3), dtype=np.int32)
    obj_path = out_dir / 'softbody_cushion.obj'
    if len(tris) > 0:
        _write_obj(obj_path, q_end, tris)
    np.savez_compressed(out_dir / 'softbody_cushion.npz', vertices=q_end, faces=tris, init_vertices=q_init)

    return {
        'mode': 'softbody',
        'backend': f'newton.SolverVBD.FEM ({dev})',
        'passed': bool((not has_nan) and (peak_compression > 0.03) and (float(q_end[:, 2].min()) >= z_top - 0.03)),
        'surface_entity_id': surf.get('entity_id', ''),
        'node_count': int(len(q_end)),
        'tet_count': int(model.tet_count),
        'rest_height_m': round(h0, 4),
        'min_compressed_height_m': round(min_h_seen, 4),
        'settled_height_m': round(h_end, 4),
        'peak_compression_ratio': round(peak_compression, 4),
        'max_speed_m_s': round(max_speed, 4),
        'has_nan': has_nan,
        'mesh_obj': str(obj_path) if len(tris) > 0 else None,
        'elapsed_s': round(time.perf_counter() - t0, 3),
    }


# ---------------------------------------------------------------------------
# 4. Granular / Soil / Powder Continuum MPM (Newton 1.5 SolverImplicitMPM)
# ---------------------------------------------------------------------------

def run_granular_mpm_sim(
    sim_manifest: dict[str, Any],
    out_dir: Path,
    *,
    steps: int = 80,
    dt: float = 1.0 / 60.0,
    device: str = 'cuda:0',
) -> dict[str, Any]:
    """Simulate Drucker-Prager granular continuum (soil/coffee grounds/flour) via Newton 1.5 SolverImplicitMPM."""
    import newton
    import warp as wp
    from newton.solvers import SolverImplicitMPM

    t0 = time.perf_counter()
    if hasattr(wp, 'LOG_WARNING'):
        wp.config.log_level = wp.LOG_WARNING
    if hasattr(newton, 'use_coord_layout_targets'):
        newton.use_coord_layout_targets = True
    wp.init()
    dev = device if wp.is_cuda_available() else 'cpu'

    surf = _pick_surface(sim_manifest, ('kitchen', 'dining', 'coffee'))
    cx, cy, z_top = _surface_center_and_z(surf)

    builder = newton.ModelBuilder(up_axis=newton.Axis.Z)
    SolverImplicitMPM.register_custom_attributes(builder)
    table_body = builder.add_body(xform=wp.transform(wp.vec3(cx, cy, z_top - 0.025), wp.quat_identity()), mass=0.0)
    builder.add_shape_box(table_body, hx=0.70, hy=0.45, hz=0.025)

    # 12x12x12 = 1728 granular particles dropped onto the kitchen counter ROI
    nx, ny, nz = 12, 12, 12
    cell = 0.008
    n_part = nx * ny * nz
    builder.add_particle_grid(
        pos=wp.vec3(cx - 0.5 * nx * cell, cy - 0.5 * ny * cell, z_top + 0.045),
        rot=wp.quat_identity(),
        vel=wp.vec3(0.0, 0.0, 0.0),
        dim_x=nx,
        dim_y=ny,
        dim_z=nz,
        cell_x=cell,
        cell_y=cell,
        cell_z=cell,
        mass=0.0005,
        jitter=0.0015,
        radius_mean=0.004,
        custom_attributes={
            'mpm:young_modulus': [1.2e5] * n_part,
            'mpm:poisson_ratio': [0.30] * n_part,
            'mpm:friction': [0.58] * n_part,
            'mpm:hardening': [0.0] * n_part,
        },
    )

    model = builder.finalize(device=dev)
    cfg = SolverImplicitMPM.Config(voxel_size=0.018, max_iterations=60, tolerance=1e-4, grid_type='sparse')
    solver = SolverImplicitMPM(model, cfg)
    s0 = model.state()
    s1 = model.state()
    ctrl = model.control()

    q_init = s0.particle_q.numpy().copy()
    spread0 = float(np.std(q_init[:, 0]) + np.std(q_init[:, 1]))
    for _ in range(int(steps)):
        solver.step(s0, s1, ctrl, None, float(dt))
        s0, s1 = s1, s0

    q_end = s0.particle_q.numpy().copy()
    qd_end = s0.particle_qd.numpy().copy()
    has_nan = bool(np.isnan(q_end).any() or np.isnan(qd_end).any())
    spread_end = float(np.std(q_end[:, 0]) + np.std(q_end[:, 1]))
    spread_ratio = spread_end / max(spread0, 1e-6)
    max_speed = float(np.max(np.linalg.norm(qd_end, axis=1))) if len(qd_end) else 0.0

    out_dir.mkdir(parents=True, exist_ok=True)
    npz_path = out_dir / 'granular_mpm.npz'
    np.savez_compressed(npz_path, positions=q_end, velocities=qd_end, init_positions=q_init)

    return {
        'mode': 'granular',
        'backend': f'newton.SolverImplicitMPM ({dev})',
        'passed': bool((not has_nan) and (spread_ratio > 1.05) and (float(q_end[:, 2].min()) >= z_top - 0.03)),
        'surface_entity_id': surf.get('entity_id', ''),
        'particle_count': int(len(q_end)),
        'initial_xy_spread_m': round(spread0, 4),
        'final_xy_spread_m': round(spread_end, 4),
        'spread_ratio': round(spread_ratio, 4),
        'max_speed_m_s': round(max_speed, 4),
        'has_nan': has_nan,
        'particles_npz': str(npz_path),
        'elapsed_s': round(time.perf_counter() - t0, 3),
    }


# ---------------------------------------------------------------------------
# 5. GPU Particle Liquid Pouring Simulation (Warp 1.16 PBF/SPH + Vessel SDF)
# ---------------------------------------------------------------------------

def run_fluid_sph_pouring_sim(
    sim_manifest: dict[str, Any],
    out_dir: Path,
    *,
    steps: int = 180,
    substeps: int = 4,
    dt: float = 1.0 / 60.0,
    device: str = 'cuda:0',
) -> dict[str, Any]:
    """Simulate GPU incompressible PBF/SPH liquid pouring into a RoboHome bowl via Warp 1.16 kernels.

    Aligned with Gym-Anything's `wine_pouring/liquid.py`:
      - Warp spatial HashGrid neighbor search + Poly6/Spiky density-constraint PBF projection
      - XSPH viscosity + fluid cohesion + velocity clamping
      - Exact axisymmetric bowl wall SDF + tabletop spill plane (matches `procedural_assets._build_bowl`)
    """
    import warp as wp

    t0 = time.perf_counter()
    if hasattr(wp, 'LOG_WARNING'):
        wp.config.log_level = wp.LOG_WARNING
    wp.init()
    dev = device if wp.is_cuda_available() else 'cpu'

    surf = _pick_surface(sim_manifest, ('dining', 'kitchen', 'coffee'))
    cx, cy, z_top = _surface_center_and_z(surf)

    # Exact bowl interior wall parameters matching procedural_assets._build_bowl (r_bot=0.044 -> r_rim=0.078, h=0.074)
    bowl_z0 = z_top + 0.008
    bowl_h = 0.068
    bowl_r0 = 0.044
    bowl_r1 = 0.078

    h_rad = 0.015  # SPH smoothing length (15 mm)
    dx = 0.0075    # particle spacing (7.5 mm)
    rest_density = 1.15 / (dx ** 3)  # calibrated Poly6 rest number density at h = 2*dx
    poly6_k = 315.0 / (64.0 * math.pi * (h_rad ** 9))
    spiky_grad_k = -45.0 / (math.pi * (h_rad ** 6))

    @wp.kernel
    def k_predict(
        x: wp.array(dtype=wp.vec3),
        v: wp.array(dtype=wp.vec3),
        x_pred: wp.array(dtype=wp.vec3),
        sub_dt: float,
    ):
        i = wp.tid()
        vi = v[i] + wp.vec3(0.0, 0.0, -9.81) * sub_dt
        spd = wp.length(vi)
        if spd > 3.0:
            vi = vi * (3.0 / spd)
        v[i] = vi
        x_pred[i] = x[i] + vi * sub_dt

    @wp.kernel
    def k_compute_lambda(
        grid: wp.uint64,
        x_pred: wp.array(dtype=wp.vec3),
        lam: wp.array(dtype=float),
        h: float,
        rho0: float,
        p6k: float,
        sgk: float,
    ):
        i = wp.tid()
        xi = x_pred[i]
        h2 = h * h
        rho = float(0.0)
        grad_i = wp.vec3(0.0, 0.0, 0.0)
        sum_grad2 = float(0.0)
        q = wp.hash_grid_query(grid, xi, h)
        j = int(0)
        while wp.hash_grid_query_next(q, j):
            diff = xi - x_pred[j]
            r2 = wp.dot(diff, diff)
            if r2 < h2:
                d2 = h2 - r2
                rho += p6k * d2 * d2 * d2
                if i != j and r2 > 1e-12:
                    r = wp.sqrt(r2)
                    g = (sgk * (h - r) * (h - r) / (r * rho0)) * diff
                    grad_i += g
                    sum_grad2 += wp.dot(g, g)
        c_i = rho / rho0 - 1.0
        if c_i > 0.0:
            sum_grad2 += wp.dot(grad_i, grad_i)
            lam[i] = -c_i / (sum_grad2 + 2500.0)
        else:
            lam[i] = 0.0

    @wp.kernel
    def k_apply_delta(
        grid: wp.uint64,
        x_pred: wp.array(dtype=wp.vec3),
        lam: wp.array(dtype=float),
        dx_out: wp.array(dtype=wp.vec3),
        h: float,
        rho0: float,
        p6k: float,
        sgk: float,
    ):
        i = wp.tid()
        xi = x_pred[i]
        li = lam[i]
        h2 = h * h
        dp = wp.vec3(0.0, 0.0, 0.0)
        dq_d2 = h2 - (0.3 * h) * (0.3 * h)
        dq_w = p6k * dq_d2 * dq_d2 * dq_d2
        q = wp.hash_grid_query(grid, xi, h)
        j = int(0)
        while wp.hash_grid_query_next(q, j):
            if i == j:
                continue
            diff = xi - x_pred[j]
            r2 = wp.dot(diff, diff)
            if 1e-12 < r2 < h2:
                r = wp.sqrt(r2)
                d2 = h2 - r2
                w_ij = p6k * d2 * d2 * d2
                ratio = w_ij / wp.max(dq_w, 1e-12)
                s_corr = -0.02 * (h * h) * (ratio * ratio * ratio * ratio)
                g = (sgk * (h - r) * (h - r) / r) * diff
                dp += (li + lam[j] + s_corr) * g
        d_step = dp / rho0
        d_len = wp.length(d_step)
        if d_len > 0.004:
            d_step = d_step * (0.004 / d_len)
        dx_out[i] = d_step

    @wp.kernel
    def k_project_vessel_sdf(
        x_old: wp.array(dtype=wp.vec3),
        x_pred: wp.array(dtype=wp.vec3),
        dx_in: wp.array(dtype=wp.vec3),
        bcx: float,
        bcy: float,
        bz0: float,
        bh: float,
        br0: float,
        br1: float,
        table_z: float,
    ):
        i = wp.tid()
        xo = x_old[i]
        xp = x_pred[i] + dx_in[i]
        # Axisymmetric bowl wall SDF constraint (tunneling-safe using previous substep x_old)
        rx = xp[0] - bcx
        ry = xp[1] - bcy
        r = wp.sqrt(rx * rx + ry * ry)
        rox = xo[0] - bcx
        roy = xo[1] - bcy
        r_old = wp.sqrt(rox * rox + roy * roy)
        if xp[2] < bz0 + bh:
            t_h = wp.clamp((xp[2] - bz0) / bh, 0.0, 1.0)
            r_in = br0 + (br1 - br0) * t_h - 0.003
            r_out = r_in + 0.010
            was_inside = (xo[2] >= bz0 + bh - 0.004) or (r_old <= r_in + 0.004)
            if was_inside or r < r_in + 0.005:
                # Inside bowl cavity: never tunnel through the bowl wall
                if xp[2] < bz0 + 0.003:
                    xp = wp.vec3(xp[0], xp[1], bz0 + 0.003)
                if r > r_in and r > 1e-6:
                    scale = r_in / r
                    xp = wp.vec3(bcx + rx * scale, bcy + ry * scale, xp[2])
            elif r < r_out:
                # Outside bowl wall -> push outward
                scale = r_out / wp.max(r, 1e-6)
                xp = wp.vec3(bcx + rx * scale, bcy + ry * scale, xp[2])
        if xp[2] < table_z + 0.003:
            xp = wp.vec3(xp[0], xp[1], table_z + 0.003)
        x_pred[i] = xp

    @wp.kernel
    def k_finalize_vel(
        x: wp.array(dtype=wp.vec3),
        x_pred: wp.array(dtype=wp.vec3),
        v: wp.array(dtype=wp.vec3),
        sub_dt: float,
        bz0: float,
        table_z: float,
    ):
        i = wp.tid()
        xp = x_pred[i]
        vi = (xp - x[i]) / sub_dt
        spd = wp.length(vi)
        if spd > 2.5:
            vi = vi * (2.5 / spd)
        vi = vi * 0.992
        if xp[2] <= bz0 + 0.004 or xp[2] <= table_z + 0.004:
            vi = wp.vec3(vi[0] * 0.90, vi[1] * 0.90, vi[2] * 0.5)
        x[i] = xp
        v[i] = vi

    @wp.kernel
    def k_xsph_viscosity(
        grid: wp.uint64,
        x: wp.array(dtype=wp.vec3),
        v: wp.array(dtype=wp.vec3),
        v_out: wp.array(dtype=wp.vec3),
        h: float,
        rho0: float,
        p6k: float,
    ):
        i = wp.tid()
        xi = x[i]
        vi = v[i]
        h2 = h * h
        dv = wp.vec3(0.0, 0.0, 0.0)
        q = wp.hash_grid_query(grid, xi, h)
        j = int(0)
        while wp.hash_grid_query_next(q, j):
            if i == j:
                continue
            diff = xi - x[j]
            r2 = wp.dot(diff, diff)
            if r2 < h2:
                d2 = h2 - r2
                w = p6k * d2 * d2 * d2
                dv += (v[j] - vi) * (w / rho0)
        v_out[i] = vi + 0.05 * dv

    # Spawn a realistic pouring serving (~60% bowl capacity) aimed cleanly into the bowl cavity
    rng = np.random.default_rng(42)
    pts = []
    for iz in range(11):
        z_p = bowl_z0 + 0.058 + iz * dx
        for ix in range(-5, 6):
            for iy in range(-5, 6):
                rx = ix * dx
                ry = iy * dx
                if math.hypot(rx, ry) <= 0.028:
                    pts.append([cx + rx + float(rng.uniform(-0.0006, 0.0006)), cy + ry + float(rng.uniform(-0.0006, 0.0006)), z_p])
    pts_np = np.asarray(pts, dtype=np.float32)
    n_part = len(pts_np)
    v_init = np.zeros_like(pts_np)
    v_init[:, 2] = -0.25  # gentle downward pouring stream velocity

    with wp.ScopedDevice(dev):
        x = wp.array(pts_np, dtype=wp.vec3)
        v = wp.array(v_init, dtype=wp.vec3)
        v_tmp = wp.zeros(n_part, dtype=wp.vec3)
        x_pred = wp.zeros(n_part, dtype=wp.vec3)
        lam = wp.zeros(n_part, dtype=float)
        dx_arr = wp.zeros(n_part, dtype=wp.vec3)
        hgrid = wp.HashGrid(dim_x=64, dim_y=64, dim_z=64, device=dev)

        sub_dt = float(dt) / max(1, int(substeps))
        for _ in range(int(steps)):
            for _ in range(int(substeps)):
                wp.launch(k_predict, dim=n_part, inputs=[x, v, x_pred, sub_dt])
                hgrid.build(x_pred, radius=h_rad)
                for _it in range(4):
                    wp.launch(k_compute_lambda, dim=n_part, inputs=[hgrid.id, x_pred, lam, h_rad, rest_density, poly6_k, spiky_grad_k])
                    wp.launch(k_apply_delta, dim=n_part, inputs=[hgrid.id, x_pred, lam, dx_arr, h_rad, rest_density, poly6_k, spiky_grad_k])
                    wp.launch(k_project_vessel_sdf, dim=n_part, inputs=[x, x_pred, dx_arr, cx, cy, bowl_z0, bowl_h, bowl_r0, bowl_r1, z_top])
                wp.launch(k_finalize_vel, dim=n_part, inputs=[x, x_pred, v, sub_dt, bowl_z0, z_top])
                wp.launch(k_xsph_viscosity, dim=n_part, inputs=[hgrid.id, x, v, v_tmp, h_rad, rest_density, poly6_k])
                wp.copy(v, v_tmp)
        wp.synchronize()
        x_end = x.numpy()
        v_end = v.numpy()

    has_nan = bool(np.isnan(x_end).any() or np.isnan(v_end).any())
    r_end = np.hypot(x_end[:, 0] - cx, x_end[:, 1] - cy)
    in_bowl = (x_end[:, 2] >= bowl_z0 - 0.005) & (x_end[:, 2] <= bowl_z0 + bowl_h + 0.01) & (r_end <= bowl_r1 + 0.005)
    fill_fraction = float(np.mean(in_bowl))
    spilled = int(np.sum(~in_bowl))
    max_speed = float(np.max(np.linalg.norm(v_end, axis=1))) if len(v_end) else 0.0

    out_dir.mkdir(parents=True, exist_ok=True)
    npz_path = out_dir / 'fluid_pouring.npz'
    np.savez_compressed(npz_path, positions=x_end, velocities=v_end, bowl_center=np.array([cx, cy, z_top], dtype=np.float32))

    # Optional OpenUSD Points export with RoboHomeDielectric MDL shader for OVRTX visualization
    usd_out = None
    try:
        from pxr import Gf, Sdf, Usd, UsdGeom, UsdShade, Vt
        from procedural_assets import bind_procedural_material, ensure_mdl_shaders

        usd_p = out_dir / 'fluid_pouring.usdc'
        st = Usd.Stage.CreateNew(str(usd_p))
        UsdGeom.SetStageUpAxis(st, UsdGeom.Tokens.z)
        UsdGeom.SetStageMetersPerUnit(st, 1.0)
        UsdGeom.Xform.Define(st, '/World')
        pts_prim = UsdGeom.Points.Define(st, '/World/FluidParticles')
        pts_prim.CreatePointsAttr(Vt.Vec3fArray.FromNumpy(np.ascontiguousarray(x_end, np.float32)))
        pts_prim.CreateWidthsAttr(Vt.FloatArray.FromNumpy(np.full(n_part, dx * 1.35, np.float32)))
        mdl_dir = ensure_mdl_shaders(out_dir)
        mat = bind_procedural_material(
            st,
            '/World/Looks/FluidWine',
            {'shader': 'dielectric', 'absorption': [85.0, 420.0, 560.0], 'ior': 1.333},
            mdl_dir=mdl_dir,
            tex_map={},
            opt_pbr=True,
        )
        UsdShade.MaterialBindingAPI.Apply(pts_prim.GetPrim()).Bind(mat)
        st.GetRootLayer().Save()
        usd_out = str(usd_p)
    except ImportError:
        pass

    return {
        'mode': 'fluid',
        'backend': f'warp.PBF_SPH ({dev})',
        'passed': (not has_nan) and (fill_fraction > 0.70) and (max_speed < 5.0),
        'surface_entity_id': surf.get('entity_id', ''),
        'particle_count': int(n_part),
        'in_vessel_fraction': round(fill_fraction, 4),
        'spilled_particles': spilled,
        'liquid_surface_z_m': round(float(np.percentile(x_end[in_bowl, 2], 95)) if np.any(in_bowl) else bowl_z0, 4),
        'max_speed_m_s': round(max_speed, 4),
        'has_nan': has_nan,
        'particles_npz': str(npz_path),
        'particles_usd': usd_out,
        'elapsed_s': round(time.perf_counter() - t0, 3),
    }


# ---------------------------------------------------------------------------
# 6. Native MuJoCo 3.x <flexcomp> Deformable Cloth + Soft-Body Verification
# ---------------------------------------------------------------------------

def verify_mujoco_flexcomp(sim_dir: Path, sim_manifest: dict[str, Any], *, steps: int = 120) -> dict[str, Any]:
    """Verify native MuJoCo 3.x <flexcomp> deformable cloth & tetrahedral soft-body dynamics in home_sim.xml."""
    import mujoco

    t0 = time.perf_counter()
    mjcf_path = Path(sim_manifest.get('mjcf') or (sim_dir / 'home_sim.xml'))
    m = mujoco.MjModel.from_xml_path(str(mjcf_path))
    d = mujoco.MjData(m)
    mujoco.mj_forward(m, d)
    n_flex = int(m.nflex)
    v0 = d.flexvert_xpos.copy() if n_flex > 0 else np.zeros((0, 3))
    for _ in range(int(steps)):
        mujoco.mj_step(m, d)
    v1 = d.flexvert_xpos.copy() if n_flex > 0 else np.zeros((0, 3))
    has_nan = bool(np.isnan(d.qpos).any() or np.isnan(d.qvel).any() or np.isnan(v1).any())
    max_flex_disp = float(np.max(np.linalg.norm(v1 - v0, axis=1))) if len(v1) > 0 else 0.0
    max_vel = float(np.max(np.abs(d.qvel))) if d.qvel.size else 0.0
    return {
        'mode': 'flexcomp',
        'backend': f'mujoco {mujoco.__version__} <flexcomp>',
        'passed': (not has_nan) and (n_flex > 0) and (max_flex_disp > 0.002) and (max_vel < 10.0),
        'n_flex_bodies': n_flex,
        'n_flex_verts': int(len(v1)),
        'max_flex_disp_m': round(max_flex_disp, 5),
        'max_vel': round(max_vel, 5),
        'has_nan': has_nan,
        'elapsed_s': round(time.perf_counter() - t0, 3),
    }


def run_multiphysics_suite(
    sim_dir: Path,
    out_dir: Path,
    *,
    modes: list[str],
    device: str = 'cuda:0',
    steps: int = 120,
) -> dict[str, Any]:
    """Run selected multiphysics simulation modes on a RoboHome exported simulation directory."""
    manifest_p = sim_dir / 'sim_manifest.json'
    if not manifest_p.is_file():
        raise FileNotFoundError(f'Missing sim_manifest.json in {sim_dir}')
    sim_manifest = json.loads(manifest_p.read_text(encoding='utf-8'))
    out_dir.mkdir(parents=True, exist_ok=True)

    expanded = ['rigid', 'cloth', 'softbody', 'granular', 'fluid']
    if sim_manifest.get('deformable_cloth') or sim_manifest.get('deformable_softbody') or sim_manifest.get('n_curtains', 0) > 0:
        expanded.append('flexcomp')
    run_modes = expanded if ('all' in modes) else modes

    results: dict[str, Any] = {}
    for mode in run_modes:
        if mode == 'rigid':
            results['rigid'] = run_rigid_articulated_sim(sim_dir, sim_manifest, steps=steps)
        elif mode == 'cloth':
            results['cloth_towel'] = run_cloth_vbd_sim(sim_manifest, out_dir, scenario='tabletop_towel', steps=steps, device=device)
            results['cloth_curtain'] = run_cloth_vbd_sim(sim_manifest, out_dir, scenario='window_curtain', steps=steps, device=device)
        elif mode == 'softbody':
            results['softbody'] = run_softbody_fem_sim(sim_manifest, out_dir, steps=steps, device=device)
        elif mode == 'granular':
            results['granular'] = run_granular_mpm_sim(sim_manifest, out_dir, steps=min(steps, 90), device=device)
        elif mode == 'fluid':
            results['fluid'] = run_fluid_sph_pouring_sim(sim_manifest, out_dir, steps=max(steps, 140), device=device)
        elif mode == 'flexcomp':
            results['flexcomp'] = verify_mujoco_flexcomp(sim_dir, sim_manifest, steps=steps)
        else:
            raise ValueError(f'Unsupported multiphysics mode: {mode!r}')

    report = {
        'schema': 'robohome.multiphysics_report.v1',
        'sim_dir': str(sim_dir),
        'device': device,
        'all_passed': all(bool(r.get('passed')) for r in results.values()),
        'results': results,
    }
    (out_dir / 'multiphysics_report.json').write_text(json.dumps(report, indent=2) + '\n', encoding='utf-8')
    return report


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--sim-dir', required=True, type=Path, help='Directory produced by export_sim_usd.py')
    ap.add_argument('--out', required=True, type=Path, help='Output directory for multiphysics report and simulated meshes')
    ap.add_argument('--mode', default='all', help='Comma-separated modes: all, rigid, cloth, softbody, granular, fluid, flexcomp')
    ap.add_argument('--device', default='cuda:0', help='Warp/Newton compute device (e.g. cuda:0 or cpu)')
    ap.add_argument('--steps', type=int, default=120, help='Simulation frames/steps per modality')
    args = ap.parse_args(argv)
    modes = [m.strip().lower() for m in args.mode.split(',') if m.strip()]
    report = run_multiphysics_suite(args.sim_dir, args.out, modes=modes, device=args.device, steps=args.steps)
    print(json.dumps(report, indent=2))
    return 0 if report['all_passed'] else 1


if __name__ == '__main__':
    raise SystemExit(main())
