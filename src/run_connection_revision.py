"""Open this house's living/dining partition and move the bathroom entrance to the hallway."""
import argparse,hashlib,json,os,subprocess
from pathlib import Path

ROOT=Path(__file__).resolve().parent
def digest(path):return hashlib.sha256(Path(path).read_bytes()).hexdigest()
def save(path,data):Path(path).write_text(json.dumps(data,ensure_ascii=False,indent=2,allow_nan=False)+'\n')
def command(blender,tree,script,*args):
    return [str(blender),'--background','--python-exit-code','1','--python',str(tree/script),'--','--tree',str(tree),*map(str,args)]

def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--blender',default=os.environ.get('RHG_BLENDER'));p.add_argument('--tree',type=Path,default=ROOT)
    for key in ('scene','output'):p.add_argument('--'+key,type=Path,required=True)
    p.add_argument('--resume-structure',action='store_true',help='Reuse only a verified structural stage with identical input/code hashes')
    p.add_argument('--render',action='store_true')
    p.add_argument('--layout',type=Path,help='Optional source-bound bathroom probe from a Python environment with the project dependencies')
    a=p.parse_args()
    if not a.blender:p.error('--blender or RHG_BLENDER required')
    source=a.scene/'composition_manifest.runtime.json';original=json.loads(source.read_text());blend=a.scene/(original['scene_id']+'.blend')
    binding=dict(source_manifest_sha256=digest(source),source_blend_sha256=digest(blend))
    structure=a.output/'structure';final=a.output/'scene'
    if final.exists():raise ValueError('Output scene already exists; refusing to overwrite')
    if structure.exists():
        if not a.resume_structure:raise ValueError('Use --resume-structure for a validated interrupted run')
        receipt=json.loads((structure/'connection_structure_receipt.json').read_text())
        assert receipt['passed'] and all(receipt[k]==v for k,v in binding.items())
        assert all(digest(a.tree/n)==sha for n,sha in receipt['implementation_sha256'].items())
        assert digest(structure/(original['scene_id']+'.blend'))==receipt['output_blend_sha256']
    else:
        subprocess.run(command(a.blender,a.tree,'revise_connections_scene.py','--scene',a.scene,'--output',structure,
            '--expected-manifest-sha256',binding['source_manifest_sha256'],'--expected-blend-sha256',binding['source_blend_sha256']),check=True)
    mpath=structure/'composition_manifest.runtime.json';m=json.loads(mpath.read_text());plan=m['floor_plan']
    room=next(r for r in plan['rooms'] if r['room_id']=='bath');entities=[e for e in m['entities'] if e['room_id']=='bath']
    code=a.tree/'engine/source/scripts/internal/scene_generation/real_assets'
    if a.layout:
        probe=json.loads(a.layout.read_text())
        assert probe['source_manifest_sha256']==digest(mpath) and probe['profile_sha256']==digest(a.tree/'residential_rules.json')
        assert all(digest(code/n)==sha for n,sha in probe['implementation_sha256'].items())
        assert probe['cases'][0]['room']==room
    else:
        from verify_bathroom_layout import solve
        chosen=solve(plan,room,entities,True)
        assert chosen['feasible_pose_layout'] and not chosen['final_native_pose_errors'],'No feasible bathroom refit within the bounded search'
        probe=dict(schema='rhg.bathroom-pose-probe.v1',source_manifest_sha256=digest(mpath),profile_sha256=digest(a.tree/'residential_rules.json'),
            implementation_sha256={n:digest(code/n) for n in ('bathroom_relations.py','joint_layout.py','residential_soft_layout.py')},
            cases=[dict(name='hallway_entrance',room=room,on=chosen)],physical_qualification_claimed=False)
    probe_path=a.output/'bathroom_layout.json';save(probe_path,probe)
    subprocess.run(command(a.blender,a.tree,'generate_bathroom_scene.py','--scene',structure,'--layout',probe_path,'--output',final),check=True)
    # Only lifecycle metadata changes here; the fixture audit is rebound to the
    # same poses/plan and final manifest bytes before any verification or render.
    mp=final/'composition_manifest.runtime.json';mf=json.loads(mp.read_text())
    mf['connection_revision']['status']='fixtures_refitted_requires_connection_receipt';save(mp,mf)
    audit_path=final/'bathroom_layout_audit.json';audit=json.loads(audit_path.read_text());audit['source_manifest_sha256']=digest(mp);save(audit_path,audit)
    subprocess.run(command(a.blender,a.tree,'verify_connection_revision.py','--scene',final,'--original',a.scene,'--structure',structure),check=True)
    if a.render:
        subprocess.run(command(a.blender,a.tree,'render_connection_revision.py','--scene',final,'--output',a.output/'renders'),check=True)
    print(json.dumps(dict(output=str(final),connection_verification_passed=True,**binding)))
    return 0

if __name__=='__main__':raise SystemExit(main())
