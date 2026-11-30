#!/usr/bin/env python3
"""Build a read-only, offline dashboard from collection logs and scene packages."""
from __future__ import annotations

import argparse
from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone
import hashlib
import html
import json
import math
import os
from pathlib import Path
import re
import shutil
import statistics
import sys
import tempfile
import time

try:
    from PIL import Image
except ImportError:
    Image = None


UTC = timezone.utc
STAGES = ("build_shell", "prepare", "execute", "select", "package", "render_audit", "render_presentation")
DISPLAY_STAGES = ("build_shell", "prepare", "execute", "package", "render_presentation")
TERMINAL = {"success", "failed", "orphaned"}
WATCHED = {"worker_meta.json", "SUCCESS.json", "FAILED", "ORPHANED.json", "render.finished"}
WATCHED.update(stage + suffix for stage in STAGES for suffix in (".started", ".finished", ".rc", ".log"))
IDLE = {"", "-", "idle", "none"}


def read_json(path):
    try:
        value = json.loads(Path(path).read_text(encoding="utf-8"))
        return value if isinstance(value, dict) else None
    except (OSError, ValueError, UnicodeError):
        return None


def read_text(path):
    try:
        return Path(path).read_text(encoding="utf-8", errors="replace").strip()
    except OSError:
        return ""


def parse_time(value):
    try:
        if isinstance(value, (float, int)) and not isinstance(value, bool):
            return datetime.fromtimestamp(value, UTC)
        if not isinstance(value, str) or not value.strip():
            return None
        result = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
        return (result if result.tzinfo else result.astimezone()).astimezone(UTC)
    except (ValueError, TypeError, OverflowError, OSError):
        return None


def iso(value):
    return value.isoformat() if value else None


def duration(start, end):
    return (end - start).total_seconds() if start and end and end >= start else None


def percentile(values, fraction):
    if not values:
        return None
    ordered = sorted(values)
    position = (len(ordered) - 1) * fraction
    lower = int(position)
    return ordered[lower] + (ordered[min(lower + 1, len(ordered) - 1)] - ordered[lower]) * (position - lower)


def entries(path):
    try:
        with os.scandir(path) as stream:
            return list(stream)
    except OSError:
        return []


def fingerprint(path):
    """Check file mtimes as well as directory entries; overwrites need not touch the directory."""
    result = []
    for entry in entries(path):
        if entry.name in WATCHED:
            try:
                stat = entry.stat()
                result.append((entry.name, stat.st_mtime_ns, stat.st_size))
            except OSError:
                continue
    return tuple(sorted(result))


def normalize_error(value):
    value = re.sub(r"(?:[A-Za-z]:[\\/]|/)[^\s\"'<>:,;]+", "<path>", value)
    value = re.sub(r"\b[0-9a-fA-F]{12,}\b", "<id>", value)
    value = re.sub(r"\d+(?:\.\d+)?", "<n>", value)
    return " ".join(value.split())[:400]


def error_summary(path, reason):
    preferred = {"build_failed": "build_shell", "floorplan_mismatch": "build_shell",
                 "prepare_failed": "prepare", "execute_failed": "execute",
                 "package_failed": "package", "render_failed": "render_presentation"}.get(reason)
    stages = [preferred] if preferred else []
    stages += [s for s in reversed(STAGES) if s not in stages]
    for stage in stages:
        try:
            with (path / (stage + ".log")).open("rb") as stream:
                stream.seek(0, os.SEEK_END)
                stream.seek(max(0, stream.tell() - 65536))
                tail = stream.read().decode("utf-8", errors="replace")
        except OSError:
            continue
        matches = re.findall(r'"error"\s*:\s*("(?:\\.|[^"\\])*")', tail)
        if matches:
            try:
                return normalize_error(json.loads(matches[-1]))
            except ValueError:
                pass
        for line in reversed(tail.splitlines()):
            if re.match(r"^\s*(?:[\w.]*?(?:Error|Exception)|KeyboardInterrupt|SystemExit)\b", line):
                return normalize_error(line)
    return "未找到错误摘要"


def parse_case(path, signature):
    names = {item[0] for item in signature}
    meta = read_json(path / "worker_meta.json") or {}
    success = read_json(path / "SUCCESS.json") if "SUCCESS.json" in names else None
    orphan = read_json(path / "ORPHANED.json") if "ORPHANED.json" in names else None
    reason = read_text(path / "FAILED").splitlines() if "FAILED" in names else []
    status = "success" if success is not None else "failed" if reason else "orphaned" if orphan is not None else None
    times = {}
    for stage in STAGES:
        for suffix in ("started", "finished"):
            name = stage + "." + suffix
            times[name] = parse_time(read_text(path / name)) if name in names else None
    finish = parse_time(read_text(path / "render.finished")) if "render.finished" in names else None
    if status == "failed":
        finish = max((t for name, t in times.items() if name.endswith(".finished") and t), default=None)
    elif status == "orphaned":
        finish = parse_time((orphan or {}).get("recorded_at"))
    marker_time = None
    if status:
        marker = {"success": "SUCCESS.json", "failed": "FAILED", "orphaned": "ORPHANED.json"}[status]
        marker_time = next((parse_time(mtime / 1e9) for name, mtime, _ in signature if name == marker), None)
    if status is None and (meta or any(times.values())):
        status = "running"
    return {
        "case_id": path.name, "status": status, "log_dir": str(path),
        "completed_at": iso(finish), "_marker_time": iso(marker_time),
        "started_at": iso(times.get("build_shell.started")),
        "duration_seconds": duration(times.get("build_shell.started"),
                                     parse_time(read_text(path / "render.finished"))) if status == "success" else None,
        "stage_durations_seconds": {
            stage: duration(times.get(stage + ".started"), times.get(stage + ".finished"))
            for stage in DISPLAY_STAGES
        },
        "failure_reason": reason[0].strip() if reason else None,
        "error_summary": error_summary(path, reason[0].strip()) if reason and status == "failed" else None,
        "dataset_dir": (success or {}).get("dataset_dir"),
        "plan_id": meta.get("selected_plan_id"), "seed": meta.get("seed"),
    }


def atomic_write(path, writer):
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temporary = tempfile.mkstemp(prefix=".dashboard-", suffix=".tmp", dir=str(path.parent))
    os.close(fd)
    try:
        writer(Path(temporary))
        os.replace(temporary, path)
    finally:
        try:
            os.unlink(temporary)
        except FileNotFoundError:
            pass


def atomic_text(path, value):
    atomic_write(path, lambda temporary: temporary.write_text(value, encoding="utf-8"))


def complete_png(path):
    try:
        with path.open("rb") as stream:
            if stream.read(8) != b"\x89PNG\r\n\x1a\n":
                return False
            stream.seek(-12, os.SEEK_END)
            return stream.read() == b"\x00\x00\x00\x00IEND\xaeB\x60\x82"
    except OSError:
        return False


def copy_png(source, destination):
    shutil.copyfile(source, destination)
    if not complete_png(destination):
        raise OSError("PNG is incomplete: " + str(source))


def summarize(cases, now):
    counts = Counter(c["status"] for c in cases)
    recent = [c for c in cases if c["status"] in {"success", "failed"}
              and c["completed_at"] and 0 <= (now - parse_time(c["completed_at"])).total_seconds() <= 3600]
    durations = [c["duration_seconds"] for c in cases if c["status"] == "success" and c["duration_seconds"] is not None]
    completed = counts["success"] + counts["failed"]
    return {
        **{key: counts[key] for key in ("success", "failed", "running", "orphaned")},
        "completed": completed, "success_rate": counts["success"] / completed if completed else 0,
        "completed_last_hour": len(recent),
        "throughput_per_hour": sum(c["status"] == "success" for c in recent),
        "duration_median_seconds": statistics.median(durations) if durations else None,
        "duration_p90_seconds": percentile(durations, 0.9),
    }


class Dashboard:
    def __init__(self, log_roots, dataset, out, target=1000, title="住宅场景批量采集实时看板",
                 thumb_width=480, refresh_interval=60):
        self.log_roots = {name: Path(path) for name, path in log_roots.items()}
        self.dataset, self.out = Path(dataset), Path(out)
        self.target, self.title, self.thumb_width = target, title, thumb_width
        self.refresh_interval = refresh_interval
        self._cache = {}
        self._queues = {}

    def _scan(self):
        cases, machines, live = [], [], set()
        for name, root in self.log_roots.items():
            state = read_json(root / "queue_state.json")
            if state is not None:
                self._queues[name] = state
            state = self._queues.get(name, {})
            completed = state.get("completed", [])
            completed = {c["case_id"]: c for c in completed
                         if isinstance(c, dict) and isinstance(c.get("case_id"), str)
                         and isinstance(c.get("status"), str)
                         and c["status"] in TERMINAL} if isinstance(completed, list) else {}
            slots = state.get("slots", [])
            slots = [s for s in slots if isinstance(s, dict)] if isinstance(slots, list) else []
            active = {str(s.get("case") or "").strip() for s in slots}
            active = {c for c in active if c.lower() not in IDLE}
            paths = {}
            for entry in entries(root):
                try:
                    if entry.is_dir() and not entry.name.startswith("."):
                        paths[entry.name] = Path(entry.path)
                except OSError:
                    continue
            records = []
            for case_id in sorted(set(paths) | set(completed) | active):
                # Queue identifiers are names, never paths supplied by the input JSON.
                if Path(case_id).name != case_id or case_id in {".", ".."}:
                    continue
                path = paths.get(case_id, root / case_id)
                key = (name, case_id)
                live.add(key)
                signature = fingerprint(path)
                cached = self._cache.get(key)
                if cached and cached[0] == signature:
                    record = dict(cached[1])
                else:
                    record = parse_case(path, signature)
                    if record["status"] in TERMINAL:
                        self._cache[key] = (signature, dict(record))
                    else:
                        self._cache.pop(key, None)
                previous = completed.get(case_id, {})
                if record["status"] not in TERMINAL and previous:
                    record["status"] = previous["status"]
                    record["completed_at"] = iso(parse_time(previous.get("time")))
                if record["status"] in TERMINAL and not record["completed_at"]:
                    record["completed_at"] = iso(parse_time(previous.get("time"))) or record["_marker_time"]
                record.pop("_marker_time", None)
                if record["status"] is None and case_id in active:
                    record["status"] = "running"
                if record["status"] is None:
                    continue
                if record["status"] == "failed" and not record["failure_reason"]:
                    record.update(failure_reason="unknown", error_summary="未找到错误摘要")
                record["machine"] = name
                records.append(record)
            running_ids = {c["case_id"] for c in records if c["status"] == "running"}
            busy = sum(str(s.get("case") or "").strip() in running_ids for s in slots)
            machines.append({"name": name, "log_root": str(root), "busy_slots": busy, "slots": slots})
            cases.extend(records)
        self._cache = {key: value for key, value in self._cache.items() if key in live}
        return cases, machines

    def _dataset_index(self):
        result = defaultdict(list)
        for area in entries(self.dataset):
            try:
                if not area.is_dir():
                    continue
            except OSError:
                continue
            for scene in entries(area.path):
                try:
                    if scene.is_dir() and "__" in scene.name:
                        result[scene.name.rsplit("__", 1)[1]].append(Path(scene.path))
                except OSError:
                    continue
        return result

    def _gallery(self, cases):
        recent = sorted((c for c in cases if c["status"] == "success"),
                        key=lambda c: (c["completed_at"] or "", c["machine"], c["case_id"]), reverse=True)[:50]
        gallery, keep, index = [], set(), None
        previous_images = [Path(e.path) for e in entries(self.out / "img")
                           if e.name.endswith(".png") and not re.search(r"-w\d+\.png$", e.name)]
        for case in recent:
            token = hashlib.sha256((case["machine"] + "\0" + case["log_dir"]).encode()).hexdigest()[:12]
            safe_id = re.sub(r"[^A-Za-z0-9_.-]", "_", case["case_id"])
            stem = "scene-" + safe_id + "-" + token
            scene = None
            pointer = case.get("dataset_dir")
            if isinstance(pointer, str) and pointer:
                candidate = Path(pointer)
                if not candidate.is_absolute():
                    candidate = self.dataset / candidate
                try:
                    if candidate.is_dir():
                        scene = candidate
                except OSError:
                    pass
            if scene is None:
                if index is None:
                    index = self._dataset_index()
                candidates = index.get(case["case_id"], [])
                matching = [p for p in candidates if p.name == str(case.get("plan_id")) + "__" + case["case_id"]]
                if len(matching or candidates) == 1:
                    scene = (matching or candidates)[0]
            item = dict(case, image=None, thumbnail=None, image_source=None, area_m2=None)
            source = None
            if scene is not None:
                info = read_json(scene / "rp1_scene_info.json") or {}
                item["plan_id"] = info.get("source_plan_id") or item["plan_id"] or scene.name.rsplit("__", 1)[0]
                item["area_m2"] = info.get("area_m2")
                item["area_bin"] = info.get("area_bin")
                sources = sorted((Path(e.path) for e in entries(scene / "renders" / "presentation")
                                  if e.name.lower().endswith(".png")), key=lambda p: p.name)

                def priority(path):
                    name = path.name.lower()
                    return (0 if "living_human_view" in name else 1 if "diagnostic_top" in name
                            else 2 if "human_view" in name else 3, name)

                if sources:
                    source = next((p for p in sorted(sources, key=priority) if complete_png(p)), None)
            if source is not None:
                # A new preferred view gets its own copy; unchanged images remain untouched.
                view_token = hashlib.sha256(str(source).encode()).hexdigest()[:8]
                original = self.out / "img" / (stem + "-" + view_token + ".png")
            else:
                original = next((p for p in previous_images if p.name.startswith(stem + "-")),
                                self.out / "img" / (stem + ".png"))
            thumb = original.with_name(original.stem + "-w%d.png" % self.thumb_width)
            keep.update((original.name, thumb.name))
            if source is not None or original.is_file():
                try:
                    if not complete_png(original):
                        if source is None:
                            raise OSError("no complete source PNG")
                        atomic_write(original, lambda temporary: copy_png(source, temporary))
                    if not complete_png(thumb):
                        def make_thumb(temporary):
                            if Image is not None:
                                try:
                                    with Image.open(original) as image:
                                        resampling = getattr(Image, "Resampling", Image)
                                        image.thumbnail((self.thumb_width, max(1, image.height)), resampling.LANCZOS)
                                        image.save(temporary, format="PNG")
                                    return
                                except (OSError, ValueError, SyntaxError):
                                    pass
                            shutil.copyfile(original, temporary)
                        atomic_write(thumb, make_thumb)
                    item.update(image="img/" + original.name, thumbnail="img/" + thumb.name,
                                image_source=str(source) if source else None)
                except OSError:
                    # NAS files can disappear between the directory listing and the copy.
                    pass
            gallery.append(item)
        return gallery, keep

    def refresh(self, now=None):
        now = (now or datetime.now(UTC)).astimezone(UTC)
        cases, machines = self._scan()
        totals = summarize(cases, now)
        remaining = max(0, self.target - totals["success"])
        eta = now if remaining == 0 else (now + timedelta(hours=remaining / totals["throughput_per_hour"])
                                         if totals["throughput_per_hour"] else None)
        totals.update(target=self.target, progress_percent=min(100, totals["success"] / self.target * 100), eta=iso(eta))
        for machine in machines:
            machine.update(summarize([c for c in cases if c["machine"] == machine["name"]], now))
        hours = {}
        for offset in range(24):
            hours[iso(now.replace(minute=0, second=0, microsecond=0) - timedelta(hours=offset))] = Counter()
        failures = defaultdict(list)
        for case in cases:
            if case["status"] in {"success", "failed"} and case["completed_at"]:
                hour = iso(parse_time(case["completed_at"]).replace(minute=0, second=0, microsecond=0))
                hours.setdefault(hour, Counter())[case["status"]] += 1
            if case["status"] == "failed":
                failures[case["failure_reason"]].append(case)
        hourly = []
        for hour, counts in sorted(hours.items()):
            total = counts["success"] + counts["failed"]
            hourly.append({"hour": hour, "success": counts["success"], "failed": counts["failed"],
                           "success_rate": counts["success"] / total if total else None})
        failure_reasons = []
        for reason, records in sorted(failures.items(), key=lambda pair: (-len(pair[1]), pair[0])):
            counts = Counter(c["error_summary"] for c in records)
            errors = []
            for summary, count in counts.most_common(3):
                example = next(c for c in records if c["error_summary"] == summary)
                errors.append({"summary": summary, "count": count,
                               "example": {key: example[key] for key in ("case_id", "machine", "log_dir")}})
            failure_reasons.append({"reason": reason, "count": len(records), "errors": errors})
        stage_medians = {}
        for stage in DISPLAY_STAGES:
            values = [c["stage_durations_seconds"][stage] for c in cases if c["status"] == "success"
                      and c["stage_durations_seconds"][stage] is not None]
            stage_medians[stage] = statistics.median(values) if values else None
        gallery, keep = self._gallery(cases)
        status = {"schema": "rhg.collection_dashboard.v1", "title": self.title, "generated_at": iso(now),
                  "refresh_interval_seconds": self.refresh_interval, "totals": totals, "machines": machines,
                  "hourly": hourly, "failure_reasons": failure_reasons,
                  "stage_duration_medians_seconds": stage_medians, "recent_successes": gallery, "cases": cases}
        atomic_text(self.out / "status.json", json.dumps(status, ensure_ascii=False, indent=2, allow_nan=False) + "\n")
        atomic_text(self.out / "index.html", render_html(status))
        for entry in entries(self.out / "img"):
            if entry.name.startswith("scene-") and entry.name.endswith(".png") and entry.name not in keep:
                try:
                    Path(entry.path).unlink()
                except OSError:
                    pass
        return status


def escape(value):
    return html.escape(str(value if value is not None else "--"), quote=True)


def show_time(value):
    parsed = parse_time(value)
    return parsed.astimezone().strftime("%Y-%m-%d %H:%M:%S %Z") if parsed else "--"


def show_duration(value):
    if value is None:
        return "--"
    if value < 60:
        return "%.1f 秒" % value
    if value < 3600:
        return "%.1f 分钟" % (value / 60)
    return "%.2f 小时" % (value / 3600)


def trend_svg(hourly):
    width, height, left, top, bottom = max(720, len(hourly) * 32 + 90), 260, 42, 22, 210
    plot_width, plot_height = width - left - 48, bottom - top
    maximum = max([h["success"] + h["failed"] for h in hourly] + [1])
    step = plot_width / max(1, len(hourly))
    parts = ['<svg role="img" aria-label="每小时成功与失败完成数及成功率" style="min-width:%dpx" viewBox="0 0 %d %d">'
             % (width, width, height)]
    parts.append('<title>按小时趋势：成功 / 失败 / 成功率</title>')
    for tick in range(5):
        y = bottom - plot_height * tick / 4
        parts.append('<path d="M%d %.1fH%d" stroke="#e2e5e8"/><text x="32" y="%.1f" text-anchor="end">%g</text>'
                     % (left, y, width - 48, y + 4, maximum * tick / 4))
        parts.append('<text x="%d" y="%.1f">%d%%</text>' % (width - 40, y + 4, tick * 25))
    points = []
    for index, hour in enumerate(hourly):
        x = left + step * index + step / 2
        success_height = plot_height * hour["success"] / maximum
        failed_height = plot_height * hour["failed"] / maximum
        label = show_time(hour["hour"])
        parts.append('<g><title>%s 成功 %d / 失败 %d</title>' % (escape(label), hour["success"], hour["failed"]))
        for y, bar_height, color in ((bottom - success_height, success_height, "#16835e"),
                                     (bottom - success_height - failed_height, failed_height, "#cb4854")):
            parts.append('<rect x="%.1f" y="%.1f" width="%.1f" height="%.1f" fill="%s"/>'
                         % (x - step * 0.32, y, step * 0.64, bar_height, color))
        parts.append('</g>')
        rate = hour["success_rate"]
        if rate is not None:
            y = bottom - plot_height * rate
            points.append("%.1f,%.1f" % (x, y))
            parts.append('<circle cx="%.1f" cy="%.1f" r="3" fill="#956417"><title>成功率 %.1f%%</title></circle>' % (x, y, rate * 100))
        if index % max(1, len(hourly) // 8) == 0:
            dt = parse_time(hour["hour"]).astimezone()
            parts.append('<text x="%.1f" y="232" text-anchor="middle">%s</text>' % (x, dt.strftime("%m-%d %Hh")))
    parts.append('<polyline points="%s" fill="none" stroke="#956417" stroke-width="2"/></svg>' % " ".join(points))
    return "".join(parts)


CSS = """
:root{font-family:system-ui,-apple-system,'PingFang SC','Microsoft YaHei',sans-serif;color:#20282e;background:#f7f8fa;font-size:14px;letter-spacing:0}
*{box-sizing:border-box}body{margin:0}main{max-width:1440px;margin:auto;padding:24px 28px 36px}header{border-bottom:2px solid #20282e;padding-bottom:18px}
h1{font-size:24px;margin:0 0 9px;overflow-wrap:anywhere}h2{font-size:18px;margin:0 0 16px}h3{font-size:16px;margin:0 0 12px;overflow-wrap:anywhere}
p{line-height:1.6;margin:8px 0}.muted,small{color:#64717d}.stamp{font-size:12px}.section{padding:24px 0;border-bottom:1px solid #dce1e5;min-width:0}
.metrics{display:grid;grid-template-columns:repeat(4,minmax(0,1fr));gap:18px;margin-bottom:20px}.metric strong{display:block;font-size:25px;margin-top:6px;overflow-wrap:anywhere}.metric .compact{font-size:15px;line-height:1.8}
.progress{height:12px;background:#e2e7e8;border-radius:3px;overflow:hidden}.progress span{display:block;height:100%;background:#16835e}.progress-label{display:flex;justify-content:space-between;gap:12px;margin-bottom:9px}
.machines{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(100%,320px),1fr));gap:16px}.machine{border:1px solid #dce1e5;border-radius:6px;background:#fff;padding:18px}
dl{display:grid;grid-template-columns:repeat(4,minmax(0,1fr));gap:14px 10px;margin:0}dt{font-size:12px;color:#64717d}dd{margin:5px 0 0;overflow-wrap:anywhere;font-variant-numeric:tabular-nums}.good{color:#16835e}.bad{color:#bb3544}
.columns{display:grid;grid-template-columns:minmax(0,1.35fr) minmax(0,1fr);gap:28px}.chart{overflow-x:auto}svg{min-width:720px;width:100%;display:block}svg text{font:11px system-ui;fill:#64717d}
.legend{display:flex;gap:20px;flex-wrap:wrap;margin-bottom:12px;font-size:12px}.legend i{display:inline-block;width:9px;height:9px;margin-right:6px}
table{border-collapse:collapse;width:100%;font-size:13px}th,td{padding:10px 8px;text-align:left;border-bottom:1px solid #e2e5e8;vertical-align:top;overflow-wrap:anywhere}th{font-weight:500;color:#64717d}table small{display:block;margin-top:5px}td:first-child{max-width:140px}
.stages{display:grid;grid-template-columns:repeat(5,minmax(0,1fr));gap:16px}.stage{border-left:3px solid #d6ab55;padding-left:12px;min-width:0}.stage code{font-size:12px;overflow-wrap:anywhere}.stage strong{display:block;font-size:18px;margin-top:8px}
.scene-meta{display:flex;flex-wrap:wrap;gap:8px 24px;margin-bottom:14px;font-size:13px}.scene-meta span{overflow-wrap:anywhere}.latest-image{display:block;background:#eef0f2;width:100%;height:auto;max-height:720px;object-fit:contain}
.gallery{display:flex;overflow-x:auto;gap:12px;margin-top:18px;padding-bottom:10px}.gallery-item{flex:0 0 170px;color:inherit;text-decoration:none;min-width:0}.gallery-item img{width:170px;height:112px;object-fit:contain;background:#eef0f2;display:block}.gallery-item small{display:block;margin-top:6px;overflow-wrap:anywhere}
a{color:#166449}a:focus-visible{outline:3px solid #d6ab55;outline-offset:3px}.empty{padding:24px 0;color:#64717d}.failed-image{display:none}footer{padding-top:20px;font-size:12px;color:#64717d}
@media(max-width:900px){.columns{grid-template-columns:1fr;gap:0}.stages{grid-template-columns:repeat(3,minmax(0,1fr))}}
@media(max-width:560px){main{padding:18px 16px}h1{font-size:21px}.metrics{grid-template-columns:repeat(2,minmax(0,1fr))}.metric strong{font-size:23px}.stages{grid-template-columns:repeat(2,minmax(0,1fr))}dl{grid-template-columns:repeat(2,minmax(0,1fr))}.scene-meta{gap:8px 16px}}
"""


def render_html(status):
    totals = status["totals"]
    metrics = [("成功 / 目标", "%d / %d" % (totals["success"], totals["target"]), "good"),
               ("总失败数", totals["failed"], "bad"), ("运行中", totals["running"], ""),
               ("成功率", "%.1f%%" % (totals["success_rate"] * 100), ""),
               ("最近 1 小时吞吐", "%d 套/小时" % totals["throughput_per_hour"], ""),
               ("预计完成", show_time(totals["eta"]) if totals["eta"] else "等待有效吞吐", "compact"),
               ("最近 1 小时完成", "%d 套" % totals["completed_last_hour"], ""),
               ("孤儿", totals["orphaned"], "")]
    parts = ['<!doctype html><html lang="zh-CN"><head><meta charset="utf-8">',
             '<meta name="viewport" content="width=device-width, initial-scale=1">',
             '<meta http-equiv="refresh" content="%s">' % escape(status["refresh_interval_seconds"]),
             '<title>%s</title><style>%s</style></head><body><main>' % (escape(status["title"]), CSS),
             '<header><h1>%s</h1><div class="muted stamp">页面生成时间：%s</div></header>' %
             (escape(status["title"]), escape(show_time(status["generated_at"]))),
             '<section class="section"><h2>总进度</h2><div class="metrics">']
    parts.extend('<div class="metric"><span class="muted">%s</span><strong class="%s">%s</strong></div>' %
                 (label, style, escape(value)) for label, value, style in metrics)
    parts.append('</div><div class="progress-label"><span>成功场景</span><strong>%.1f%%</strong></div>'
                 '<div class="progress" role="progressbar" aria-label="总进度" aria-valuenow="%.1f" aria-valuemin="0" aria-valuemax="100"><span style="width:%.3f%%"></span></div></section>' %
                 (totals["progress_percent"], totals["progress_percent"], totals["progress_percent"]))
    parts.append('<section class="section"><h2>机器状态</h2><div class="machines">')
    for machine in status["machines"]:
        fields = [("成功", machine["success"]), ("失败", machine["failed"]), ("运行中", machine["running"]),
                  ("孤儿", machine["orphaned"]), ("成功率", "%.1f%%" % (machine["success_rate"] * 100)),
                  ("用时中位数", show_duration(machine["duration_median_seconds"])),
                  ("用时 P90", show_duration(machine["duration_p90_seconds"])),
                  ("最近 1 小时完成", machine["completed_last_hour"]), ("忙碌槽位", machine["busy_slots"])]
        parts.append('<article class="machine"><h3>%s</h3><dl>' % escape(machine["name"]))
        parts.extend('<div><dt>%s</dt><dd>%s</dd></div>' % (label, escape(value)) for label, value in fields)
        parts.append('</dl></article>')
    parts.append('</div></section><div class="columns"><section class="section"><h2>按小时趋势</h2>'
                 '<div class="legend"><span><i style="background:#16835e"></i>成功</span>'
                 '<span><i style="background:#cb4854"></i>失败</span><span><i style="background:#956417"></i>成功率</span></div>'
                 '<div class="chart">%s</div></section>' % trend_svg(status["hourly"]))
    parts.append('<section class="section"><h2>失败原因</h2>')
    if not status["failure_reasons"]:
        parts.append('<p class="empty">暂无失败记录</p>')
    else:
        parts.append('<table><thead><tr><th>原因 / 次数</th><th>常见错误摘要 / 示例 case</th></tr></thead><tbody>')
        for failure in status["failure_reasons"]:
            errors = ''.join('<p>%s <b>×%d</b><small>%s / %s</small></p>' %
                             (escape(error["summary"]), error["count"], escape(error["example"]["machine"]),
                              escape(error["example"]["case_id"])) for error in failure["errors"])
            parts.append('<tr><td>%s<br><b>%d</b></td><td>%s</td></tr>' % (escape(failure["reason"]), failure["count"], errors))
        parts.append('</tbody></table>')
    parts.append('</section></div><section class="section"><h2>阶段耗时 <small>成功场景中位数</small></h2><div class="stages">')
    parts.extend('<div class="stage"><code>%s</code><strong>%s</strong></div>' % (stage, show_duration(seconds))
                 for stage, seconds in status["stage_duration_medians_seconds"].items())
    parts.append('</div></section><section class="section"><h2>最近成功场景</h2>')
    gallery = status["recent_successes"]
    if gallery:
        latest = gallery[0]
        fields = [("plan_id", latest["plan_id"]), ("面积", str(latest["area_m2"]) + " m²" if latest["area_m2"] is not None else "--"),
                  ("用时", show_duration(latest["duration_seconds"])), ("机器", latest["machine"]),
                  ("完成时间", show_time(latest["completed_at"])), ("case", latest["case_id"])]
        parts.append('<div class="scene-meta">' + ''.join('<span><span class="muted">%s</span> %s</span>' %
                                                        (label, escape(value)) for label, value in fields) + '</div>')
        if latest["image"]:
            parts.append('<a href="%s" target="_blank" rel="noopener"><img class="latest-image" src="%s" alt="%s 发布级渲染图"></a>' %
                         (escape(latest["image"]), escape(latest["image"]), escape(latest["plan_id"])))
        else:
            parts.append('<p class="empty">渲染图尚未同步</p>')
        parts.append('<div class="gallery">')
        for item in gallery[:12]:
            label = '%s / %s' % (item["machine"], item["case_id"])
            if item["image"]:
                parts.append('<a class="gallery-item" href="%s" target="_blank" rel="noopener" title="%s">'
                             '<img loading="lazy" src="%s" alt="%s"><small>%s<br>%s</small></a>' %
                             (escape(item["image"]), escape(label), escape(item["thumbnail"]), escape(item["plan_id"]),
                              escape(item["plan_id"]), escape(label)))
        parts.append('</div>')
    else:
        parts.append('<p class="empty">暂无成功场景</p>')
    parts.append('</section><footer>成功率 = 成功 /（成功 + 失败）；吞吐按最近 1 小时成功数计算；孤儿单列。'
                 '用时：build_shell.started → render.finished。<a href="status.json">status.json</a></footer></main>'
                 '<script>document.querySelectorAll("img").forEach(function(img){img.addEventListener("error",function(){img.classList.add("failed-image");});});</script></body></html>')
    return "\n".join(parts) + "\n"


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--log-root", action="append", required=True, metavar="NAME=PATH")
    parser.add_argument("--dataset", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--target", type=int, default=1000)
    parser.add_argument("--interval", type=float, default=60, help="refresh seconds; 0 writes once")
    parser.add_argument("--title", default="住宅场景批量采集实时看板")
    parser.add_argument("--thumb-width", type=int, default=480)
    args = parser.parse_args(argv)
    if args.target <= 0 or args.thumb_width <= 0:
        parser.error("--target and --thumb-width must be positive")
    if not math.isfinite(args.interval) or args.interval < 0:
        parser.error("--interval must be finite and >= 0")
    roots = {}
    for value in args.log_root:
        name, separator, path = value.partition("=")
        if not separator or not name.strip() or not path.strip():
            parser.error("--log-root must use NAME=PATH")
        if name in roots:
            parser.error("--log-root names must be unique: " + name)
        roots[name] = Path(path).expanduser().resolve()
    out, dataset = args.out.expanduser().resolve(), args.dataset.expanduser().resolve()
    for source in [dataset, *roots.values()]:
        if out == source or source in out.parents:
            parser.error("--out must be outside the read-only dataset and log roots")
    interval = max(1, math.ceil(args.interval)) if args.interval else 60
    dashboard = Dashboard(roots, dataset, out, args.target, args.title, args.thumb_width, interval)
    try:
        while True:
            started = time.monotonic()
            try:
                dashboard.refresh()
            except OSError as exc:
                print("dashboard refresh failed: " + str(exc), file=sys.stderr)
                if args.interval == 0:
                    return 1
            if args.interval == 0:
                return 0
            time.sleep(max(0, args.interval - (time.monotonic() - started)))
    except KeyboardInterrupt:
        return 0


if __name__ == "__main__":
    raise SystemExit(main())
