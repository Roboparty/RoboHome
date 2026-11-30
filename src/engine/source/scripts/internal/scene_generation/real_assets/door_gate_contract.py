"""Portable source-bound acceptance of the generated-door simulation receipt."""
import hashlib
import json
from pathlib import Path


def validate(scene):
    scene=Path(scene);path=scene/'door_physics_verification.json'
    if not path.is_file():return {'passed':False,'failures':['door_physics_receipt_missing']}
    report=json.loads(path.read_text());errors=[]
    manifest=json.loads((scene/'composition_manifest.runtime.json').read_text())
    from door_leaf_fallback import retained_doors
    ids={d['door_id'] for d in retained_doors(manifest['floor_plan'],manifest.get('door_leaf_fallback'))}
    if report.get('schema')!='rhg.house_door_gate.v1' or report.get('passed') is not True:
        errors.append('door_physics_failed')
    required={'door_physics/input.json.gz','door_physics/mesh_sweep.json','door_physics/runtime/report.json',
              'door_physics/runtime/trace.json','door_physics/runtime/articulated_scene.usdc'}
    if not required.issubset(report.get('evidence_sha256',{})):
        errors.append('door_physics_required_evidence_missing')
    blend=scene/(manifest['scene_id']+'.blend')
    if not blend.is_file() or hashlib.sha256(blend.read_bytes()).hexdigest()!=report.get('source_blend_sha256'):
        errors.append('door_source_blend_missing_or_changed')
    for name,expected in report.get('evidence_sha256',{}).items():
        evidence=(scene/name).resolve()
        if not evidence.is_relative_to(scene.resolve()) or not evidence.is_file() or hashlib.sha256(evidence.read_bytes()).hexdigest()!=expected:
            errors.append('door_evidence_missing_or_changed:'+name)
    physics_path=scene/'door_physics/runtime/report.json'
    if physics_path.is_file():
        physics=json.loads(physics_path.read_text())
        if {d['door_id'] for d in physics.get('doors',[])}!=ids or physics.get('door_denominator')!=len(ids):
            errors.append('door_denominator_changed')
        if (not physics.get('passed') or physics.get('elapsed_simulation_s',0)<59 or physics.get('cycles',0)<2
                or not physics.get('saved_stage_reopened') or physics.get('negative_control_blocker')
                or physics.get('limit_overdrive_commands_deg')!=[-15.,105.]):
            errors.append('door_cycles_incomplete')
        if not all(d.get('passed') is True and len(d.get('phases',[]))==12 for d in physics.get('doors',[])):
            errors.append('door_cycle_readbacks_incomplete')
        if physics.get('input_sha256')!=report.get('evidence_sha256',{}).get('door_physics/input.json.gz'):
            errors.append('door_input_identity_mismatch')
    else:errors.append('door_physics_result_missing')
    sweep_path=scene/'door_physics/mesh_sweep.json'
    if sweep_path.is_file():
        sweep=json.loads(sweep_path.read_text())
        if (not sweep.get('passed') or {d['door_id'] for d in sweep.get('doors',[])}!=ids
                or sweep.get('source_blend_sha256')!=report.get('source_blend_sha256')
                or sweep.get('angle_step_deg',91)>1):errors.append('door_mesh_sweep_failed_or_stale')
    return {'passed':not errors,'failures':errors,'door_denominator':len(ids),'robot_manipulation':False}
