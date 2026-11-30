from __future__ import annotations

import hashlib
import html
import json
import math
import shutil
import sqlite3
from collections import Counter, defaultdict
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from PIL import Image, ImageDraw, ImageFont
from shapely.geometry import LineString, MultiLineString, Polygon
from shapely.ops import unary_union

from packages.core.files import atomic_write_text


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(4 * 1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _font(size: int) -> ImageFont.ImageFont:
    for candidate in (
        Path("/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc"),
        Path("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"),
    ):
        if candidate.is_file():
            return ImageFont.truetype(str(candidate), size=size)
    return ImageFont.load_default()


def _quality_grade(score: float) -> str:
    if score >= 90:
        return "A"
    if score >= 80:
        return "B"
    if score >= 70:
        return "C"
    return "D"


def _descriptor_rows(index: Path) -> list[dict[str, Any]]:
    connection = sqlite3.connect(f"file:{index.resolve()}?mode=ro", uri=True)
    try:
        return [
            json.loads(row[0])
            for row in connection.execute(
                "select descriptor_json from asset_descriptors"
            )
        ]
    finally:
        connection.close()


def _inventory(index: Path, output: Path) -> dict[str, Any]:
    descriptors = [item for item in _descriptor_rows(index) if item.get("status") == "ACTIVE"]
    used = [
        json.loads(path.read_text(encoding="utf-8"))
        for path in sorted((output / "asset_descriptors").glob("*/asset_descriptor.json"))
    ]
    used_entity_by_asset = {
        json.loads(path.read_text(encoding="utf-8"))["asset_id"]: path.parent.name
        for path in sorted((output / "asset_descriptors").glob("*/asset_descriptor.json"))
    }

    source_stats: dict[str, dict[str, Any]] = defaultdict(
        lambda: {
            "active_assets": 0,
            "categories": Counter(),
            "formats": Counter(),
            "licenses": Counter(),
            "grades": Counter(),
            "quality_sums": Counter(),
            "isaac_ready": 0,
            "high_fidelity_tagged": 0,
        }
    )
    category_stats: dict[str, dict[str, Any]] = defaultdict(
        lambda: {
            "active_assets": 0,
            "sources": Counter(),
            "grades": Counter(),
            "quality_total": 0.0,
        }
    )
    for item in descriptors:
        source = str(item.get("source") or "Unknown")
        category = str(item.get("category") or "unknown")
        quality = dict(item.get("quality") or {})
        overall = float(quality.get("overall") or 0.0)
        source_item = source_stats[source]
        source_item["active_assets"] += 1
        source_item["categories"][category] += 1
        source_item["formats"][str(item.get("geometry_format") or "unknown")] += 1
        source_item["licenses"][str(item.get("source_license") or "unknown")] += 1
        source_item["grades"][_quality_grade(overall)] += 1
        for key in ("overall", "geometry", "materials", "realism"):
            source_item["quality_sums"][key] += float(quality.get(key) or 0.0)
        compatibility = dict(item.get("loader_compatibility") or {})
        if compatibility.get("isaac_sim") in {"compatible", "verified"}:
            source_item["isaac_ready"] += 1
        if "high_fidelity" in (item.get("semantic_tags") or []):
            source_item["high_fidelity_tagged"] += 1

        category_item = category_stats[category]
        category_item["active_assets"] += 1
        category_item["sources"][source] += 1
        category_item["grades"][_quality_grade(overall)] += 1
        category_item["quality_total"] += overall

    used_source_counts = Counter(str(item.get("source") or "Unknown") for item in used)
    source_rows = []
    for source, item in sorted(source_stats.items()):
        count = int(item["active_assets"])
        source_rows.append(
            {
                "source": source,
                "used_in_scene": used_source_counts[source],
                "active_assets": count,
                "category_count": len(item["categories"]),
                "top_categories": item["categories"].most_common(8),
                "formats": dict(item["formats"].most_common()),
                "licenses": dict(item["licenses"].most_common()),
                "quality_grade_counts": dict(item["grades"]),
                "quality_average": {
                    key: round(float(item["quality_sums"][key]) / max(count, 1), 2)
                    for key in ("overall", "geometry", "materials", "realism")
                },
                "isaac_ready": int(item["isaac_ready"]),
                "isaac_ready_percent": round(100.0 * item["isaac_ready"] / max(count, 1), 2),
                "high_fidelity_tagged": int(item["high_fidelity_tagged"]),
            }
        )
    category_rows = [
        {
            "category": category,
            "active_assets": int(item["active_assets"]),
            "source_count": len(item["sources"]),
            "sources": dict(item["sources"].most_common()),
            "quality_average": round(
                float(item["quality_total"]) / max(int(item["active_assets"]), 1), 2
            ),
            "quality_grade_counts": dict(item["grades"]),
        }
        for category, item in sorted(
            category_stats.items(), key=lambda value: (-value[1]["active_assets"], value[0])
        )
    ]
    used_rows = []
    for item in used:
        quality = dict(item.get("quality") or {})
        overall = float(quality.get("overall") or 0.0)
        used_rows.append(
            {
                "entity_id": used_entity_by_asset.get(item["asset_id"], "unknown"),
                "asset_id": item["asset_id"],
                "display_name": item.get("display_name"),
                "source": item.get("source"),
                "category": item.get("category"),
                "subcategory": item.get("subcategory"),
                "format": item.get("geometry_format"),
                "dimensions_m": item.get("native_bbox_m"),
                "material_tags": item.get("material_tags") or [],
                "quality": quality,
                "quality_grade": _quality_grade(overall),
                "isaac_compatibility": (item.get("loader_compatibility") or {}).get(
                    "isaac_sim", "not_tested"
                ),
            }
        )
    return {
        "schema_version": "1.0",
        "generated_at": datetime.now(UTC).isoformat(),
        "descriptor_index": str(index.resolve()),
        "descriptor_index_sha256": _sha256(index),
        "active_asset_count": len(descriptors),
        "source_library_count": len(source_rows),
        "category_count": len(category_rows),
        "used_asset_count": len(used_rows),
        "used_source_counts": dict(sorted(used_source_counts.items())),
        "used_assets": used_rows,
        "source_libraries": source_rows,
        "categories": category_rows,
    }


def _render_layout(layout_path: Path, target: Path) -> None:
    layout = json.loads(layout_path.read_text(encoding="utf-8"))
    rooms = list(layout.get("rooms") or [])
    if not rooms:
        polygon = layout.get("room_polygon_xy_m") or []
        rooms = [{"room_id": "room", "room_type": "room", "floor_polygon_xy_m": polygon}]
    all_points = [tuple(point) for room in rooms for point in room["floor_polygon_xy_m"]]
    min_x = min(point[0] for point in all_points)
    max_x = max(point[0] for point in all_points)
    min_y = min(point[1] for point in all_points)
    max_y = max(point[1] for point in all_points)
    width_px, height_px, margin = 1600, 1000, 90
    scale = min(
        (width_px - 2 * margin) / max(max_x - min_x, 1.0e-6),
        (height_px - 2 * margin) / max(max_y - min_y, 1.0e-6),
    )

    def pixel(point: tuple[float, float]) -> tuple[int, int]:
        return (
            int(round(margin + (point[0] - min_x) * scale)),
            int(round(height_px - margin - (point[1] - min_y) * scale)),
        )

    image = Image.new("RGB", (width_px, height_px), (247, 248, 249))
    draw = ImageDraw.Draw(image, "RGBA")
    colors = ((220, 236, 243, 255), (240, 230, 204, 255), (222, 238, 218, 255))
    title_font, room_font, label_font = _font(32), _font(23), _font(17)
    for index, room in enumerate(rooms):
        points = [pixel(tuple(point)) for point in room["floor_polygon_xy_m"]]
        draw.polygon(points, fill=colors[index % len(colors)])
        label_x = min(point[0] for point in points) + 22
        label_y = min(point[1] for point in points) + 18
        room_type = str(room.get("room_type") or "")
        room_label = str(room["room_id"])
        if room_type and room_type != room_label:
            room_label += f"\n{room_type}"
        draw.text(
            (label_x, label_y),
            room_label,
            fill=(31, 42, 51, 255),
            font=room_font,
            anchor="la",
            align="left",
        )
    route = layout.get("route_polygon_xy_m") or []
    if route:
        draw.polygon(
            [pixel(tuple(point)) for point in route],
            fill=(67, 160, 103, 70),
            outline=(28, 121, 65, 230),
            width=4,
        )
    room_boundaries = unary_union(
        [Polygon(room["floor_polygon_xy_m"]).boundary for room in rooms]
    )
    portal_cuts = unary_union(
        [
            LineString(portal["opening_segment_xy_m"]).buffer(1.0e-4, cap_style=2)
            for portal in layout.get("portals") or []
        ]
    )
    visible_walls = room_boundaries.difference(portal_cuts)
    wall_lines = (
        list(visible_walls.geoms)
        if isinstance(visible_walls, MultiLineString)
        else [visible_walls]
    )
    for line in wall_lines:
        if not isinstance(line, LineString):
            continue
        coordinates = list(line.coords)
        for start, end in zip(coordinates, coordinates[1:], strict=False):
            draw.line(
                [pixel(tuple(start)), pixel(tuple(end))],
                fill=(35, 44, 52, 255),
                width=8,
            )
    for portal in layout.get("portals") or []:
        segment = [pixel(tuple(point)) for point in portal["opening_segment_xy_m"]]
        for endpoint in segment:
            draw.ellipse(
                (endpoint[0] - 7, endpoint[1] - 7, endpoint[0] + 7, endpoint[1] + 7),
                fill=(20, 116, 176, 255),
            )
        center = (
            (segment[0][0] + segment[1][0]) // 2,
            (segment[0][1] + segment[1][1]) // 2,
        )
        draw.text(center, portal["portal_id"], fill=(11, 64, 100, 255), font=label_font, anchor="ms")
    task_path = layout_path.parent / "pick_move_place_task.json"
    task = json.loads(task_path.read_text(encoding="utf-8")) if task_path.is_file() else {}
    task_route = [pixel(tuple(point)) for point in task.get("route_waypoints_xy_m") or []]
    if len(task_route) >= 2:
        draw.line(task_route, fill=(13, 137, 169, 255), width=7, joint="curve")
        for point in task.get("portal_waypoints_xy_m") or []:
            center = pixel(tuple(point))
            draw.ellipse(
                (center[0] - 9, center[1] - 9, center[0] + 9, center[1] + 9),
                fill=(255, 255, 255, 255),
                outline=(13, 137, 169, 255),
                width=4,
            )
    entity_records = []
    center_groups: dict[tuple[float, float], list[str]] = defaultdict(list)
    for entity in layout.get("entities") or []:
        center_key = tuple(round(float(value), 5) for value in entity["center_xy_m"])
        center_groups[center_key].append(entity["entity_id"])
        entity_records.append((entity, center_key))
    for entity, center_key in entity_records:
        footprint = entity.get("visual_footprint_xy_m") or []
        if footprint:
            points = [pixel(tuple(point)) for point in footprint]
        else:
            center = entity["center_xy_m"]
            size = entity["footprint_m"]
            points = [
                pixel((center[0] - size[0] / 2, center[1] - size[1] / 2)),
                pixel((center[0] + size[0] / 2, center[1] - size[1] / 2)),
                pixel((center[0] + size[0] / 2, center[1] + size[1] / 2)),
                pixel((center[0] - size[0] / 2, center[1] + size[1] / 2)),
            ]
        draw.polygon(points, fill=(64, 72, 82, 210), outline=(20, 26, 31, 255))
        center = pixel(tuple(entity["center_xy_m"]))
        siblings = center_groups[center_key]
        sibling_index = siblings.index(entity["entity_id"])
        label_x = max(point[0] for point in points) + 12
        label_y = center[1] + int((sibling_index - (len(siblings) - 1) / 2.0) * 28)
        label = entity["entity_id"]
        bounds = draw.textbbox((label_x, label_y), label, font=label_font, anchor="lm")
        draw.rounded_rectangle(
            (bounds[0] - 5, bounds[1] - 3, bounds[2] + 5, bounds[3] + 3),
            radius=3,
            fill=(255, 255, 255, 225),
            outline=(95, 106, 115, 180),
        )
        draw.line((center, (label_x - 5, label_y)), fill=(73, 83, 92, 220), width=2)
        draw.text((label_x, label_y), label, fill=(30, 39, 47, 255), font=label_font, anchor="lm")
    draw.text(
        (margin, 32),
        "RoboHouseGen Metric Layout",
        fill=(25, 35, 44, 255),
        font=title_font,
    )
    draw.text(
        (margin, height_px - 28),
        "Blue endpoints: portal   Cyan: actual task path   Green: route corridor",
        fill=(55, 65, 73, 255),
        font=label_font,
        anchor="ls",
    )
    target.parent.mkdir(parents=True, exist_ok=True)
    image.save(target, format="PNG", optimize=True)


def _dashboard_html(inventory: dict[str, Any]) -> str:
    data = json.dumps(inventory, ensure_ascii=False).replace("</", "<\\/")
    used_rows = "".join(
        "<tr>"
        f"<td><strong>{html.escape(str(item['entity_id']))}</strong><small>{html.escape(str(item['asset_id']))}</small></td>"
        f"<td>{html.escape(str(item['display_name']))}</td>"
        f"<td>{html.escape(str(item['source']))}</td>"
        f"<td>{html.escape(str(item['category']))}</td>"
        f"<td>{' × '.join(f'{float(value):.3f}' for value in item['dimensions_m'])}</td>"
        f"<td><span class='grade grade-{item['quality_grade']}'>{item['quality_grade']}</span> {float(item['quality'].get('overall', 0)):.1f}</td>"
        f"<td>{html.escape(str(item['isaac_compatibility']))}</td>"
        "</tr>"
        for item in inventory["used_assets"]
    )
    source_rows = "".join(
        "<tr>"
        f"<td><strong>{html.escape(item['source'])}</strong></td>"
        f"<td>{item['used_in_scene']}</td><td>{item['active_assets']:,}</td>"
        f"<td>{item['category_count']}</td>"
        f"<td>{item['quality_average']['overall']:.2f}</td>"
        f"<td>{item['quality_average']['geometry']:.2f}</td>"
        f"<td>{item['quality_average']['materials']:.2f}</td>"
        f"<td>{item['isaac_ready_percent']:.2f}%</td>"
        "</tr>"
        for item in inventory["source_libraries"]
    )
    return f"""<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>RoboHouseGen 资产与布局看板</title><style>
:root{{--bg:#f4f6f8;--surface:#fff;--line:#d9e0e6;--text:#1f2933;--muted:#667685;--green:#237a57;--blue:#1769aa;--amber:#a56a00;--red:#a43b35}}
*{{box-sizing:border-box}} body{{margin:0;background:var(--bg);color:var(--text);font:14px/1.5 system-ui,-apple-system,"Noto Sans CJK SC",sans-serif;letter-spacing:0}}
header{{background:#17232d;color:#fff;padding:26px 32px}} header h1{{margin:0 0 5px;font-size:27px}} header p{{margin:0;color:#cbd5dd}}
main{{max-width:1480px;margin:0 auto;padding:24px}} section{{margin:0 0 28px}} h2{{font-size:19px;margin:0 0 12px}}
.metrics{{display:grid;grid-template-columns:repeat(4,minmax(150px,1fr));gap:10px}} .metric{{background:var(--surface);border:1px solid var(--line);border-radius:6px;padding:16px}} .metric b{{display:block;font-size:25px}} .metric span,small{{display:block;color:var(--muted);font-size:12px}}
.layouts{{display:grid;grid-template-columns:1fr 1fr;gap:14px}} figure{{margin:0;background:var(--surface);border:1px solid var(--line);border-radius:6px;overflow:hidden}} figure img{{display:block;width:100%;height:auto}} figcaption{{padding:10px 12px;border-top:1px solid var(--line)}}
.table-wrap{{background:var(--surface);border:1px solid var(--line);border-radius:6px;overflow:auto}} table{{width:100%;border-collapse:collapse;min-width:900px}} th,td{{padding:10px 12px;text-align:left;border-bottom:1px solid #e8edf1;vertical-align:top}} th{{position:sticky;top:0;background:#edf2f5;color:#42525f;font-size:12px}} tr:last-child td{{border-bottom:0}}
.grade{{display:inline-grid;place-items:center;width:24px;height:24px;border-radius:4px;color:#fff;font-weight:700}} .grade-A{{background:var(--green)}} .grade-B{{background:var(--blue)}} .grade-C{{background:var(--amber)}} .grade-D{{background:var(--red)}}
.controls{{display:flex;gap:8px;margin:0 0 10px}} input,select{{border:1px solid #bcc7d0;border-radius:5px;background:#fff;padding:8px 10px;min-width:220px}} code{{font-family:ui-monospace,monospace;font-size:12px}} footer{{color:var(--muted);padding:6px 0 28px}}
@media(max-width:800px){{main{{padding:14px}}.metrics{{grid-template-columns:1fr 1fr}}.layouts{{grid-template-columns:1fr}}header{{padding:20px 16px}}}}
</style></head><body><header><h1>RoboHouseGen 资产与布局看板</h1><p>场景用量、ACTIVE 库存、类别分布与保真度审计</p></header><main>
<section class="metrics"><div class="metric"><b>{inventory['used_asset_count']}</b><span>本场景使用资产</span></div><div class="metric"><b>{inventory['active_asset_count']:,}</b><span>ACTIVE 资产总量</span></div><div class="metric"><b>{inventory['source_library_count']}</b><span>资产来源库</span></div><div class="metric"><b>{inventory['category_count']}</b><span>资产类别</span></div></section>
<section><h2>布局证据</h2><div class="layouts"><figure><img src="layout/metric-v3-layout.png" alt="Metric V3 2D layout"><figcaption>Metric V3 二维图纸：房间、portal、路线与绑定实体</figcaption></figure><figure><img src="layout/rendered-top-view.png" alt="Rendered top view"><figcaption>Blender 实际场景正交顶视图</figcaption></figure></div></section>
<section><h2>本场景实际资产</h2><div class="table-wrap"><table><thead><tr><th>实体 / Asset ID</th><th>名称</th><th>来源库</th><th>类别</th><th>尺寸 m</th><th>质量</th><th>Isaac</th></tr></thead><tbody>{used_rows}</tbody></table></div></section>
<section><h2>来源库库存与平均保真度</h2><div class="table-wrap"><table><thead><tr><th>来源库</th><th>场景使用</th><th>ACTIVE</th><th>类别数</th><th>综合质量</th><th>几何</th><th>材质</th><th>Isaac Ready</th></tr></thead><tbody>{source_rows}</tbody></table></div></section>
<section><h2>类别库存</h2><div class="controls"><input id="query" type="search" placeholder="筛选类别或来源库"><select id="source"><option value="">全部来源库</option></select></div><div class="table-wrap"><table><thead><tr><th>类别</th><th>ACTIVE 数量</th><th>来源库数</th><th>综合质量均值</th><th>A/B/C/D</th><th>来源分布</th></tr></thead><tbody id="categories"></tbody></table></div></section>
<footer>索引：<code>{html.escape(inventory['descriptor_index'])}</code><br>SHA-256：<code>{inventory['descriptor_index_sha256']}</code><br>生成时间：{inventory['generated_at']}</footer>
</main><script>const DATA={data};const body=document.querySelector('#categories'),q=document.querySelector('#query'),source=document.querySelector('#source');
const sources=[...new Set(DATA.categories.flatMap(x=>Object.keys(x.sources)))].sort();sources.forEach(x=>source.add(new Option(x,x)));
function render(){{const needle=q.value.trim().toLowerCase(),selected=source.value;const rows=DATA.categories.filter(x=>(!needle||(x.category+' '+Object.keys(x.sources).join(' ')).toLowerCase().includes(needle))&&(!selected||x.sources[selected])).map(x=>`<tr><td><strong>${{x.category}}</strong></td><td>${{x.active_assets.toLocaleString()}}</td><td>${{x.source_count}}</td><td>${{x.quality_average.toFixed(2)}}</td><td>A ${{x.quality_grade_counts.A||0}} / B ${{x.quality_grade_counts.B||0}} / C ${{x.quality_grade_counts.C||0}} / D ${{x.quality_grade_counts.D||0}}</td><td>${{Object.entries(x.sources).map(([k,v])=>`${{k}}: ${{v}}`).join('<br>')}}</td></tr>`);body.innerHTML=rows.join('')||'<tr><td colspan="6">无匹配结果</td></tr>'}}q.addEventListener('input',render);source.addEventListener('change',render);render();</script></body></html>"""


def build_asset_first_delivery_reports(output: Path, descriptor_index: Path) -> dict[str, Any]:
    output = output.resolve()
    reports = output / "reports"
    layout_dir = reports / "layout"
    layout_dir.mkdir(parents=True, exist_ok=True)
    layout_path = (
        output / "metric_layout_spec_v3.json"
        if (output / "metric_layout_spec_v3.json").is_file()
        else output / "metric_layout_spec.json"
    )
    _render_layout(layout_path, layout_dir / "metric-v3-layout.png")
    top_view = output / "validation_views" / "005_metric_top.png"
    if top_view.is_file():
        shutil.copy2(top_view, layout_dir / "rendered-top-view.png")
    placement_blueprint = output / "rich_metric_blueprint.png"
    if placement_blueprint.is_file():
        shutil.copy2(placement_blueprint, layout_dir / "asset-placement-blueprint.png")
    inventory = _inventory(descriptor_index.resolve(), output)
    atomic_write_text(
        reports / "asset_inventory.json",
        json.dumps(inventory, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
    )
    atomic_write_text(reports / "asset_dashboard.html", _dashboard_html(inventory))
    artifacts = [
        path
        for path in (
            layout_dir / "metric-v3-layout.png",
            layout_dir / "rendered-top-view.png",
            layout_dir / "asset-placement-blueprint.png",
            reports / "asset_inventory.json",
            reports / "asset_dashboard.html",
        )
        if path.is_file()
    ]
    manifest = {
        "schema_version": "1.0",
        "reports_dir": str(reports),
        "layout_source": str(layout_path),
        "artifacts": [
            {
                "path": str(path.relative_to(output)),
                "sha256": _sha256(path),
                "size_bytes": path.stat().st_size,
            }
            for path in artifacts
        ],
    }
    atomic_write_text(
        reports / "report_manifest.json",
        json.dumps(manifest, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
    )
    return manifest
