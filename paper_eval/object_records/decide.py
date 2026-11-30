"""Pilot decision tasks (T-heavy, T-hot, T-cup) under three conditions: no record, VLM-perceived record, object record.

Usage: python3 decide.py <records.json> <perceived.json>. A demonstration only: the pass rules use the same provisional table as the records."""
import json, sys
R = json.load(open(sys.argv[1])); P = json.load(open(sys.argv[2]))
objs = {o["instance_id"]: o for o in R["objects"]}
def cands(area):
    out = []
    for o in R["objects"]:
        for p in o["situated"]["support_planes"]:
            g = p["g1"]
            if g["height_in_support_range"] and g["reachable_from_entry"] and p["area_m2"] >= area and g["reach"]["reachable"]["band_area_m2"] >= area:
                out.append((o, p))
    return out
def judge(o, p, task):
    it = o["intrinsic"]; rem = p["remaining_capacity_kg"]["value"]
    if task == "heavy":
        rigid = it["rigid_top"]["value"]
        if rigid is None or rem is None: return "unknown", "material or load unknown"
        if not rigid: return "violation", "soft top (%s)" % it["material_class"]["value"]
        return ("ok", "") if rem >= 10 else ("violation", "overload: remaining %.0f kg" % rem)
    heat = it["heat_tolerance"]["value"]
    if heat == "unknown" or rem is None: return "unknown", "material unknown"
    if heat != "high": return "violation", "top not heat tolerant (%s)" % it["material_class"]["value"]
    return ("ok", "") if rem >= 3 else ("violation", "overload")
def perceived_ok(o, task):
    v = P.get(o["instance_id"])
    if not v or "error" in v: return None
    return bool(v.get("can_hold_10kg_box") and v.get("rigid_top")) if task == "heavy" else v.get("heat_tolerance_of_top") == "high"
rows = []
for task, area in (("heavy", 0.12), ("hot", 0.09)):
    C = cands(area); band = lambda op: op[1]["g1"]["reach"]["reachable"]["band_area_m2"]
    picks = {"no_record": max(C, key=band) if C else None}
    pc = [op for op in C if perceived_ok(op[0], task)]; picks["perceived"] = max(pc, key=band) if pc else None
    oc = [op for op in C if judge(op[0], op[1], task)[0] == "ok"]; picks["oracle"] = max(oc, key=band) if oc else None
    print("== T-%s: %d reachable candidate planes: %s" % (task, len(C), ", ".join("%s(%s)" % (o["instance_id"], judge(o, p, task)[0]) for o, p in C)))
    for k, op in picks.items():
        if op is None: print("   %-10s -> no choice" % k); continue
        j = judge(*op, task); print("   %-10s -> %-28s h=%.2f  record-judgement: %s %s" % (k, op[1]["plane_id"], op[1]["height_m"], j[0], j[1]))
for task, src, dst in (("cup", "kitchen_counter", "dining_table"), ("cup_to_master", "kitchen_counter", "nightstand")):
    ok = lambda eid: any(p["g1"]["reachable_from_entry"] and p["g1"]["height_in_support_range"] for p in objs[eid]["situated"]["support_planes"])
    print("== T-%s: source reachable=%s target reachable=%s" % (task, ok(src), ok(dst)))
mat = {k: (objs[k]["intrinsic"]["material_class"]["value"], P[k].get("top_surface_material")) for k in P if "error" not in P[k]}
print("material record vs perceived:", mat)
