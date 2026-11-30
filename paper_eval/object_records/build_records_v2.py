import json, sys, math, hashlib, yaml
from shapely.geometry import Polygon, Point, box
from shapely.ops import unary_union
from shapely import affinity
G, S, OUT = sys.argv[1], sys.argv[2], sys.argv[3]
T = json.load(open("physics_tables_v2_PROVISIONAL.json"))
from pathlib import Path
S = str(Path(S) / 'src') if (Path(S) / 'src/engine').is_dir() else S
g1 = yaml.safe_load(open(S + "/engine/source/configs/robots/task_constraints_v1.yaml"))["robots"]["g1"]
sm = json.load(open(G + "/SceneManifest.v16.json"))
attrs = {}
for line in open(G + "/consumed_attribute_records.jsonl"):
    r = json.loads(line); attrs[r["asset_id"]] = r["attributes"]
TBL = "table:physics_tables@" + T["version"]

def cat_key(e):
    eid, role = e["entity_id"], e.get("role", "")
    if eid == "media_console": return "media_console"
    if eid == "kitchen_counter": return "kitchen_counter"
    if role == "oven": return "stove"
    if role == "side_table": return "nightstand"
    if role == "lamp": return "table_lamp" if (e.get("supported_by_entity_id") or e.get("support_entity_id")) else "floor_lamp"
    if role == "sink": return "bathroom_sink"
    return role or e.get("category")

def material_of(a, category=None):
    """Material class of the surface region that matters for the category (countertop, mattress, seat...), else of the whole object."""
    m = (a.get("materials") or {}).get("value") or {}
    app = (m.get("appearance") or {}).get("appearance") or []
    if not app: return "unknown", None, None, None, None
    def classify(x):
        text = str(x.get("material_appearance", "")).lower()
        for cls, kws in T["material_keywords"].items():
            if any(k in text for k in kws): return cls
        return None
    for key in T.get("surface_regions", {}).get(category, []):
        hit = [x for x in app if key in str(x.get("region") or x.get("part") or x.get("component") or "").lower() and classify(x)]
        if hit:
            best = max(hit, key=lambda x: x.get("confidence") or 0)
            return classify(best), best.get("material_appearance"), best.get("confidence"), str(best.get("region") or best.get("part") or best.get("component")), "surface_region"
    best = max(app, key=lambda x: x.get("confidence") or 0)
    text = " ".join(str(x.get("material_appearance", "")) for x in app).lower()
    first = str(best.get("material_appearance", "")).lower()
    for src_text in (first, text):
        for cls, kws in T["material_keywords"].items():
            if any(k in src_text for k in kws): return cls, best.get("material_appearance"), best.get("confidence"), None, "whole_object"
    return "unknown", best.get("material_appearance"), best.get("confidence"), None, "whole_object"


def footprint(e):
    w, d = e["dimensions_m"][0], e["dimensions_m"][1]; cx, cy = e.get("actual_center_xy_m") or e["center_xy_m"]
    return affinity.rotate(box(cx - w / 2, cy - d / 2, cx + w / 2, cy + d / 2), e.get("yaw_deg", 0.0), origin=(cx, cy))

ents = sm["entities"]; byid = {e["entity_id"]: e for e in ents}
parent = {e["entity_id"]: (e.get("supported_by_entity_id") or e.get("support_entity_id")) for e in ents}
rooms = {r["room_id"]: r for r in sm["rooms"]}
r_body = max(g1["body_width_m"], g1["body_depth_m"]) / 2 + g1["depth_model"]["body_edge_clearance_m"]
portals = sm["portals"]; wall_t = sm.get("wall_thickness_m", 0.2)
MI = json.load(open("mask_index.json"))
walls = [box(lo[0], lo[1], hi[0], hi[1]) for lab, (lo, hi) in MI["aabb"].items()
         if lab.startswith("structure:wall") and lo[2] < 1.0 and hi[2] > 0.3]
house = unary_union([box(*r["bounds_m"]).buffer(wall_t * 0.75, join_style=2) for r in sm["rooms"]]).difference(unary_union(walls))
floor_obst = unary_union([footprint(e) for e in ents if not parent[e["entity_id"]]])
free = house.buffer(-r_body).difference(floor_obst.buffer(r_body))
comps = list(free.geoms) if free.geom_type == "MultiPolygon" else [free]
entry = next((p for p in portals if "entry" in p["portal_id"]), None)
entry_comp = None
if entry:
    (x0, y0), (x1, y1) = entry["opening_segment_xy_m"]; mid = Point((x0 + x1) / 2, (y0 + y1) / 2)
    entry_comp = min(range(len(comps)), key=lambda i: comps[i].distance(mid))

def depth_at(h, tier):
    rows = g1["depth_table"]; best = min(rows, key=lambda r: abs(r["height_m"] - h)); return best[tier + "_m"]

def interp_plane(e, plane):
    (lx0, ly0, lz0), (lx1, ly1, lz1) = plane["bbox_m"]
    cx, cy = e.get("actual_center_xy_m") or e["center_xy_m"]
    poly = affinity.rotate(box(cx + lx0, cy + ly0, cx + lx1, cy + ly1), e.get("yaw_deg", 0.0), origin=(cx, cy))
    return poly, e.get("base_z_m", 0.0) + plane["height_m"]

records = []
for e in ents:
    a = attrs.get(e["asset_id"], {}); ck = cat_key(e)
    mcls, mtext, mconf, mregion, mscope = material_of(a, ck); mt = dict(T["material"][mcls])
    override = T.get("category_overrides", {}).get(ck) or {}
    if "heat" in override: mt["heat"] = override["heat"]
    mass = T["category_mass_kg"].get(ck)
    rec = {"instance_id": e["entity_id"], "asset_id": e["asset_id"], "category": ck, "room_id": e.get("room_id"),
           "geometry": {"center_xy_m": e.get("actual_center_xy_m") or e["center_xy_m"], "yaw_deg": e.get("yaw_deg"), "dimensions_m": e["dimensions_m"], "base_z_m": e.get("base_z_m")},
           "intrinsic": {
               "material_class": {"value": mcls, "evidence_text": mtext, "region": mregion, "scope": mscope, "source": "asset_annotation(materials.appearance, inferred)+" + TBL, "confidence": mconf},
               "mass_kg": {"value": mass, "source": TBL if mass is not None else "unknown"},
               "friction": {"value": [mt["mu_s"], mt["mu_d"]], "source": TBL},
               "fragility": {"value": mt["fragility"], "source": TBL}, "heat_tolerance": {"value": mt["heat"], "source": TBL + ("+category_override" if "heat" in override else "")},
               "rigid_top": {"value": mt["rigid"], "source": TBL},
               "installation": {"value": ((a.get("installation") or {}).get("value") or {}).get("type"), "source": "asset_annotation(installation)"},
               "kinematics": {"value": len(((a.get("source_kinematics") or {}).get("value") or {}).get("joints") or []), "source": "asset_annotation(source_kinematics)", "unit": "joint_count"}},
           "situated": {"supported_by": parent[e["entity_id"]], "children": [k for k, v in parent.items() if v == e["entity_id"]], "support_planes": [], "non_placement_planes": []}}
    planes = ((a.get("support") or {}).get("value") or {}).get("upward_planes") or []
    nominal = T["category_nominal_top_load_kg"].get(ck)
    if nominal is not None and mcls == "glass": nominal *= T["glass_top_load_factor"]
    child_load = sum((T["category_mass_kg"].get(cat_key(byid[c])) or 0) for c in rec["situated"]["children"])
    good = [p for p in planes if p.get("area_m2", 0) >= 0.03]
    good.sort(key=lambda p: -p["area_m2"])
    for i, p in enumerate(good[:3]):
        poly, hz = interp_plane(e, p)
        reach = {}
        near = poly.buffer(r_body + 0.06)
        cands = [k for k, c in enumerate(comps) if c.intersects(near)]
        for tier in ("comfort", "reachable", "edge"):
            dep = depth_at(hz, tier)
            band = None
            for k in cands:
                stand = comps[k].intersection(near)
                edge_band = poly.intersection(stand.buffer(r_body + 0.06 + dep))
                band = edge_band if band is None else band.union(edge_band)
            reach[tier] = {"depth_m": round(dep, 3), "band_area_m2": round(band.area, 4) if band is not None else 0.0}
        in_range = g1["support_height_range_m"][0] <= hz <= g1["support_height_range_m"][1]
        load_here = child_load if i == 0 else 0.0
        target = rec["situated"]["non_placement_planes"] if ck in T.get("no_placement_surface", {}) else rec["situated"]["support_planes"]
        target.append({
            "plane_id": "%s/p%d" % (e["entity_id"], i), "height_m": round(hz, 3), "area_m2": round(p["area_m2"], 4),
            "extent_m": [round(poly.minimum_rotated_rectangle.exterior.length / 2 - 0, 3)],
            "polygon_xy": [list(map(lambda v: round(v, 3), xy)) for xy in list(poly.exterior.coords)[:-1]],
            "source": "measured(asset support.upward_planes)+placed pose", "not_a_place_because": T.get("no_placement_surface", {}).get(ck),
            "nominal_load_kg": {"value": nominal, "source": TBL if nominal is not None else "unknown"},
            "current_load_kg": {"value": load_here, "source": "derived(children mass, " + TBL + ")"},
            "remaining_capacity_kg": {"value": (nominal - load_here) if nominal is not None else None, "source": "derived"},
            "g1": {"height_in_support_range": in_range, "standing_components": cands, "reachable_from_entry": (entry_comp in cands) if entry_comp is not None else None, "reach": reach}})
    records.append(rec)
doc = {"schema": "object_records.v1-pilot", "scene_dir": G, "tables": T["version"], "tables_status": T["status"],
       "g1_profile": {"body_radius_m": round(r_body, 3), "support_height_range_m": g1["support_height_range_m"]},
       "free_space_components": len(comps), "entry_component": entry_comp, "objects": records}
s = json.dumps(doc, indent=1, sort_keys=True, ensure_ascii=False); open(OUT, "w").write(s)
print("walls", len(walls), "| comp rooms", [sorted({x["room_id"] for x in sm["rooms"] if c.intersects(box(*x["bounds_m"]).buffer(-0.3))}) for c in comps]); print("sha256", hashlib.sha256(s.encode()).hexdigest()[:16], "| objects", len(records), "| free components", len(comps), "entry comp", entry_comp)
for r in records:
    sp = r["situated"]["support_planes"]
    print("%-26s %-15s mat=%-13s(%s) mass=%s planes=%s" % (r["instance_id"], r["category"], r["intrinsic"]["material_class"]["value"], str(r["intrinsic"]["material_class"]["evidence_text"])[:28],
          r["intrinsic"]["mass_kg"]["value"], [(p["height_m"], p["area_m2"], p["remaining_capacity_kg"]["value"], p["g1"]["reachable_from_entry"], p["g1"]["reach"]["reachable"]["band_area_m2"]) for p in sp]))
