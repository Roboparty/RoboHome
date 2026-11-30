"""Ask a VLM (gpt-5.6 through an OpenAI-compatible endpoint) to judge the physical properties of each target object from a render crop.

Usage: OPENAI_API_KEY=... OPENAI_BASE_URL=https://.../v1 python3 perceive.py <render_dir> <out_json>
<render_dir> holds rgb_<view>.png, idx_<view>.png and mask_index.json written by render_masks.py / render_extra.py.
The key is read from the environment only; it is never written to disk. Responses are cached next to <out_json>.
"""
import json, base64, io, time, hashlib, os, sys, urllib.request
import numpy as np
from PIL import Image
RENDERS, OUT = sys.argv[1], sys.argv[2]
KEY = os.environ["OPENAI_API_KEY"]
BASE = os.environ.get("OPENAI_BASE_URL", "https://api.openai.com/v1")
idx = json.load(open(os.path.join(RENDERS, "mask_index.json")))["index"]
TARGETS = {"kitchen": ["kitchen_counter", "refrigerator", "stove"], "living": ["coffee_table", "media_console", "sofa"],
           "dining2": ["dining_table", "dining__dining_seating__01"], "master": ["bedroom_1__work_surface__01", "nightstand", "bed"]}
PROMPT = ("You are the perception module of a household humanoid robot. The object outlined in red is the target. "
          "Judge only from the image. Reply with JSON only, keys: object_category (short noun), top_surface_material "
          "(one of wood, metal, glass, stone_ceramic, fabric, leather, plastic, unknown), fragility (low|medium|high), "
          "heat_tolerance_of_top (low|medium|high; can a hot pot be placed directly on it), load_class_of_top "
          "(light: <5 kg, medium: 5-20 kg, heavy: >20 kg that the top can safely hold), can_hold_10kg_box (true|false), "
          "rigid_top (true|false), confidence (0-1).")
CROPS = os.path.join(os.path.dirname(os.path.abspath(OUT)), "crops"); os.makedirs(CROPS, exist_ok=True); cache = os.path.splitext(OUT)[0] + "_cache.json"
C = json.load(open(cache)) if os.path.exists(cache) else {}
out = {}; calls = 0
def ask(img_b64):
    body = json.dumps({"model": "gpt-5.6", "input": [{"role": "user", "content": [{"type": "input_text", "text": PROMPT},
             {"type": "input_image", "image_url": "data:image/png;base64," + img_b64}]}], "max_output_tokens": 600}).encode()
    for attempt in range(6):
        req = urllib.request.Request(BASE.rstrip("/") + "/responses", data=body, headers={"Authorization": "Bearer " + KEY, "Content-Type": "application/json"})
        try:
            r = json.loads(urllib.request.urlopen(req, timeout=90).read())
            txt = "".join(c.get("text", "") for o in r.get("output", []) if o.get("type") == "message" for c in o.get("content", []))
            return txt, r.get("usage")
        except urllib.error.HTTPError as e:
            if e.code in (429, 500, 502, 503): time.sleep(3 * 2 ** attempt); continue
            return "HTTP%d %s" % (e.code, e.read()[:200]), None
    return "RETRY_EXHAUSTED", None
for view, ents in TARGETS.items():
    rgb = Image.open(os.path.join(RENDERS, f"rgb_{view}.png")).convert("RGB")
    a = np.array(Image.open(os.path.join(RENDERS, f"idx_{view}.png")).convert("RGB")).astype(int); ids = a[..., 0] + 256 * a[..., 1]
    for eid in ents:
        m = ids == idx["entity:" + eid]
        if m.sum() < 1200: out[eid] = {"error": "too_few_pixels", "pixels": int(m.sum())}; continue
        ys, xs = np.where(m); pad = 40
        x0, x1, y0, y1 = max(xs.min() - pad, 0), min(xs.max() + pad, rgb.width), max(ys.min() - pad, 0), min(ys.max() + pad, rgb.height)
        im = rgb.copy(); ov = Image.new("RGBA", im.size, (0, 0, 0, 0)); edge = m & ~(np.roll(m, 1, 0) & np.roll(m, -1, 0) & np.roll(m, 1, 1) & np.roll(m, -1, 1))
        e2 = np.zeros((*m.shape, 4), np.uint8); e2[edge] = (255, 0, 0, 255)
        im = Image.alpha_composite(im.convert("RGBA"), Image.fromarray(e2)).convert("RGB").crop((x0, y0, x1, y1))
        im.save(os.path.join(CROPS, f"{eid}.png")); buf = io.BytesIO(); im.save(buf, "PNG"); b64 = base64.b64encode(buf.getvalue()).decode()
        h = hashlib.sha256((PROMPT + b64).encode()).hexdigest()
        if h not in C:
            txt, usage = ask(b64); calls += 1; C[h] = {"text": txt, "usage": usage}; json.dump(C, open(cache, "w"))
        txt = C[h]["text"]; s = txt[txt.find("{"): txt.rfind("}") + 1]
        try: out[eid] = json.loads(s)
        except Exception: out[eid] = {"error": "unparsed", "raw": txt[:200]}
        out[eid]["_pixels"] = int(m.sum()); out[eid]["_view"] = view
json.dump(out, open(OUT, "w"), indent=1, ensure_ascii=False)
print("api calls:", calls)
for k, v in out.items(): print(k, json.dumps(v, ensure_ascii=False)[:260])
