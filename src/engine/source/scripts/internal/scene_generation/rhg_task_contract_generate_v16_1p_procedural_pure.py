from __future__ import annotations

import copy
import glob
import hashlib
import importlib.util
import json
import math
import os
import random
import re
import sqlite3
import time
import urllib.error
import urllib.request
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any

from rhg_asset_library_v1 import asset_library_environment, asset_library_root
from real_assets.runtime_configuration import production_door_width
from rhg_room_conditioned_slot_adapter_v16_21 import (
    build_slot_override_index,
    inject_retrieval_assets,
    is_basisu_stripped_rescue_asset_v16_30c,
    load_retrieval_trace,
    selected_asset_for_generator_slot,
    selected_asset_for_replaced_kind,
)
from rhg_functional_slot_proposal_v16_56 import (
    annotate_functional_slot_proposal,
    build_functional_slot_proposal_report as build_functional_slot_proposal_report_v16_56,
)
from rhg_asset_material_precheck_v17 import (
    PRECHECK_STATUS as MATERIAL_PRECHECK_STATUS,
    PRECHECK_STATUS_ZH as MATERIAL_PRECHECK_STATUS_ZH,
    load_material_precheck_index,
    material_precheck_decision_for_asset,
)
from rhg_asset_index_schema_adapter_v17 import (
    open_asset_index_readonly_v17,
    select_asset_index_adapter_v17,
)
from real_assets.procedural_placeholder_contract import PROCEDURAL_FALLBACK_ASSET_DIMS

SCENE_GENERATION_DIR = Path(__file__).resolve().parent
PROJECT_CACHE = Path(os.environ.get("XDG_CACHE_HOME", str(Path.home() / ".cache"))) / "robohomegen"
LOCAL_BASE_SCRIPT = SCENE_GENERATION_DIR / "base/rhg_fullhome_test_generate_v2.py"


_BASE_SCRIPT_RAW = os.environ.get("RHG_BASE_SCRIPT", "").strip()
if _BASE_SCRIPT_RAW:
    BASE_SCRIPT = Path(_BASE_SCRIPT_RAW)
else:
    BASE_SCRIPT = LOCAL_BASE_SCRIPT
spec = importlib.util.spec_from_file_location("rhg_v2", BASE_SCRIPT)
base = importlib.util.module_from_spec(spec)
assert spec and spec.loader
spec.loader.exec_module(base)
base.mod.INDEX = Path(asset_library_environment(os.environ)["RHG_ASSET_INDEX"])

DEFAULT_OUT_ROOT = PROJECT_CACHE / "scenes"
DEFAULT_RUNTIME_ROOT = PROJECT_CACHE / "runtime"
OUT_ROOT = Path(os.environ.get("RHG_OUT_ROOT", str(DEFAULT_OUT_ROOT)))
SEED = int(os.environ.get("RHG_TEST_SEED", "20260921"))
SCENE_COUNT = int(os.environ.get("RHG_TEST_SCENE_COUNT", "1"))
CHAIN_VERSION = "v16_21p_procedural_pure"
ASSET_SELECTION_ROUTER_VERSION_V16_101 = "v16_101_seeded_weighted_candidates"
ASSET_REUSE_PENALTY_V16_101 = max(0.0, float(os.environ.get("RHG_ASSET_REUSE_PENALTY", "0.75")))
BATCH_ASSET_USE_COUNTS_V16_101: defaultdict[tuple[str, str], int] = defaultdict(int)
BATCH_ASSET_SELECTION_SCENES_V16_101: dict[int, dict[str, Any]] = {}
RPLAN_TOPOLOGY_FILTER_ENABLED = os.environ.get("RHG_RPLAN_TOPOLOGY_FILTER", "1") == "1"
RPLAN_TOPOLOGY_FILTER_CANDIDATES = max(1, int(os.environ.get("RHG_RPLAN_FILTER_CANDIDATES", "8")))
RPLAN_TOPOLOGY_FILTER_REPORT: dict[str, Any] = {
    "schema": "robohousegen.rplan_topology_filter.v16_12",
    "enabled": RPLAN_TOPOLOGY_FILTER_ENABLED,
    "candidate_count": RPLAN_TOPOLOGY_FILTER_CANDIDATES,
    "scenes": [],
}
PROCEDURAL_ALGORITHM_ONLY = os.environ.get("RHG_PROCEDURAL_ALGORITHM_ONLY", "0") == "1"
USE_CONSTRAINT_FIRST_LAYOUT = os.environ.get("RHG_USE_CONSTRAINT_FIRST_LAYOUT", "1") == "1"
USE_ROOMWISE_STRONG_OPT = os.environ.get("RHG_USE_ROOMWISE_STRONG_OPT", "1") == "1"
HOUSE_LEVEL_CHECKER_ENABLED = os.environ.get("RHG_HOUSE_LEVEL_CHECKER", "1") == "1"
USE_GARDEN_CONSTRAINT_OPT = os.environ.get("RHG_USE_GARDEN_CONSTRAINT_OPT", "0") == "1"
GARDEN_OPT_CANDIDATES = max(1, int(os.environ.get("RHG_GARDEN_OPT_CANDIDATES", "3" if USE_GARDEN_CONSTRAINT_OPT else "1")))
USE_SINGLE_LAYOUT_GLOBAL_OPT = os.environ.get("RHG_USE_SINGLE_LAYOUT_GLOBAL_OPT", "0") == "1"
SINGLE_LAYOUT_OPT_MAX_PASSES = max(1, int(os.environ.get("RHG_SINGLE_LAYOUT_OPT_MAX_PASSES", "2")))
SINGLE_LAYOUT_OPT_STEP_M = float(os.environ.get("RHG_SINGLE_LAYOUT_OPT_STEP_M", "0.25"))
PUBLIC_GROUP_OPT_ENABLED = os.environ.get("RHG_PUBLIC_GROUP_OPT", "1") == "1"
PUBLIC_GROUP_OPT_MAX_PASSES = max(1, int(os.environ.get("RHG_PUBLIC_GROUP_OPT_MAX_PASSES", "3")))
PUBLIC_GROUP_OPT_STEP_M = max(0.10, float(os.environ.get("RHG_PUBLIC_GROUP_OPT_STEP_M", "0.25")))
NATURAL_LANGUAGE_TASK = os.environ.get("RHG_NATURAL_LANGUAGE_TASK", "生成一套常规住宅全屋机器人仿真场景：机器人从客厅出发，到厨房台面取一个杯子，移动到餐桌旁并把杯子放到餐桌上；场景需要卧室、客厅、厨房、餐厅、卫生间可达，家具朝向合理，关键物体有交互锚点。")
DEFAULT_RPLAN_SEEDS = Path(__file__).resolve().parents[3] / "configs/floorplans/demo_floorplans.json"
RPLAN_SEEDS = Path(os.environ.get("RHG_RPLAN_SEEDS", str(DEFAULT_RPLAN_SEEDS)))
SHARED_RUNTIME_ROOT = Path(os.environ.get("RHG_RUNTIME_ROOT", str(DEFAULT_RUNTIME_ROOT)))
ASTRA_CACHE_DIR = Path(os.environ.get("RHG_ASTRA_CACHE_DIR", str(SHARED_RUNTIME_ROOT / "astra_cache_v16_1d")))
ASSET_ORIENTATION_OVERLAY_PATH_RAW = os.environ.get("RHG_ASSET_ORIENTATION_OVERLAY_PATH", "").strip()
ASSET_ORIENTATION_OVERLAY_PATH = Path(ASSET_ORIENTATION_OVERLAY_PATH_RAW) if ASSET_ORIENTATION_OVERLAY_PATH_RAW else None
ASSET_ORIENTATION_MIN_CONFIDENCE = float(os.environ.get("RHG_ASSET_ORIENTATION_MIN_CONFIDENCE", "0.75"))
SLOT_DRIVEN_ASSET_CONTRACT_ENABLED = os.environ.get("RHG_SLOT_DRIVEN_ASSET_CONTRACT", "1") == "1"
ASSET_SEMANTIC_CONTRACT_PATH_RAW = os.environ.get("RHG_ASSET_SEMANTIC_CONTRACT_PATH", "").strip()
ASSET_SEMANTIC_CONTRACT_PATH = Path(ASSET_SEMANTIC_CONTRACT_PATH_RAW) if ASSET_SEMANTIC_CONTRACT_PATH_RAW else None
ALLOW_PROCEDURAL_ASSET_FALLBACK = os.environ.get("RHG_ALLOW_PROCEDURAL_ASSET_FALLBACK", "0") == "1"
STRICT_REAL_ASSET_COVERAGE_ENABLED = os.environ.get("RHG_STRICT_REAL_ASSET_COVERAGE", "1") == "1"
ALLOW_VISIBLE_PROCEDURAL_FINAL_PREVIEW = os.environ.get("RHG_ALLOW_VISIBLE_PROCEDURAL_FINAL_PREVIEW", "0") == "1"
BLENDER_SAFE_ASSET_FILTER_ENABLED = os.environ.get("RHG_DISABLE_HSSD_GLB_ASSETS", "1") == "1"
ALLOW_HSSD_GLB_SOURCE_PROBE_V16_95 = os.environ.get("RHG_ALLOW_HSSD_GLB_SOURCE_PROBE", "0") == "1"
ASSET_MATERIAL_PRECHECK_PATH_RAW = os.environ.get("RHG_ASSET_MATERIAL_PRECHECK_PATH", os.environ.get("RHG_ASSET_MATERIAL_PRECHECK", "")).strip()
ASSET_MATERIAL_PRECHECK_PATH = Path(ASSET_MATERIAL_PRECHECK_PATH_RAW) if ASSET_MATERIAL_PRECHECK_PATH_RAW else None
ASSET_MATERIAL_PRECHECK_REQUIRE_KNOWN = os.environ.get("RHG_ASSET_MATERIAL_PRECHECK_REQUIRE_KNOWN", "1") == "1"
ASSET_MATERIAL_PRECHECK_ENABLED = bool(ASSET_MATERIAL_PRECHECK_PATH)
ASSET_MATERIAL_PRECHECK_INDEX: dict[str, Any] | None = None
ROOM_CONDITIONED_ASSET_RETRIEVAL_ENABLED = os.environ.get("RHG_ROOM_CONDITIONED_ASSET_RETRIEVAL", "0") == "1"
ROOM_CONDITIONED_TRACE_PATH_RAW = os.environ.get("RHG_ROOM_CONDITIONED_RETRIEVAL_TRACE", "").strip()
ROOM_CONDITIONED_TRACE_PATH = Path(ROOM_CONDITIONED_TRACE_PATH_RAW) if ROOM_CONDITIONED_TRACE_PATH_RAW else None
SOFT_FURNISHING_OVERLAY_PATH_RAW = (
    os.environ.get("RHG_SOFT_FURNISHING_OVERLAY", "").strip()
    or os.environ.get("RHG_SOFT_FURNISHING_OVERLAY_PATH", "").strip()
)
SOFT_FURNISHING_OVERLAY_PATH = Path(SOFT_FURNISHING_OVERLAY_PATH_RAW) if SOFT_FURNISHING_OVERLAY_PATH_RAW else None
ROOM_CONDITIONED_TRACE = load_retrieval_trace(ROOM_CONDITIONED_TRACE_PATH)
ROOM_CONDITIONED_SLOT_INDEX = build_slot_override_index(ROOM_CONDITIONED_TRACE)
ROOM_CONDITIONED_POOL_REPORT: dict[str, Any] = {
    "schema": "robohousegen.room_conditioned_slot_adapter.v16_21",
    "enabled": ROOM_CONDITIONED_ASSET_RETRIEVAL_ENABLED,
    "trace_path": str(ROOM_CONDITIONED_TRACE_PATH) if ROOM_CONDITIONED_TRACE_PATH else None,
    "selected_count": int(ROOM_CONDITIONED_SLOT_INDEX.get("selected_count", 0) or 0),
    "mapped_count": int(ROOM_CONDITIONED_SLOT_INDEX.get("mapped_count", 0) or 0),
    "injected_count": 0,
    "injected_asset_ids": [],
    "injected_by_role": {},
    "unmapped_source_slots": list(ROOM_CONDITIONED_SLOT_INDEX.get("unmapped_source_slots") or []),
    "invalid_source_slots": list(ROOM_CONDITIONED_SLOT_INDEX.get("invalid_source_slots") or []),
}
SOFT_FURNISHING_POOL_REPORT: dict[str, Any] = {
    "schema": "robohousegen.soft_furnishing_pool_overlay.v16_78",
    "enabled": False,
    "overlay_path": str(SOFT_FURNISHING_OVERLAY_PATH) if SOFT_FURNISHING_OVERLAY_PATH else None,
    "candidate_mode": None,
    "inserted_count": 0,
    "deduplicated_count": 0,
    "skipped_count": 0,
    "inserted_by_pool_key": {},
    "skipped_by_reason": {},
}
ASSET_POOL_SOURCE = "asset_index"
ASSET_POOL_LOAD_ERROR = ""
ASSETS_TABLE_POOL_DIAGNOSTICS: dict[str, Any] = {
    "schema": "robohousegen.assets_table_pool_diagnostics.v17",
    "enabled": False,
    "roles": {},
}
ASSET_POOL_FILTER_REPORT: dict[str, Any] = {
    "schema": "robohousegen.asset_pool_filter.v16_13b",
    "enabled": BLENDER_SAFE_ASSET_FILTER_ENABLED,
    "removed_count": 0,
    "removed_by_pool_key": {},
    "backfilled_pool_keys": [],
    "empty_pool_keys": [],
    "policy": "remove_hssd_glb_assets_that_blender_4_3_rejects_for_KHR_texture_basisu",
}

KNOWN_BLENDER_CRASH_ASSET_TOKENS_V16_21P = (
    "interioragent:kujiale_0030/meshes/bed_",
    "interioragent/kujiale_0030/meshes/bed_",
    "interioragent:kujiale_0032/meshes/bed_0001",
    "interioragent/kujiale_0032/meshes/bed_0001.usd",
    "interioragent:kujiale_0040/meshes/bed_0001",
    "interioragent/kujiale_0040/meshes/bed_0001.usd",
    "interioragent:kujiale_0009/meshes/bed_0000",
    "interioragent/kujiale_0009/meshes/bed_0000.usd",
)

KNOWN_SOURCE_PROBED_SAFE_HSSD_GLB_ASSET_TOKENS_V16_85 = {
    "112dc87e26450400941c6eaff60866bc19badc64": "source_probe_pass_constant_material",
    "0392aac9912e9cc1420355e1c03c89df342c2e39": "source_probe_pass_constant_material_mirror",
}

KNOWN_OVERSIZED_KITCHEN_COUNTER_ASSET_TOKENS_V16_58 = (
    "manual_v16_21p:kitchen_counter:model_cupboard",
    "artvip/articulated_objects/large_furniture/counter/counter/model_cupboard.usd",
)

KNOWN_MATERIAL_IMPORT_LOSS_ASSET_TOKENS_V16_58 = (
    "interioragent:kujiale_0003/meshes/cabinet_0011",
    "interioragent/kujiale_0003/meshes/cabinet_0011.usd",
    "interioragent:kujiale_0043/meshes/television_0000",
    "interioragent/kujiale_0043/meshes/television_0000.usd",
)

KNOWN_DARK_PREVIEW_ASSET_TOKENS_V16_58 = (
    "artvip:tea_table007",
    "tea table007/model_tea_table_001.usd",
    "tea_table/tea table007/model_tea_table_001.usd",
)

CRITICAL_REAL_ASSET_ROLES_V16_15 = {
    "bed",
    "wardrobe",
    "refrigerator",
    "sink",
    "oven",
    "range_hood",
    "toilet",
    "shower",
    "bathtub",
    "sofa",
    "cabinet",
    "dining_table",
    "dining_chair",
    "coffee_table",
    "television",
    "mirror",
}
OPTIONAL_REAL_ASSET_ROLES_V16_82 = {
    role.strip()
    for role in os.environ.get("RHG_OPTIONAL_REAL_ASSET_ROLES", "bathtub").split(",")
    if role.strip()
}
ASSET_INDEX_COLD_SUPPLEMENT_ROLES_V16_90 = {
    role.strip()
    for role in os.environ.get("RHG_ASSET_INDEX_COLD_SUPPLEMENT_ROLES", "mirror,cup,sofa,bathtub").split(",")
    if role.strip()
}
ASSET_INDEX_ROLE_SUPPLEMENT_LIMIT_V16_90 = max(
    1,
    int(os.environ.get("RHG_ASSET_INDEX_ROLE_SUPPLEMENT_LIMIT", "80")),
)

SLOT_CONTRACT_CRITICAL_ROLES_V16_17 = {
    "bed",
    "sofa",
    "television",
    "dining_table",
    "dining_chair",
    "armchair",
    "desk_chair",
    "wardrobe",
    "refrigerator",
    "sink",
    "oven",
    "toilet",
    "shower",
}

DINING_CHAIR_FORBIDDEN_TEXT_V16_17 = (
    "armchair",
    "arm chair",
    "lounge",
    "sofa",
    "stool",
    "bar stool",
    "table",
    "side table",
    "desk",
    "office",
    "gaming",
    "wheelchair",
    "swing",
)

DINING_CHAIR_ALLOWED_PROCEDURAL_KINDS_V16_17 = {
    "dining_chair",
    "fallback_asset_pool_dining_chair",
}

ASSET_SEMANTIC_CONTRACTS_V16_17: dict[str, dict[str, Any]] = {}

STRICT_EMPTY_CANDIDATE_BLOCK_ROLES_V16_15 = CRITICAL_REAL_ASSET_ROLES_V16_15 | {
    "side_table",
    "cup",
    "vase",
    "book",
    "lamp",
    "plant",
}

ROLE_QUERY_ALIASES_V16_15 = {
    "bed": ["bed frame", "mattress", "double bed", "single bed", "queen bed"],
    "wardrobe": ["wardrobe", "closet", "armoire", "bedroom storage"],
    "refrigerator": ["refrigerator", "fridge", "freezer"],
    "sink": ["sink", "basin", "wash basin", "washbasin", "vanity"],
    "oven": ["oven", "stove", "cooktop", "hob", "range cooker", "kitchen appliance"],
    "range_hood": ["range hood", "hood", "extractor hood", "kitchen hood"],
    "toilet": ["toilet", "closestool", "water closet", "wc"],
    "shower": ["shower", "shower stall", "shower cabin", "wet room", "showerhead"],
    "bathtub": ["bathtub", "bath tub", "tub"],
    "sofa": ["sofa", "couch", "loveseat", "settee"],
    "cabinet": ["cabinet", "console", "media console", "tv stand", "tv cabinet", "cupboard", "chest"],
    "dining_table": ["dining table", "dinner table", "kitchen table"],
    "dining_chair": ["dining chair", "side chair", "chair"],
    "coffee_table": ["coffee table", "cocktail table", "tea table", "teatable", "center table", "low table", "smalltable", "bigtable"],
    "television": ["television", "tv panel", "flat screen", "model_tv"],
    "desk": ["desk", "writing table", "work table"],
    "side_table": ["side table", "end table", "nightstand", "bedside table"],
    "lamp": ["lamp", "light", "table lamp", "floor lamp"],
    "rug": ["rug", "carpet", "area rug"],
    "plant": ["plant", "potted plant", "flowerpot"],
    "cup": ["cup", "mug", "bowl", "plate", "tray"],
    "book": ["book", "notebook", "magazine"],
    "vase": ["vase", "decoration", "flowerpot"],
}

base.OUT_ROOT = OUT_ROOT
base.mod.OUT_ROOT = OUT_ROOT
base.mod.RUNTIME_ROOT = SHARED_RUNTIME_ROOT
base.mod.RUNTIME_ROOT.mkdir(parents=True, exist_ok=True)


def astra_cache_enabled() -> bool:
    return os.environ.get("RHG_ASTRA_CACHE", "1") == "1"


def astra_cache_path(kind: str, body: bytes) -> Path:
    digest = hashlib.sha256(body).hexdigest()[:24]
    return ASTRA_CACHE_DIR / f"{kind}_{digest}.json"


def read_astra_cache(kind: str, body: bytes) -> dict[str, Any] | None:
    if not astra_cache_enabled():
        return None
    path = astra_cache_path(kind, body)
    if not path.exists():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(data, dict):
            data["cache_hit"] = True
            data["cache_path"] = str(path)
            return data
    except Exception:
        return None
    return None


def write_astra_cache(kind: str, body: bytes, data: dict[str, Any]) -> None:
    if not astra_cache_enabled():
        return
    try:
        ASTRA_CACHE_DIR.mkdir(parents=True, exist_ok=True)
        path = astra_cache_path(kind, body)
        cached = dict(data)
        cached["cache_hit"] = False
        cached["cache_path"] = str(path)
        path.write_text(json.dumps(cached, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    except Exception:
        pass

base.mod.ROLE_CFG.update({
    "television": dict(cats=["television"], min_area=0.03, max_area=2.5, min_h=0.05, max_h=1.8, limit=80, neg=["remote"]),
    "rug": dict(cats=["carpet", "rug"], min_area=0.30, max_area=8.5, min_h=0.001, max_h=0.35, limit=100, neg=["wall"]),
    "book": dict(cats=["book"], min_area=0.003, max_area=0.35, min_h=0.01, max_h=0.35, limit=100, neg=[]),
    "vase": dict(cats=["vase", "decoration"], min_area=0.003, max_area=0.55, min_h=0.05, max_h=1.3, limit=100, neg=["wall"]),
    "cup": dict(cats=["cup", "bowl", "plate", "tray"], min_area=0.002, max_area=0.45, min_h=0.01, max_h=0.45, limit=100, neg=[]),
    "bathtub": dict(cats=["bathtub"], min_area=0.35, max_area=4.0, min_h=0.25, max_h=1.4, limit=50, neg=["shower"]),
    "mirror": dict(cats=["mirror"], min_area=0.02, max_area=2.5, min_h=0.02, max_h=2.5, limit=60, neg=[]),
    "shower": dict(cats=["shower"], min_area=0.18, max_area=2.2, min_h=0.35, max_h=2.5, limit=60, neg=["bathtub"]),
    "range_hood": dict(cats=["range hood", "hood"], min_area=0.02, max_area=1.5, min_h=0.03, max_h=1.2, limit=60, neg=["lamp", "chair", "table"]),
})

FLOOR_DECOR_ROLES = {"rug", "mirror"}
DIVERSITY_BUCKET_ROLES = {"cabinet", "wardrobe", "desk", "dining_chair", "plant"}
SMALL_DECOR_ROLES = {"book", "cup", "vase", "mirror", "lamp"}
VISIBLE_FINAL_PREVIEW_REAL_ASSET_ROLES_V16_60 = (
    FLOOR_DECOR_ROLES
    | SMALL_DECOR_ROLES
    | {"desk", "plant", "side_table"}
)
FUNCTIONAL_OVERLAP_ROLES = {("dining_chair", "desk"), ("desk", "dining_chair"), ("dining_chair", "dining_table"), ("dining_table", "dining_chair")}
CHAIR_SIDE_YAW = {"S": 0.0, "N": 180.0, "W": -90.0, "E": 90.0}
OPPOSITE_SIDE = {"N": "S", "S": "N", "E": "W", "W": "E"}

SIDE_YAW = {"S": 0.0, "N": 180.0, "W": -90.0, "E": 90.0}
WALL_ANCHOR_FRONT_VECTOR_V16_25 = {"N": (0.0, -1.0), "S": (0.0, 1.0), "E": (-1.0, 0.0), "W": (1.0, 0.0)}
BED_HEADBOARD_FRONT_VECTOR_V16_25 = {"N": (0.0, 1.0), "S": (0.0, -1.0), "E": (1.0, 0.0), "W": (-1.0, 0.0)}
BED_HEADBOARD_YAW_V16_21P = {"N": 0.0, "S": 180.0, "E": -90.0, "W": 90.0}
SIDE_AXIS = {"N": "Y", "S": "Y", "E": "X", "W": "X"}


def strict_visible_procedural_block_enabled_v16_60(output_role: str) -> bool:
    return (
        STRICT_REAL_ASSET_COVERAGE_ENABLED
        and not PROCEDURAL_ALGORITHM_ONLY
        and not ALLOW_VISIBLE_PROCEDURAL_FINAL_PREVIEW
        and output_role not in OPTIONAL_REAL_ASSET_ROLES_V16_82
        and output_role in (CRITICAL_REAL_ASSET_ROLES_V16_15 | VISIBLE_FINAL_PREVIEW_REAL_ASSET_ROLES_V16_60)
    )
FIXED_ASSET_DIMS = {
    "master_bed": (1.50, 2.00, 0.62),
    "master_bed_compact": (1.35, 1.95, 0.60),
    "guest_bed": (1.10, 1.90, 0.58),
    "guest_bed_compact": (0.95, 1.88, 0.56),
    "master_wardrobe": (1.20, 0.52, 2.05),
    "guest_wardrobe": (0.90, 0.45, 1.95),
    "guest_wardrobe_compact": (0.72, 0.40, 1.90),
    "nightstand": (0.38, 0.34, 0.50),
    "bedroom_desk": (0.95, 0.46, 0.74),
    "bookcase": (0.78, 0.32, 1.65),
    "media_console": (2.05, 0.38, 0.62),
    "kitchen_counter": (2.40, 0.62, 0.88),
    "kitchen_upper_cabinet": (1.80, 0.34, 0.72),
    "vanity_table": (0.92, 0.42, 0.76),
    "kitchen_sink": (0.56, 0.42, 0.08),
    "cooktop": (0.58, 0.42, 0.05),
    "range_hood": (0.76, 0.30, 0.42),
    "refrigerator": (0.64, 0.68, 1.78),
    "toilet": (0.46, 0.68, 0.78),
    "bath_sink": (0.58, 0.46, 0.84),
    "shower_stall": (0.88, 0.88, 1.95),
    "bathtub": (1.55, 0.72, 0.48),
}
COMPACT_MEDIA_CONSOLE_DIMS = (1.35, 0.32, 0.56)
NARROW_MEDIA_CONSOLE_DIMS = (0.95, 0.28, 0.54)
MIN_FRONT_CLEARANCE_M = 0.62
MIN_SIDE_CLEARANCE_M = 0.30
MIN_BATHTUB_AREA_M2 = 4.6
MIN_BATHTUB_SHORT_SIDE_M = 1.75
MIN_BATHTUB_LONG_SIDE_M = 2.35
FRIDGE_FRONT_CLEARANCE_M = 0.78
MIN_DESK_FRONT_CLEARANCE_M = float(os.environ.get("RHG_DESK_FRONT_CLEARANCE_M", "0.72"))
COMPACT_GUEST_DESK_DIMS = (0.68, 0.34, 0.74)
COMPACT_DESK_CHAIR_DIMS = (0.34, 0.34, 0.72)
NARROW_BALCONY_SHORT_SIDE_M = float(os.environ.get("RHG_NARROW_BALCONY_SHORT_SIDE_M", "1.35"))

CERTIFIED_SLOT_ASSET_IDS = {
    "master_bed": "hssd:objects/1/16100ba2844b8f89c2ba6e30677d13ffe45d82a7",
    "guest_bed": "hssd:objects/4/4fc6604f06b505cbdde5163d881c3c3f9626d094",
    "guest_desk": "artvip:Articulated_objects/Ikea_furniture/RIDSPO_Desk_oak_140X70cm/model_RIDSPO_Desk_oak_140X70cm",
    "guest_bookcase": "artvip:Articulated_objects/Ikea_furniture/HEMNES_Glass_door_cabinet_with_3_drawers_grey_green_light_brown_stained_90x197cm/model_HEMNES_Glass_door_cabinet_with_3_drawers_grey_green_light_brown_stained_90x197cm",
    "kitchen_refrigerator": "artvip:Articulated_objects/major_appliances/refrigerator/fridge_1/model_fridge_1",
    "bath_toilet": "hssd:objects/0/0c4ab4d4ccdc801b4093f10a9aa9c0bfd08ab584",
    "bath_sink": "hssd:objects/f/fbe362e4c8053cb93331a40b2741687f60795ec3",
}
CERTIFIED_WARDROBE_ASSET_IDS = {
    "hssd:objects/5/5b31f4fb7ff9d142b3d347a19a46d5f7bfa8962b",
}


def _prepare_room_conditioned_runtime_asset_v16_20(
    item: dict[str, Any] | None,
) -> dict[str, Any] | None:
    if not isinstance(item, dict):
        return None
    runtime_item = dict(item)
    role = str(runtime_item.get("role") or "").strip()
    if role and not isinstance(runtime_item.get("asset_semantic_contract_v16_17"), dict):
        synthesized = synthesized_asset_contract_v16_17(runtime_item, role)
        if synthesized:
            runtime_item["asset_semantic_contract_v16_17"] = synthesized
            retrieval_meta = runtime_item.get("room_conditioned_retrieval_v16_19")
            retrieval_meta = dict(retrieval_meta) if isinstance(retrieval_meta, dict) else {}
            retrieval_meta["semantic_contract_source"] = "strict_category_seed_v16_17"
            runtime_item["room_conditioned_retrieval_v16_19"] = retrieval_meta
    return runtime_item


def merge_room_conditioned_pool_asset_v16_24(
    pool_item: dict[str, Any],
    conditioned_item: dict[str, Any] | None,
) -> dict[str, Any]:
    if not isinstance(conditioned_item, dict):
        return dict(pool_item)
    merged = dict(pool_item)
    for key in (
        "asset_semantic_contract_v16_17",
        "canonical_front_axis",
        "functional_front_axis",
        "style_tags",
        "color_tags",
        "requires_pool_resolution",
    ):
        value = conditioned_item.get(key)
        if value not in (None, "", []):
            merged[key] = copy.deepcopy(value)
    metadata = conditioned_item.get("room_conditioned_retrieval_v16_19")
    if isinstance(metadata, dict):
        merged["room_conditioned_retrieval_v16_19"] = dict(metadata)
    contract = conditioned_item.get("asset_semantic_contract_v16_17")
    if isinstance(contract, dict):
        merged["asset_semantic_contract_v16_17"] = dict(contract)
        axis = (
            contract.get("front_axis")
            or (contract.get("orientation") or {}).get("functional_front_axis")
            or conditioned_item.get("canonical_front_axis")
        )
        if valid_front_axis(axis):
            merged["canonical_front_axis"] = str(axis)
    merged["real_asset_binding"] = "v16_24_certified_contract_trace"
    return merged


def room_conditioned_slot_asset_v16_20(slot_id: str) -> dict[str, Any] | None:
    if not ROOM_CONDITIONED_ASSET_RETRIEVAL_ENABLED:
        return None
    return _prepare_room_conditioned_runtime_asset_v16_20(
        selected_asset_for_generator_slot(ROOM_CONDITIONED_SLOT_INDEX, slot_id)
    )


def room_conditioned_replaced_kind_asset_v16_20(replaced_kind: str | None) -> dict[str, Any] | None:
    if not ROOM_CONDITIONED_ASSET_RETRIEVAL_ENABLED or not replaced_kind:
        return None
    return _prepare_room_conditioned_runtime_asset_v16_20(
        selected_asset_for_replaced_kind(ROOM_CONDITIONED_SLOT_INDEX, replaced_kind)
    )


def room_conditioned_source_slot_id_v16_25(item: dict[str, Any]) -> str:
    metadata = item.get("room_conditioned_retrieval_v16_19")
    if not isinstance(metadata, dict):
        return ""
    return str(metadata.get("source_slot_id") or "").strip()


def allow_room_conditioned_asset_in_pool_v16_25(item: dict[str, Any], pool_key: str) -> bool:
    source_slot_id = room_conditioned_source_slot_id_v16_25(item)
    if pool_key == "real_chair" and source_slot_id == "dining_dining_chair":
        return False
    return True


def is_guest_desk_chair_seed_v16_27(item: dict[str, Any]) -> bool:
    return room_conditioned_source_slot_id_v16_25(item) == "guest_desk_chair"


def dining_chair_rear_clearance_steps_v16_25(item: dict[str, Any]) -> tuple[float, ...]:
    if room_conditioned_source_slot_id_v16_25(item) == "dining_dining_chair":
        return (0.45, 0.40, 0.38, 0.35, 0.30, 0.25)
    return (0.45, 0.40, 0.38, 0.35)


def inject_room_conditioned_asset_pools_v16_20(
    pools: dict[str, list[dict[str, Any]]],
) -> dict[str, Any]:
    global ROOM_CONDITIONED_POOL_REPORT
    if not ROOM_CONDITIONED_ASSET_RETRIEVAL_ENABLED:
        return dict(ROOM_CONDITIONED_POOL_REPORT)
    report = inject_retrieval_assets(pools, ROOM_CONDITIONED_SLOT_INDEX)
    for slot_id, item in (ROOM_CONDITIONED_SLOT_INDEX.get("by_generator_slot") or {}).items():
        if item:
            CERTIFIED_SLOT_ASSET_IDS[str(slot_id)] = str(item["asset_id"])
    ROOM_CONDITIONED_POOL_REPORT = {
        **ROOM_CONDITIONED_POOL_REPORT,
        **report,
    }
    return dict(ROOM_CONDITIONED_POOL_REPORT)


PRIVATE_ROOM_IDS = {"master", "guest"}
KITCHEN_PROCEDURAL_KINDS = {"kitchen_counter", "kitchen_upper_cabinet", "kitchen_sink", "cooktop", "range_hood"}
WALL_ANCHORED_ROLES = {"bed", "wardrobe", "sofa", "cabinet", "desk", "sink", "refrigerator", "oven", "range_hood", "toilet", "bathtub", "mirror"}
FUNCTIONAL_ROOM_BUNDLE_SCHEMA_V16_22 = "robohousegen.functional_room_bundle.v16_22"
KITCHEN_COUNTER_MIN_RUN_M_V16_22 = 1.45
KITCHEN_HOOD_COOKTOP_MAX_AXIS_DELTA_M_V16_22 = 0.12
KITCHEN_SINK_COOKTOP_MIN_AXIS_GAP_M_V16_22 = 0.45
KITCHEN_SINK_COOKTOP_MAX_AXIS_GAP_M_V16_22 = 1.85
LIVING_TV_MEDIA_MAX_AXIS_DELTA_M_V16_22 = 0.18
BATH_FIXTURE_FRONT_CLEARANCE_M_V16_22 = 0.62
BATH_FRONT_CLEARANCE_OVERLAP_TOL_M2_V16_22 = 0.025
SOFT_INTERNAL_LAYOUT_WARNING_KINDS = {
    "dining_chair_rear_clearance_outside_room",
    "media_console_on_open_or_access_side",
    "bed_front_faces_access_side",
    "bath_fixture_on_door_access_side",
}
STRICT_DOOR_ROLES = WALL_ANCHORED_ROLES | {"television", "side_table", "lamp", "armchair", "plant"}
ADJ_GAP_M = float(os.environ.get("RHG_ADJ_GAP_M", "0.58"))
SCENE_WALL_HEIGHT_M = float(os.environ.get("RHG_WALL_HEIGHT_M", "3.0"))
DOOR_WIDTH_M = (production_door_width(os.environ) if os.environ.get('RHG_ASSET_SELECTION_POLICY') == 'content_diverse_v1'
                else float(os.environ.get("RHG_DOOR_WIDTH_M", "1.0")))
DOOR_HEIGHT_M = float(os.environ.get("RHG_DOOR_HEIGHT_M", "2.4"))
BALCONY_PORTAL_SIDE_CLEARANCE_M = float(os.environ.get("RHG_BALCONY_PORTAL_SIDE_CLEARANCE_M", "0.45"))
WINDOW_SILL_HEIGHT_M = float(os.environ.get("RHG_WINDOW_SILL_HEIGHT_M", "0.90"))
WINDOW_HEIGHT_M = float(os.environ.get("RHG_WINDOW_HEIGHT_M", "1.50"))
WINDOW_HEAD_HEIGHT_M = float(os.environ.get("RHG_WINDOW_HEAD_HEIGHT_M", str(WINDOW_SILL_HEIGHT_M + WINDOW_HEIGHT_M)))
BEDROOM_WINDOW_WIDTH_M = float(os.environ.get("RHG_BEDROOM_WINDOW_WIDTH_M", "1.50"))
WINDOW_RULES_ENABLED = os.environ.get("RHG_WINDOW_RULES", "1") != "0"   # window_rules.py: per-room size, sill, ratio, glazing
TOP_PLATE_ENABLED = os.environ.get("RHG_TOP_PLATE_ENABLED", "1") == "1"
TOP_PLATE_THICKNESS_M = float(os.environ.get("RHG_TOP_PLATE_THICKNESS_M", "0.12"))
TOP_PLATE_VIEWPORT_VISIBLE = os.environ.get("RHG_TOP_PLATE_VIEWPORT", "1") == "1"
TOP_PLATE_RENDER_VISIBLE = os.environ.get("RHG_TOP_PLATE_RENDER", "0") == "1"
TOP_PLATE_COLLISION_ENABLED = os.environ.get("RHG_TOP_PLATE_COLLISION", "0") == "1"
MIN_DOOR_OVERLAP_M = float(os.environ.get("RHG_MIN_DOOR_OVERLAP_M", "0.95"))
WALL_FACE_OFFSET_M = float(os.environ.get("RHG_WALL_FACE_OFFSET_M", "0.10"))
WALL_BACK_VISUAL_GAP_M = float(os.environ.get("RHG_WALL_BACK_VISUAL_GAP_M", "0.005"))


def build_ceiling_contract_v16_21p(plan: dict[str, Any]) -> dict[str, Any]:
    return {
        "schema": "robohousegen.ceiling_contract.v16_21p",
        "enabled": TOP_PLATE_ENABLED,
        "kind": "full_house_top_plate",
        "underside_z_m": round(float(SCENE_WALL_HEIGHT_M), 3),
        "thickness_m": round(float(TOP_PLATE_THICKNESS_M), 3),
        "visual_present": TOP_PLATE_ENABLED,
        "viewport_visible_default": TOP_PLATE_VIEWPORT_VISIBLE,
        "render_visible_default": TOP_PLATE_RENDER_VISIBLE,
        "collision_enabled_default": TOP_PLATE_COLLISION_ENABLED,
    }


def apply_scene_envelope_contract_v16_21p(plan: dict[str, Any]) -> dict[str, Any]:
    out = dict(plan)
    out["wall_height_m"] = round(float(SCENE_WALL_HEIGHT_M), 3)
    out["default_door_width_m"] = round(float(DOOR_WIDTH_M), 3)
    out["default_door_height_m"] = round(float(DOOR_HEIGHT_M), 3)
    out["ceiling_contract_v16_21p"] = build_ceiling_contract_v16_21p(out)
    out["windows"] = normalize_window_verticals_v16_21p(out.get("windows", []), out["wall_height_m"])
    out["doors"] = normalize_door_verticals_v16_21p(out.get("doors", []), out["default_door_height_m"])
    if WINDOW_RULES_ENABLED and out["windows"]:
        import window_rules   # the plan's wall height was provisional while the windows were laid out; glazing and ratios follow the final one
        window_rules.annotate_plan(out)
    return out


def normalize_door_verticals_v16_21p(doors: list[dict[str, Any]], default_height_m: float | None = None) -> list[dict[str, Any]]:
    height = round(float(default_height_m if default_height_m is not None else DOOR_HEIGHT_M), 3)
    normalized: list[dict[str, Any]] = []
    for raw in doors or []:
        door = dict(raw)
        door["door_height_m"] = height
        door["opening_height_m"] = height
        door["head_height_m"] = height
        door["sill_height_m"] = 0.0
        normalized.append(door)
    return normalized


def fixed_residential_portal_interval_v16_21p(
    lo: float,
    hi: float,
    *,
    width_m: float | None = None,
) -> tuple[float, float] | None:
    """Return a centered fixed-width portal interval inside a shared wall span."""
    width = round(float(width_m if width_m is not None else DOOR_WIDTH_M), 3)
    lo_f = float(lo)
    hi_f = float(hi)
    if hi_f - lo_f + 1e-6 < width:
        return None
    mid = (lo_f + hi_f) / 2.0
    return round(mid - width / 2.0, 3), round(mid + width / 2.0, 3)


def is_balcony_connection_rec_v16_21p(rec: dict[str, Any]) -> bool:
    values = {str(v) for v in rec.get("room_ids", [])} | {str(v) for v in rec.get("room_types", [])}
    return "balcony" in values


def has_compliant_balcony_opening_v16_21p(plan: dict[str, Any]) -> bool:
    for adj in plan.get("topology_adjacencies", []):
        if not adj.get("open_connection") or not is_balcony_connection_rec_v16_21p(adj):
            continue
        side_clearance = float(adj.get("balcony_side_clearance_m", 0.0) or 0.0)
        opening_height = float(adj.get("opening_height_m", DOOR_HEIGHT_M) or DOOR_HEIGHT_M)
        clear_width = float(adj.get("clear_width_m", 0.0) or 0.0)
        if abs(side_clearance - BALCONY_PORTAL_SIDE_CLEARANCE_M) > 0.02:
            continue
        if abs(opening_height - DOOR_HEIGHT_M) > 0.02:
            continue
        if clear_width + 1e-6 < DOOR_WIDTH_M:
            continue
        return True
    return False


def master_balcony_seal_allowed_v16_21p(plan: dict[str, Any], adj: dict[str, Any]) -> bool:
    if not adj.get("balcony_opening_suppressed_v16_21p"):
        return False
    return has_compliant_balcony_opening_v16_21p(plan)


def balcony_portal_interval_v16_21p(lo: float, hi: float) -> tuple[float, float] | None:
    lo_f = float(lo)
    hi_f = float(hi)
    clearance = round(float(BALCONY_PORTAL_SIDE_CLEARANCE_M), 3)
    if hi_f - lo_f + 1e-6 >= float(DOOR_WIDTH_M) + clearance * 2.0:
        return round(lo_f + clearance, 3), round(hi_f - clearance, 3)
    return None


def select_primary_balcony_openings_v16_21p(raw_adjs: list[dict[str, Any]]) -> None:
    """Keep one compliant wide balcony opening per balcony room."""
    candidates_by_balcony: dict[str, list[tuple[float, float, dict[str, Any]]]] = defaultdict(list)
    for rec in raw_adjs:
        if not rec.get("open_connection") or not is_balcony_connection_rec_v16_21p(rec):
            continue
        interval = rec.get("overlap_interval_m") or []
        if len(interval) < 2:
            continue
        portal = balcony_portal_interval_v16_21p(float(interval[0]), float(interval[1]))
        if portal is None:
            rec["balcony_opening_suppressed_v16_21p"] = {
                "reason": "overlap_too_short_for_450mm_side_clearance",
                "available_overlap_m": round(float(rec.get("overlap_len_m", 0.0)), 3),
                "required_overlap_m": round(float(DOOR_WIDTH_M) + float(BALCONY_PORTAL_SIDE_CLEARANCE_M) * 2.0, 3),
            }
            rec["open_connection"] = False
            rec["connection_kind"] = "solid_wall_short_balcony_adjacency_v16_21p"
            continue
        balcony_ids = [
            str(rid)
            for rid, room_type in zip(rec.get("room_ids", []), rec.get("room_types", []))
            if str(rid) == "balcony" or str(room_type) == "balcony"
        ]
        balcony_id = balcony_ids[0] if balcony_ids else "balcony"
        width = round(float(portal[1]) - float(portal[0]), 3)
        public_priority = 1.0 if any(str(t) in PUBLIC_TYPES for t in rec.get("room_types", [])) else 0.0
        candidates_by_balcony[balcony_id].append((width, public_priority, rec))
    selected_ids: set[int] = set()
    for candidates in candidates_by_balcony.values():
        if not candidates:
            continue
        _width, _public_priority, selected_rec = sorted(candidates, key=lambda item: (item[0], item[1]), reverse=True)[0]
        selected_ids.add(id(selected_rec))
    for rec in raw_adjs:
        if not rec.get("open_connection") or not is_balcony_connection_rec_v16_21p(rec):
            continue
        if id(rec) in selected_ids:
            rec["primary_balcony_opening_v16_21p"] = True
            continue
        rec["balcony_opening_suppressed_v16_21p"] = {
            "reason": "secondary_balcony_adjacency_suppressed_keep_single_wide_opening",
            "available_overlap_m": round(float(rec.get("overlap_len_m", 0.0)), 3),
        }
        rec["open_connection"] = False
        rec["connection_kind"] = "solid_wall_secondary_balcony_adjacency_v16_21p"


def window_vertical_contract_v16_21p(wall_height_m: float | None = None) -> dict[str, float]:
    wall_height = float(wall_height_m if wall_height_m is not None else SCENE_WALL_HEIGHT_M)
    target_sill = float(WINDOW_SILL_HEIGHT_M)
    target_height = float(WINDOW_HEIGHT_M)
    head = min(float(WINDOW_HEAD_HEIGHT_M), target_sill + target_height, wall_height - 0.25)
    sill = max(0.75, min(target_sill, head - target_height))
    head = max(sill + target_height, head)
    return {
        "sill_height_m": round(sill, 3),
        "head_height_m": round(head, 3),
    }


def normalize_window_verticals_v16_21p(windows: list[dict[str, Any]], wall_height_m: float | None = None) -> list[dict[str, Any]]:
    vertical = window_vertical_contract_v16_21p(wall_height_m)
    normalized = []
    for window in windows:
        item = dict(window)
        item["sill_height_m"] = vertical["sill_height_m"]
        item["head_height_m"] = vertical["head_height_m"]
        if WINDOW_RULES_ENABLED:
            import window_rules
            kind = window_rules.kind_of(item.get("room_type"), item.get("room_id"))
            if kind and kind != "balcony":
                wall_h = float(wall_height_m if wall_height_m is not None else SCENE_WALL_HEIGHT_M)
                item["sill_height_m"], item["head_height_m"] = window_rules.vertical(kind, wall_h)
        normalized.append(item)
    return normalized


def wall_back_inset(depth: float, gap: float = WALL_BACK_VISUAL_GAP_M) -> float:
    """Distance from wall centerline to object center for a visually flush back face."""
    return float(depth) / 2.0 + float(gap)


def is_hard_semantic_group_warning_v16_15(warning: dict[str, Any]) -> bool:
    kind = warning.get("kind")
    if kind in SOFT_INTERNAL_LAYOUT_WARNING_KINDS:
        return False
    if kind == "wall_backed_item_on_open_connection_side":
        media_selection = warning.get("media_anchor_selection_v16_15") or {}
        if media_selection.get("method") == "open_side_keepout_ranked_fallback":
            return False
        overlap = warning.get("open_connection_overlap_area_m2", media_selection.get("open_overlap_area_m2"))
        if overlap is not None and float(overlap) <= 0.03:
            return False
    return True


def asset_footprint(item: dict[str, Any]) -> float:
    dims = item.get("dimensions_m") or [0.6, 0.6, 1.0]
    return max(0.01, float(dims[0])) * max(0.01, float(dims[1]))


def dims3(item: dict[str, Any]) -> tuple[float, float, float]:
    dims = item.get("dimensions_m") or [0.6, 0.6, 0.6]
    return float(dims[0]), float(dims[1]), float(dims[2])


def asset_text(item: dict[str, Any]) -> str:
    return " ".join(str(item.get(k, "")) for k in ("asset_id", "source", "suffix")).lower()


def is_upright_fridge(item: dict[str, Any]) -> bool:
    x, y, z = dims3(item)
    text = asset_text(item)
    return ("fridge" in text or "refrigerator" in text) and z >= 1.45 and max(x, y) <= 1.15


def is_bedroom_desk(item: dict[str, Any]) -> bool:
    if item.get("procedural_kind") == "bedroom_desk":
        return True
    x, y, z = dims3(item)
    text = asset_text(item)
    if "desk" in text and z <= 0.95 and max(x, y) >= 0.9:
        return True
    # HSSD furniture has weak labels; keep only desk-like proportions.
    return 0.68 <= z <= 0.92 and max(x, y) >= 1.05 and min(x, y) >= 0.45 and max(x, y) <= 1.95


def is_bath_sink(item: dict[str, Any]) -> bool:
    x, y, z = dims3(item)
    text = category_text(item).replace("_", " ")
    if not has_any(text, ("bathroom", "bath sink", "basin", "washbasin", "vanity")):
        return False
    if has_any(text, ("kitchenroom", "kitchen room", "kitchen sink", "sink054", "dishwasher", "laboratory", "lab item")):
        return False
    # Bathroom vanity / basin assets are acceptable only in the bathroom. Very wide
    # or wardrobe-sized "sink" candidates are rejected so they cannot masquerade as
    # basins or bedroom furniture.
    return 0.35 <= min(x, y) <= 0.75 and 0.45 <= max(x, y) <= 1.25 and 0.45 <= z <= 1.75


def category_text(item: dict[str, Any]) -> str:
    return " ".join(
        str(item.get(k, ""))
        for k in (
            "category",
            "normalized_category",
            "display_name",
            "tags",
            "asset_id",
            "source",
            "suffix",
        )
    ).lower()


def has_any(text: str, words: tuple[str, ...]) -> bool:
    return any(word in text for word in words)


def has_none(text: str, words: tuple[str, ...]) -> bool:
    return not any(word in text for word in words)


def semantic_text_without_source_v16_16(item: dict[str, Any]) -> str:
    return " ".join(str(item.get(k, "")) for k in ("category", "asset_id", "suffix")).lower()


def semantic_terms_v16_16(text: str) -> set[str]:
    return {term for term in re.split(r"[^a-z0-9]+", text.lower()) if term}


def cup_tableware_kind_from_terms_v16_93(terms: set[str]) -> str | None:
    negative = {
        "cabinet",
        "cupboard",
        "wardrobe",
        "chair",
        "table",
        "lamp",
        "rack",
        "platerack",
        "stationery",
        "letter",
        "paper",
        "document",
        "file",
        "storage",
        "box",
        "resource",
        "material",
        "plant", "plants", "grass", "flower", "flowers", "succulent",
        "planter", "potted", "foliage", "cactus", "bonsai",
        "flush", "electrical", "electric", "socket", "switch",
        "wallplate", "faceplate", "wall", "toilet",
    }
    if terms & negative:
        return None
    if terms & {"bowl", "bowls"}:
        return "bowl"
    if terms & {"plate", "plates"} and terms & {
        "dinner", "dining", "salad", "dessert", "soup", "pasta", "food",
        "dish", "dishware", "tableware", "porcelain", "ceramic", "serving",
    }:
        return "plate"
    if terms & {"cup", "cups", "mug", "mugs"}:
        return "cup"
    return None


def tableware_kind_for_asset_v17(item: dict[str, Any]) -> str | None:
    # Preserve indexed semantics; a requested replacement kind is not evidence.
    text = " ".join(str(value or "") for value in (
        item.get("source_category_v17", item.get("category")),
        item.get("normalized_category"), item.get("display_name"), item.get("tags"),
    ))
    return cup_tableware_kind_from_terms_v16_93(semantic_terms_v16_16(text))


TABLEWARE_ALIAS_KIND_BY_POOL_V16_98 = {
    "dining_plate": "plate",
    "table_cup": "cup",
    "small_bowl": "bowl",
}


TABLEWARE_CATEGORY_BY_KIND_V16_98 = {
    "plate": "plate dish dishware",
    "cup": "cup mug drinkware dishware",
    "bowl": "bowl dish dishware",
}


def _category_without_tableware_v16_98(text: str) -> str:
    return re.sub(r"\btableware\b", "dishware", str(text or ""), flags=re.IGNORECASE)


def apply_replaced_kind_semantics_v16_98(
    item: dict[str, Any],
    output_role: str,
    replaced_kind: str | None,
) -> dict[str, Any]:
    out = dict(item)
    kind = TABLEWARE_ALIAS_KIND_BY_POOL_V16_98.get(str(replaced_kind or ""))
    if str(output_role) == "cup":
        actual_kind = tableware_kind_for_asset_v17(out)
        if actual_kind is None or (kind is not None and kind != actual_kind):
            return out
        kind = actual_kind
    if str(output_role) == "cup" and kind:
        category = _category_without_tableware_v16_98(out.get("category") or "")
        semantic = TABLEWARE_CATEGORY_BY_KIND_V16_98.get(kind, "cup dishware")
        out["category"] = " ".join(part for part in (semantic, category) if part).strip()
        out["source_category_v17"] = item.get("source_category_v17", item.get("category"))
        out["role"] = "cup"
        out["semantic_tabletop_kind_v16_98"] = kind
    if replaced_kind:
        out["replaces_procedural_kind"] = replaced_kind
    return out


def backfill_tableware_alias_pools_v16_98(
    pools: dict[str, list[dict[str, Any]]],
) -> dict[str, list[dict[str, Any]]]:
    out = {str(key): list(items) for key, items in pools.items()}
    cup_items = list(out.get("cup") or [])
    for alias, wanted_kind in TABLEWARE_ALIAS_KIND_BY_POOL_V16_98.items():
        exact: list[dict[str, Any]] = []
        seen: set[str] = set()
        for item in [*out.get(alias, []), *cup_items]:
            actual_kind = tableware_kind_for_asset_v17(item)
            if actual_kind == wanted_kind:
                key = str(item.get("asset_id") or item.get("canonical_path") or id(item))
                if key not in seen:
                    exact.append(apply_replaced_kind_semantics_v16_98(item, "cup", alias))
                    seen.add(key)
        out[alias] = exact
    return out


def bathtub_runtime_dimensions_from_text_v16_96(text: str) -> tuple[list[float], str] | None:
    terms = semantic_terms_v16_16(text)
    if "bathtub" not in terms:
        return None
    negative = {
        "caddy",
        "faucet",
        "mat",
        "brush",
        "toiletborstelset",
        "toilet",
        "shower",
        "hot",
        "spa",
        "toy",
        "tube",
        "beer",
        "train",
        "light",
        "shade",
    }
    if terms & negative:
        return None
    match = re.search(
        r"\b(\d+(?:\.\d+)?)\s*cm\s*x\s*(\d+(?:\.\d+)?)\s*cm\s*x\s*(\d+(?:\.\d+)?)\s*cm\b",
        text,
        flags=re.IGNORECASE,
    )
    if match:
        values = sorted(float(match.group(index)) / 100.0 for index in (1, 2, 3))
        return [round(values[2], 5), round(values[1], 5), round(values[0], 5)], "parsed_bathtub_cm_token"
    return [1.70, 0.75, 0.55], "semantic_bathtub_default"


def is_lamp_asset_v16_16(item: dict[str, Any]) -> bool:
    text = semantic_text_without_source_v16_16(item)
    terms = semantic_terms_v16_16(text)
    lamp_like = (
        "lamp" in terms
        or "light" in terms
        or "lighting" in terms
        or any(term.endswith("lamp") or term.endswith("light") for term in terms)
    )
    if not lamp_like:
        return False
    return has_none(text, ("kitchenroom", "kitchen_room", "kitchen other", "pot", "box", "chair", "cabinet", "toy"))


def is_table_lamp_asset_v16_16(item: dict[str, Any]) -> bool:
    if not is_lamp_asset_v16_16(item):
        return False
    x, y, z = dims3(item)
    return max(x, y) <= 0.55 and 0.12 <= z <= 0.95


FRONT_AXIS_ANGLE_DEG = {"+X": 0.0, "+Y": 90.0, "-X": 180.0, "-Y": -90.0}


def normalize_yaw_deg(value: float) -> float:
    return float(((float(value) + 180.0) % 360.0) - 180.0)


def valid_front_axis(axis: Any) -> str | None:
    value = str(axis or "").strip().upper()
    return value if value in FRONT_AXIS_ANGLE_DEG else None


def load_asset_orientation_overlay(path: Path | None) -> dict[str, dict[str, Any]]:
    if path is None or not path.exists():
        return {}
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return {}
    overlays = raw.get("overlays") if isinstance(raw, dict) else None
    if isinstance(overlays, list):
        return {
            str(overlay.get("asset_id")): dict(overlay)
            for overlay in overlays
            if isinstance(overlay, dict) and overlay.get("asset_id")
        }
    if isinstance(raw, dict):
        return {
            str(asset_id): dict(overlay)
            for asset_id, overlay in raw.items()
            if isinstance(overlay, dict)
        }
    return {}


def orientation_axis_fields_for_role(output_role: str) -> tuple[str, ...]:
    role = str(output_role or "")
    if role == "bed":
        return ("head_axis",)
    if role in {"cabinet", "wardrobe", "refrigerator"}:
        return ("door_front_axis", "functional_front_axis")
    if role == "television":
        return ("screen_front_axis", "functional_front_axis")
    return ("functional_front_axis",)


def overlay_field_confidence(overlay: dict[str, Any], field: str) -> float:
    confidence = overlay.get("field_confidence") or {}
    try:
        return float(confidence.get(field, 0.0)) if isinstance(confidence, dict) else 0.0
    except (TypeError, ValueError):
        return 0.0


def apply_asset_orientation_overlay(
    item: dict[str, Any],
    output_role: str,
    overlay_index: dict[str, dict[str, Any]],
    min_confidence: float = ASSET_ORIENTATION_MIN_CONFIDENCE,
) -> dict[str, Any]:
    asset_id = str(item.get("asset_id") or "")
    overlay = overlay_index.get(asset_id)
    if not overlay or overlay.get("review_required") or not overlay.get("resolved"):
        return item
    axes = overlay.get("orientation_axes") or {}
    if not isinstance(axes, dict):
        return item
    selected_field = ""
    selected_axis: str | None = None
    selected_confidence = 0.0
    for field in orientation_axis_fields_for_role(output_role):
        axis = valid_front_axis(axes.get(field))
        confidence = overlay_field_confidence(overlay, field)
        if axis and confidence >= min_confidence:
            selected_field = field
            selected_axis = axis
            selected_confidence = confidence
            break
    if not selected_axis:
        return item

    out = dict(item)
    out["canonical_front_axis"] = selected_axis
    functional_front_axis = valid_front_axis(axes.get("functional_front_axis"))
    if functional_front_axis:
        out["functional_front_axis"] = functional_front_axis
    field_source = overlay.get("field_source") or {}
    out["semantic_orientation_source"] = (
        field_source.get(selected_field)
        if isinstance(field_source, dict)
        else None
    ) or "asset_orientation_overlay_v16_11"
    out["semantic_orientation_selected_field"] = selected_field
    out["semantic_orientation_confidence"] = round(selected_confidence, 3)
    out["semantic_orientation_overlay_schema"] = overlay.get("schema")
    out["semantic_orientation_axes"] = {
        str(field): axis
        for field, axis in axes.items()
        if valid_front_axis(axis)
    }
    return out


def canonical_front_angle_deg(item: dict[str, Any]) -> float:
    axis = valid_front_axis(item.get("canonical_front_axis") or item.get("functional_front_axis") or "+Y")
    return FRONT_AXIS_ANGLE_DEG.get(axis or "+Y", 90.0)


def is_procedural_asset_item_v16_21p(item: dict[str, Any]) -> bool:
    asset_id = str(item.get("asset_id") or "")
    return (
        bool(item.get("procedural_kind"))
        or asset_id.startswith("procedural:")
        or asset_id.startswith("procedural_fallback:")
        or str(item.get("source") or "") == "procedural_asset_pool_fallback"
    )


def asset_yaw_for_contract_yaw(item: dict[str, Any], contract_yaw_deg: float) -> float:
    """Convert a layout yaw that assumes local +Y front into this asset's yaw.

    The metric layout contract was authored with the same convention as the
    procedural proxies: local +Y is the semantic front.  Real assets carry their
    own canonical_front_axis, so a chair whose front is +X needs a different
    Blender yaw to face the same table.
    """
    if is_procedural_asset_item_v16_21p(item):
        return float(contract_yaw_deg)
    desired_world_front_angle = normalize_yaw_deg(float(contract_yaw_deg) + 90.0)
    return normalize_yaw_deg(desired_world_front_angle - canonical_front_angle_deg(item))


def asset_yaw_for_role_contract_yaw(item: dict[str, Any], contract_yaw_deg: float, output_role: str) -> float:
    yaw = asset_yaw_for_contract_yaw(item, contract_yaw_deg)
    if output_role == "bed" and not is_procedural_asset_item_v16_21p(item):
        # Keep v16.16's split: procedural bed yaw is the layout algorithm's slot
        # yaw, while real bed meshes may need the headboard-axis adapter.
        return normalize_yaw_deg(yaw + 180.0)
    return yaw


def world_front_vector_for_asset(item: dict[str, Any], yaw_deg: float) -> tuple[float, float]:
    angle = math.radians(canonical_front_angle_deg(item) + float(yaw_deg))
    return math.cos(angle), math.sin(angle)


def bed_headboard_yaw_for_side_v16_21p(side: str) -> float:
    return BED_HEADBOARD_YAW_V16_21P.get(str(side), SIDE_YAW.get(str(side), 0.0))


def align_wall_anchor_record_front_v16_25(rec: dict[str, Any], side: str) -> bool:
    if side not in WALL_ANCHOR_FRONT_VECTOR_V16_25:
        return False
    item = rec.get("item")
    if not isinstance(item, dict):
        return False
    role = str(item.get("role") or "")
    is_bed = role == "bed"
    if is_bed and is_procedural_asset_item_v16_21p(item):
        yaw = float(item.get("yaw_deg", 0.0))
        current = world_front_vector_for_asset(item, yaw)
        item["world_front_vector_xy"] = [round(current[0], 4), round(current[1], 4)]
        item["wall_anchor_front_alignment_v16_25"] = {
            "side": side,
            "skipped": True,
            "reason": "procedural_bed_uses_layout_slot_yaw",
        }
        return False
    target = BED_HEADBOARD_FRONT_VECTOR_V16_25[side] if is_bed else WALL_ANCHOR_FRONT_VECTOR_V16_25[side]
    reason = (
        "align_bed_headboard_toward_anchor_wall"
        if is_bed
        else "flip_wall_backed_asset_front_away_from_anchor_wall"
    )
    yaw = float(item.get("yaw_deg", 0.0))
    current = world_front_vector_for_asset(item, yaw)
    current_dot = current[0] * target[0] + current[1] * target[1]
    if current_dot >= 0.5:
        item["world_front_vector_xy"] = [round(current[0], 4), round(current[1], 4)]
        return False
    flipped_yaw = normalize_yaw_deg(yaw + 180.0)
    flipped = world_front_vector_for_asset(item, flipped_yaw)
    flipped_dot = flipped[0] * target[0] + flipped[1] * target[1]
    if flipped_dot <= current_dot:
        return False
    item["yaw_deg"] = round(float(flipped_yaw), 4)
    item["world_front_vector_xy"] = [round(flipped[0], 4), round(flipped[1], 4)]
    item["wall_anchor_front_alignment_v16_25"] = {
        "side": side,
        "previous_yaw_deg": round(float(yaw), 4),
        "aligned_yaw_deg": round(float(flipped_yaw), 4),
        "previous_dot": round(float(current_dot), 4),
        "aligned_dot": round(float(flipped_dot), 4),
        "reason": reason,
    }
    return True


def strict_role_category_ok(item: dict[str, Any], output_role: str) -> bool:
    if item.get("procedural_kind"):
        return True
    text = category_text(item)
    x, y, z = dims3(item)
    min_xy, max_xy = min(x, y), max(x, y)
    if output_role == "bed":
        return has_any(text, ("bed",)) and has_none(text, ("hospital", "medical", "pet", "dog", "cat", "bunk", "sofa", "chair")) and 0.70 <= min_xy <= 2.20 and 1.45 <= max_xy <= 2.60 and 0.25 <= z <= 1.65
    if output_role == "sofa":
        return has_any(text, ("sofa", "couch", "loveseat")) and has_none(text, ("office", "dining", "wheelchair", "stool", "chair", "table", "cabinet")) and 0.55 <= min_xy <= 1.35 and 1.25 <= max_xy <= 3.60 and 0.45 <= z <= 1.45
    if output_role == "armchair":
        return has_any(text, ("armchair", "lounge chair", "chair")) and has_none(text, ("table", "cabinet", "wheelchair", "gaming", "office", "stool", "swing")) and 0.42 <= min_xy <= 1.05 and 0.48 <= max_xy <= 1.25 and 0.45 <= z <= 1.35
    if output_role == "desk":
        return (has_any(text, ("desk", "writing table")) or ("table" in text and 0.62 <= z <= 0.92)) and has_none(text, ("chair", "stool", "cabinet", "sink", "toilet", "lamp", "plant", "coffee")) and 0.42 <= min_xy <= 0.90 and 0.85 <= max_xy <= 1.75 and 0.62 <= z <= 0.95
    if output_role == "cabinet":
        return has_any(text, ("cabinet", "console", "tv stand", "media console", "cupboard")) and has_none(text, ("barbecue", "sink", "basin", "vanity", "toilet", "oven", "stove", "refrigerator", "fridge", "lamp", "chair", "table", "bath", "shower", "lab", "chest")) and 0.25 <= min_xy <= 0.90 and 0.55 <= max_xy <= 2.60 and 0.35 <= z <= 2.30
    if output_role == "sink":
        return has_any(text, ("sink", "basin", "washbasin", "vanity")) and has_none(text, ("toilet", "bathtub", "shower", "chair", "bed", "refrigerator", "fridge")) and 0.30 <= min_xy <= 0.90 and 0.40 <= max_xy <= 1.40 and 0.12 <= z <= 1.35
    if output_role == "toilet":
        return has_any(text, ("toilet", "closestool")) and has_none(text, ("sink", "basin", "bathtub", "shower", "stool chair", "chair")) and 0.30 <= min_xy <= 0.85 and 0.38 <= max_xy <= 1.20 and 0.30 <= z <= 1.25
    if output_role == "refrigerator":
        return has_any(text, ("refrigerator", "fridge")) and has_none(text, ("cabinet", "oven", "microwave", "sink")) and 0.42 <= min_xy <= 0.90 and 0.50 <= max_xy <= 1.15 and 1.35 <= z <= 2.10
    if output_role == "oven":
        return has_any(text, ("oven", "stove", "cooktop", "range", "kitchen appliance")) and has_none(text, ("lamp", "chair", "table", "sink", "refrigerator", "fridge")) and 0.25 <= min_xy <= 0.95 and 0.35 <= max_xy <= 1.40 and 0.02 <= z <= 1.25
    if output_role == "range_hood":
        return has_any(text, ("range hood", "hood")) and has_none(text, ("lamp", "chair", "table", "cabinet")) and 0.20 <= min_xy <= 0.70 and 0.35 <= max_xy <= 1.20 and 0.05 <= z <= 1.05
    if output_role == "television":
        return has_any(text, ("television", " tv", "tv_", "tv-", "model_tv")) and has_none(text, ("remote", "cabinet", "table", "chair")) and 0.20 <= min_xy <= 0.75 and 0.55 <= max_xy <= 1.65 and 0.20 <= z <= 1.85
    if output_role == "rug":
        return has_any(text, ("rug", "carpet")) and has_none(text, ("wall", "curtain")) and 0.50 <= min_xy <= 3.20 and 0.70 <= max_xy <= 4.20 and z <= 0.12
    if output_role == "mirror":
        return has_any(text, ("mirror",)) and has_none(text, ("cabinet", "chest", "table", "chair", "lamp")) and min_xy <= 0.35 and 0.35 <= max_xy <= 2.40 and 0.02 <= z <= 2.40
    if output_role == "shower":
        if "showerhead" in text:
            return has_none(text, ("bathtub", "toilet", "sink", "chair", "table")) and 0.05 <= min_xy <= 0.45 and 0.08 <= max_xy <= 0.80 and 0.08 <= z <= 0.85
        return has_any(text, ("shower",)) and has_none(text, ("bathtub", "toilet", "sink", "chair", "table")) and 0.45 <= min_xy <= 1.25 and 0.55 <= max_xy <= 1.60 and 0.80 <= z <= 2.40
    if output_role == "dining_table":
        return has_any(text, ("dining table", "table")) and has_none(text, ("tablet", "tablecloth", "foldingtable", "folding table", "small_living_room", "small living room", "desk", "coffee", "dressing", "chair", "stool", "lamp", "toy", "cabinet", "wardrobe", "teatablechair")) and 0.45 <= min_xy <= 1.50 and 0.75 <= max_xy <= 2.30 and 0.45 <= z <= 1.10
    if output_role == "dining_chair":
        return has_any(text, ("chair", "stool")) and has_none(text, ("table", "cabinet", "wardrobe", "lamp", "toy")) and 0.24 <= min_xy <= 0.85 and 0.28 <= max_xy <= 1.05 and 0.45 <= z <= 1.45
    if output_role == "coffee_table":
        return (
            "coffee" in text
            or "tea table" in text
            or "teatable" in text
            or has_any(text, ("low table", "center table", "smalltable", "bigtable"))
            or ("table" in text and z <= 0.52)
        ) and has_none(text, ("chair", "stool", "lamp", "toy", "cabinet", "wardrobe", "side table", "end table", "nightstand", "bedside")) and 0.35 <= min_xy <= 1.25 and 0.50 <= max_xy <= 1.90 and 0.18 <= z <= 0.52
    if output_role == "side_table":
        return has_any(text, ("side table", "end table", "nightstand", "table")) and has_none(text, ("chair", "stool", "lamp", "toy", "cabinet", "wardrobe")) and 0.20 <= min_xy <= 0.85 and 0.25 <= max_xy <= 1.10 and 0.25 <= z <= 1.05
    if output_role == "cup":
        return tableware_kind_for_asset_v17(item) is not None and max_xy <= 0.55 and z <= 0.50
    if output_role == "book":
        return has_any(text, ("book", "notebook", "magazine")) and has_none(text, ("cabinet", "wardrobe", "chair", "table", "lamp", "box")) and max_xy <= 0.55 and z <= 0.35
    if output_role == "vase":
        return has_any(text, ("vase", "decoration", "plant", "flowerpot")) and has_none(text, ("cabinet", "wardrobe", "chair", "table", "lamp")) and max_xy <= 0.75 and z <= 1.30
    if output_role == "lamp":
        return is_lamp_asset_v16_16(item)
    if output_role == "bathtub":
        return "bathtub" in text and "shower" not in text and 0.45 <= min_xy <= 1.10 and 1.00 <= max_xy <= 2.30 and 0.25 <= z <= 1.40
    if output_role == "wardrobe":
        # Bedroom storage must read as a real full-height wardrobe/closet.
        # Generic low cabinets are rejected because they visually become random
        # blocks beside the bed; if no reviewed wardrobe exists we fallback to the
        # deterministic fixed wardrobe instead of using a misleading asset.
        if item.get("asset_id") in CERTIFIED_WARDROBE_ASSET_IDS:
            return True
        return has_any(text, ("wardrobe", "closet", "armoire")) and has_none(text, ("barbecue", "sink", "basin", "vanity", "bath", "toilet", "shower", "oven", "stove", "refrigerator", "fridge", "lab", "tv stand", "tvcabinet", "media", "shoe")) and 0.38 <= min_xy <= 0.95 and 0.75 <= max_xy <= 3.10 and 1.55 <= z <= 2.85
    if output_role == "plant":
        return has_any(text, ("plant", "potted", "flower", "flowerpot")) and has_none(text, ("basket", "box", "trash", "bin"))
    return True


def media_console_positive_text_v16_84(item: dict[str, Any]) -> str:
    return " ".join(
        str(item.get(key) or "")
        for key in ("category", "asset_id", "canonical_path", "runtime_path", "path", "suffix")
    ).lower()


def media_console_candidate_ok_v16_58(item: dict[str, Any]) -> bool:
    text = category_text(item)
    positive_text = media_console_positive_text_v16_84(item)
    x, y, z = dims3(item)
    min_xy, max_xy = min(x, y), max(x, y)
    media_named = has_any(
        positive_text,
        ("kitchen_with_parlor_tvcabinet", "tvcabinet", "tv cabinet", "tv stand", "media console", "console"),
    )
    if has_any(text, ("kitchen", "counter", "base cabinet")) and not media_named:
        return False
    generic_low_cabinet = has_any(text, ("cabinet", "cupboard")) and max_xy >= 1.15
    return (
        (media_named or generic_low_cabinet)
        and has_none(text, ("barbecue", "sink", "basin", "toilet", "oven", "refrigerator", "fridge", "lab"))
        and 0.25 <= min_xy <= 0.90
        and 1.00 <= max_xy <= 2.80
        and 0.35 <= z <= 0.95
    )


def media_console_candidates_v16_58(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [item for item in items if media_console_candidate_ok_v16_58(item)]


def unique_asset_items_v16_83(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    seen: set[str] = set()
    for item in items:
        key = str(item.get("asset_id") or item.get("canonical_path") or item.get("runtime_path") or id(item))
        if key in seen:
            continue
        seen.add(key)
        out.append(item)
    return out


def kitchen_counter_candidate_ok_v16_58(item: dict[str, Any]) -> bool:
    text = category_text(item)
    asset_text = " ".join(
        str(item.get(key) or "")
        for key in ("asset_id", "canonical_path", "runtime_path", "path")
    ).lower()
    if any(token in asset_text for token in KNOWN_OVERSIZED_KITCHEN_COUNTER_ASSET_TOKENS_V16_58):
        return False
    x, y, z = dims3(item)
    min_xy, max_xy = min(x, y), max(x, y)
    cabinet_like = has_any(text, ("kitchen counter", "base cabinet", "counter", "cupboard", "cabinet"))
    return (
        cabinet_like
        and has_none(
            text,
            (
                "sink",
                "basin",
                "toilet",
                "oven",
                "stove",
                "refrigerator",
                "fridge",
                "chair",
                "table",
                "wardrobe",
                "closet",
                "bookcase",
                "television",
                "media",
                "console",
                "shower",
                "bathtub",
                "lamp",
                "bed",
            ),
        )
        and 0.35 <= min_xy <= 0.72
        and KITCHEN_COUNTER_MIN_RUN_M_V16_22 <= max_xy <= 2.15
        and 0.55 <= z <= 1.15
    )


def kitchen_counter_candidate_score_v16_58(item: dict[str, Any]) -> float:
    x, y, z = dims3(item)
    min_xy, max_xy = min(x, y), max(x, y)
    return (
        abs(max_xy - 1.70)
        + 1.25 * abs(min_xy - 0.58)
        + 0.80 * abs(z - 0.88)
    )


def kitchen_counter_candidates_v16_58(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    filtered = [item for item in items if kitchen_counter_candidate_ok_v16_58(item)]
    return sorted(
        filtered,
        key=lambda item: (
            kitchen_counter_candidate_score_v16_58(item),
            str(item.get("quality_tier") or ""),
            str(item.get("asset_id") or ""),
        ),
    )


def load_asset_semantic_contracts_v16_17(path: Path | None) -> dict[str, dict[str, Any]]:
    if path is None or not path.exists():
        return {}
    data = json.loads(path.read_text(encoding="utf-8"))
    contracts = data.get("contracts", data) if isinstance(data, dict) else data
    out: dict[str, dict[str, Any]] = {}
    if isinstance(contracts, dict):
        iterable = contracts.items()
        for key, value in iterable:
            if isinstance(value, dict):
                contract = dict(value)
                asset_id = str(contract.get("asset_id") or key)
                if asset_id:
                    contract["asset_id"] = asset_id
                    out[asset_id] = contract
    elif isinstance(contracts, list):
        for value in contracts:
            if not isinstance(value, dict):
                continue
            asset_id = str(value.get("asset_id") or "").strip()
            if asset_id:
                out[asset_id] = dict(value)
    return out


ASSET_SEMANTIC_CONTRACTS_V16_17 = load_asset_semantic_contracts_v16_17(ASSET_SEMANTIC_CONTRACT_PATH)


def _contract_list_v16_17(contract: dict[str, Any], key: str) -> list[str]:
    value = contract.get(key)
    if value is None:
        return []
    if isinstance(value, str):
        return [value]
    if isinstance(value, list):
        return [str(item) for item in value if str(item).strip()]
    return []


def asset_contract_certification_v16_17(contract: dict[str, Any]) -> str:
    certification = str(contract.get("certification") or "unknown").lower()
    certification_level = str(contract.get("certification_level") or "").lower()
    if certification_level:
        return certification_level
    if certification == "certified_seed":
        return "certified"
    if certification == "blocked_candidate":
        return "reject"
    return certification


def asset_contract_v16_17(item: dict[str, Any]) -> dict[str, Any]:
    embedded = item.get("asset_semantic_contract_v16_17")
    if isinstance(embedded, dict):
        return embedded
    asset_id = str(item.get("asset_id") or "").strip()
    if asset_id and asset_id in ASSET_SEMANTIC_CONTRACTS_V16_17:
        return ASSET_SEMANTIC_CONTRACTS_V16_17[asset_id]
    return {}


def asset_front_axis_v16_17(item: dict[str, Any], contract: dict[str, Any] | None = None) -> str:
    contract = contract or asset_contract_v16_17(item)
    return str(
        contract.get("front_axis")
        or item.get("canonical_front_axis")
        or item.get("functional_front_axis")
        or "+Y"
    )


def dining_chair_text_ok_v16_17(item: dict[str, Any]) -> tuple[bool, list[str]]:
    text = category_text(item)
    terms = semantic_terms_v16_16(text)
    compact = "".join(terms)
    reasons: list[str] = []
    if "armchair" in compact or ("arm" in terms and "chair" in terms):
        reasons.append("forbidden_text:armchair")
    if "wheelchair" in compact or ("wheel" in terms and "chair" in terms):
        reasons.append("forbidden_text:wheelchair")
    for bad in ("lounge", "sofa", "stool", "desk", "office", "gaming", "swing"):
        if bad in terms:
            reasons.append(f"forbidden_text:{bad}")
    if "table" in terms or "sidetable" in compact or "tablechair" in compact:
        reasons.append("forbidden_text:table")
    x, y, z = dims3(item)
    if not (0.32 <= min(x, y) <= 0.72 and 0.36 <= max(x, y) <= 0.98 and 0.55 <= z <= 1.25):
        reasons.append("dimension_out_of_dining_chair_range")
    if "chair" not in text:
        reasons.append("missing_chair_text")
    return len(reasons) == 0, reasons


def slot_asset_contract_ok_v16_17(
    item: dict[str, Any],
    role: str,
    room_id: str | None = None,
    slot_id: str | None = None,
    critical: bool = True,
) -> tuple[bool, list[str]]:
    if not SLOT_DRIVEN_ASSET_CONTRACT_ENABLED:
        return True, []
    role = str(role)
    if item.get("procedural_kind") or str(item.get("asset_id") or "").startswith("procedural:"):
        return True, []

    reasons: list[str] = []
    contract = asset_contract_v16_17(item)

    if role == "dining_chair":
        _, text_reasons = dining_chair_text_ok_v16_17(item)
        reasons.extend(text_reasons)

    if contract:
        certification = asset_contract_certification_v16_17(contract)
        if certification == "reject":
            reasons.append("certification:reject")
        allowed_roles = set(_contract_list_v16_17(contract, "allowed_roles"))
        primary_role = str(contract.get("primary_role") or "").strip()
        if primary_role:
            allowed_roles.add(primary_role)
        if allowed_roles and role not in allowed_roles:
            reasons.append(f"role_not_allowed:{role}")
        forbidden_roles = set(_contract_list_v16_17(contract, "forbidden_roles"))
        if role in forbidden_roles:
            reasons.append(f"forbidden_role:{role}")
        if critical and role in SLOT_CONTRACT_CRITICAL_ROLES_V16_17 and certification != "certified":
            reasons.append(f"uncertified_critical_asset:{certification or 'unknown'}")
        rooms = set(_contract_list_v16_17(contract, "room_compatibility"))
        if room_id and rooms:
            room_aliases = {str(room_id)}
            if room_id == "bath":
                room_aliases.add("bathroom")
            if room_id == "master" or room_id == "guest":
                room_aliases.add("bedroom")
            if not room_aliases.intersection(rooms):
                reasons.append(f"room_not_compatible:{room_id}")
        if role in {"dining_chair", "sofa", "television", "bed", "wardrobe", "cabinet"} and not asset_front_axis_v16_17(item, contract):
            reasons.append("missing_front_axis")
        if role == "dining_chair":
            morphology = contract.get("morphology") or {}
            if morphology.get("has_backrest") is False:
                reasons.append("missing_backrest")
            seat_height = morphology.get("seat_height_m")
            if seat_height is not None:
                try:
                    seat_height_f = float(seat_height)
                    if not 0.38 <= seat_height_f <= 0.55:
                        reasons.append("seat_height_not_dining_compatible")
                except Exception:
                    reasons.append("seat_height_invalid")
    elif critical and role in SLOT_CONTRACT_CRITICAL_ROLES_V16_17:
        reasons.append("uncertified_critical_asset:missing_contract")

    return len(reasons) == 0, sorted(set(reasons))


def synthesized_asset_contract_v16_17(item: dict[str, Any], role: str) -> dict[str, Any] | None:
    if item.get("procedural_kind"):
        return None
    if role == "desk_chair":
        role = "dining_chair"
    if role == "dining_chair":
        ok, _ = dining_chair_text_ok_v16_17(item)
        if not ok:
            return None
    elif not strict_role_category_ok(item, role):
        return None
    contract = {
        "asset_id": item.get("asset_id"),
        "primary_role": role,
        "allowed_roles": [role],
        "forbidden_roles": [],
        "dimensions_m": item.get("dimensions_m") or list(dims3(item)),
        "front_axis": asset_front_axis_v16_17(item, {}),
        "front_axis_confidence": float(item.get("front_axis_confidence", item.get("quality_overall", 0.72)) or 0.72),
        "room_compatibility": {
            "bed": ["bedroom"],
            "sofa": ["living"],
            "television": ["living"],
            "dining_table": ["dining"],
            "dining_chair": ["dining", "kitchen"],
            "armchair": ["living", "balcony"],
            "wardrobe": ["bedroom"],
            "refrigerator": ["kitchen"],
            "sink": ["kitchen", "bathroom", "bath"],
            "oven": ["kitchen"],
            "toilet": ["bathroom", "bath"],
            "shower": ["bathroom", "bath"],
        }.get(role, []),
        "certification": "certified",
        "certification_source": "strict_category_seed_v16_17",
        "certification_confidence": 0.72,
    }
    if role == "dining_chair":
        contract["forbidden_roles"] = ["armchair", "sofa", "stool", "desk_chair"]
        contract["affordances"] = ["sit", "dine"]
        contract["morphology"] = {"has_backrest": True, "seat_height_m": 0.45}
    return contract


def apply_asset_semantic_contract_overlay_v16_17(pools: dict[str, list[dict[str, Any]]]) -> dict[str, list[dict[str, Any]]]:
    if not SLOT_DRIVEN_ASSET_CONTRACT_ENABLED:
        return filter_blender_safe_asset_pools_v16_13b(pools, fallback_enabled=False)[0]
    out: dict[str, list[dict[str, Any]]] = {}
    for role, items in pools.items():
        patched: list[dict[str, Any]] = []
        for item in items:
            clone = dict(item)
            asset_id = str(clone.get("asset_id") or "")
            if asset_id in ASSET_SEMANTIC_CONTRACTS_V16_17:
                clone["asset_semantic_contract_v16_17"] = ASSET_SEMANTIC_CONTRACTS_V16_17[asset_id]
            elif role in SLOT_CONTRACT_CRITICAL_ROLES_V16_17:
                synthesized = synthesized_asset_contract_v16_17(clone, str(role))
                if synthesized:
                    clone["asset_semantic_contract_v16_17"] = synthesized
            patched.append(clone)
        out[str(role)] = patched
    filtered, report = filter_blender_safe_asset_pools_v16_13b(out, fallback_enabled=False)
    ASSET_POOL_FILTER_REPORT["final_admission_after_injection"] = report
    return filtered


def real_dining_chair_candidates_v16_17(pools: dict[str, list[dict[str, Any]]]) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    seen: set[str] = set()
    for item in pools.get("dining_chair", []):
        aid = str(item.get("asset_id") or id(item))
        if aid in seen:
            continue
        seen.add(aid)
        ok, _ = slot_asset_contract_ok_v16_17(item, "dining_chair", room_id="dining", slot_id="dining_chair", critical=True)
        if ok:
            out.append(item)
    return out


def _append_unique(values: list[str], value: str) -> None:
    if value not in values:
        values.append(value)


def procedural_slot_contract_reasons_v16_17(entity: dict[str, Any], role: str) -> list[str]:
    if role != "dining_chair":
        return []
    if not dining_chair_is_dining_context_v16_21(entity):
        return []
    kind = str(entity.get("procedural_kind") or "").strip()
    if kind in DINING_CHAIR_ALLOWED_PROCEDURAL_KINDS_V16_17:
        return []
    if str(entity.get("asset_id") or "").startswith("procedural_fallback:dining_chair:"):
        return []
    return [f"wrong_procedural_fallback_kind:{kind or 'missing'}"]


def dining_chair_is_dining_context_v16_21(entity: dict[str, Any]) -> bool:
    room_id = str(entity.get("room_id") or "")
    slot_id = str(entity.get("layout_slot_id") or "")
    layout_relation = str(entity.get("layout_relation") or "")
    if room_id != "dining" and "dining_chair" not in slot_id and "dining_table" not in layout_relation:
        return False
    return True


def compute_slot_driven_asset_contract_report_v16_17(manifest: dict[str, Any]) -> dict[str, Any]:
    critical_slots_total = 0
    critical_slots_certified_real = 0
    critical_slots_procedural_fallback = 0
    critical_slot_failures: list[str] = []
    forbidden_role_violations: list[dict[str, Any]] = []
    uncertified_critical_assets: list[dict[str, Any]] = []
    missing_front_axis: list[dict[str, Any]] = []
    group_reports: list[dict[str, Any]] = []
    critical_asset_rejections: list[dict[str, Any]] = []

    entities = list(manifest.get("entities") or [])
    for entity in entities:
        role = str(entity.get("role") or "")
        if role not in (SLOT_CONTRACT_CRITICAL_ROLES_V16_17 | CRITICAL_REAL_ASSET_ROLES_V16_15):
            continue
        if role == "dining_chair" and not dining_chair_is_dining_context_v16_21(entity):
            continue
        if role in OPTIONAL_REAL_ASSET_ROLES_V16_82:
            continue
        critical_slots_total += 1
        entity_id = str(entity.get("entity_id") or "")
        room_id = str(entity.get("room_id") or "")
        slot_id = str(entity.get("layout_slot_id") or "")
        is_procedural = entity_is_procedural_or_placeholder_v16_15(entity)
        if is_procedural:
            critical_slots_procedural_fallback += 1
            procedural_reasons = procedural_slot_contract_reasons_v16_17(entity, role)
            procedural_reasons.extend(asset_admission_reasons_v17(entity, entity.get("asset_pool_key"), role))
            if procedural_reasons:
                critical_asset_rejections.append({"entity_id": entity_id, "role": role, "reasons": procedural_reasons})
                forbidden_role_violations.append({
                    "entity_id": entity_id,
                    "role": role,
                    "room_id": room_id,
                    "slot_id": slot_id,
                    "asset_id": entity.get("asset_id"),
                    "category": entity.get("category"),
                    "reasons": procedural_reasons,
                })
                _append_unique(critical_slot_failures, "critical slot uses forbidden role")
            if role == "dining_chair":
                dot = entity.get("orientation_dot_to_target")
                if dot is not None and float(dot) < 0.72:
                    _append_unique(critical_slot_failures, "dining chair front does not face dining table")
            continue

        ok, reasons = slot_asset_contract_ok_v16_17(entity, role, room_id=room_id, slot_id=slot_id, critical=True)
        reasons = sorted(set(reasons + asset_admission_reasons_v17(entity, entity.get("asset_pool_key"), role)))
        ok = ok and not reasons
        if not ok:
            critical_asset_rejections.append({"entity_id": entity_id, "role": role, "reasons": reasons})
            _append_unique(critical_slot_failures, f"critical {role} slot failed contract or admission")
        contract = asset_contract_v16_17(entity)
        if asset_contract_certification_v16_17(contract) == "certified":
            critical_slots_certified_real += 1
        else:
            uncertified_critical_assets.append({
                "entity_id": entity_id,
                "role": role,
                "room_id": room_id,
                "asset_id": entity.get("asset_id"),
                "certification": contract.get("certification", "missing_contract"),
                "certification_level": contract.get("certification_level"),
            })
        if any(reason.startswith("missing_front_axis") for reason in reasons):
            missing_front_axis.append({"entity_id": entity_id, "role": role, "asset_id": entity.get("asset_id")})
            _append_unique(critical_slot_failures, "critical slot with facing relation lacks front_axis")
        if any(reason.startswith("forbidden_text") or reason.startswith("forbidden_role") or reason.startswith("role_not_allowed") for reason in reasons):
            forbidden_role_violations.append({
                "entity_id": entity_id,
                "role": role,
                "room_id": room_id,
                "slot_id": slot_id,
                "asset_id": entity.get("asset_id"),
                "category": entity.get("category"),
                "reasons": reasons,
            })
            _append_unique(critical_slot_failures, "critical slot uses forbidden role")
        if role == "dining_chair":
            dot = entity.get("orientation_dot_to_target")
            if dot is not None and float(dot) < 0.72:
                _append_unique(critical_slot_failures, "dining chair front does not face dining table")
        if not ok and role == "dining_chair" and "critical slot uses forbidden role" not in critical_slot_failures:
            _append_unique(critical_slot_failures, "critical dining chair slot failed contract")

    plan_rooms = {str(room.get("room_id")) for room in (manifest.get("floor_plan") or {}).get("rooms", []) if isinstance(room, dict)}
    for room_id, required_roles in {
        "master": {"bed", "wardrobe", "desk", "television"},
        "guest": {"bed", "wardrobe", "desk", "dining_chair", "cabinet"},
        "living": {"sofa", "television"},
        "dining": {"dining_table", "dining_chair"},
        "kitchen": {"refrigerator", "sink", "oven", "cabinet"},
        "bath": {"sink", "toilet", "shower"},
    }.items():
        if room_id not in plan_rooms:
            continue
        required_roles = required_roles - OPTIONAL_REAL_ASSET_ROLES_V16_82
        room_entities = [entity for entity in entities if entity.get("room_id") == room_id]
        present = {str(entity.get("role") or "") for entity in room_entities}
        missing = sorted(required_roles - present)
        group_reports.append({
            "room_id": room_id,
            "required_roles": sorted(required_roles),
            "present_roles": sorted(present),
            "missing_required_roles": missing,
            "passed": len(missing) == 0,
        })
        if missing and SLOT_DRIVEN_ASSET_CONTRACT_ENABLED:
            _append_unique(critical_slot_failures, f"{room_id} group missing required roles:{','.join(missing)}")

    task_required = ((manifest.get("task_contract_v16") or {}).get("AssetRequirements") or {}).get("required_roles") or []
    coverage_required = (manifest.get("real_asset_coverage_requirements_v16_15") or {}).get("required_roles") or []
    required_tableware = sorted({
        TABLEWARE_ALIAS_KIND_BY_POOL_V16_98.get(str(role), str(role))
        for role in [*task_required, *coverage_required]
        if str(role) not in OPTIONAL_REAL_ASSET_ROLES_V16_82
        and (str(role) in TABLEWARE_ALIAS_KIND_BY_POOL_V16_98 or str(role) in {"plate", "bowl", "mug"})
    })
    required_tableware = ["cup" if kind == "mug" else kind for kind in required_tableware]
    tableware_entities = [entity for entity in entities if str(entity.get("role")) in {"cup", "plate", "bowl", "mug"}]
    for entity in tableware_entities:
        reasons = asset_admission_reasons_v17(entity, entity.get("asset_pool_key") or entity.get("replaces_procedural_kind"), "cup")
        if reasons:
            critical_asset_rejections.append({"entity_id": entity.get("entity_id"), "role": "cup", "reasons": reasons})
            _append_unique(critical_slot_failures, "tableware entity failed requested semantic subtype or admission")
    for kind in required_tableware:
        if not any(
            (tableware_kind_for_asset_v17(entity) == kind or (
                PROCEDURAL_ALGORITHM_ONLY and TABLEWARE_ALIAS_KIND_BY_POOL_V16_98.get(str(entity.get("procedural_kind"))) == kind
            )) and not asset_admission_reasons_v17(entity, None, "cup")
            for entity in tableware_entities
        ):
            _append_unique(critical_slot_failures, f"required tableware subtype missing:{kind}")

    passed = not forbidden_role_violations and not missing_front_axis and not critical_slot_failures
    return {
        "schema": "robohousegen.slot_driven_asset_contract_report.v16_17",
        "chain_version": CHAIN_VERSION,
        "enabled": SLOT_DRIVEN_ASSET_CONTRACT_ENABLED,
        "critical_slots_total": critical_slots_total,
        "critical_slots_certified_real": critical_slots_certified_real,
        "critical_slots_procedural_fallback": critical_slots_procedural_fallback,
        "critical_slot_failures": critical_slot_failures,
        "critical_asset_rejections": critical_asset_rejections,
        "required_tableware_subtypes": required_tableware,
        "forbidden_role_violations": forbidden_role_violations,
        "uncertified_critical_assets": uncertified_critical_assets,
        "missing_front_axis": missing_front_axis,
        "group_reports": group_reports,
        "group_selection_reports": group_reports,
        "layout_retry_count": 0,
        "passed": passed,
    }


def procedural_fallback_asset_item(role: str, dims: tuple[float, float, float], index: int) -> dict[str, Any]:
    label = role.replace("_", " ")
    return {
        "role": role,
        "asset_id": f"procedural_fallback:{role}:{index:02d}",
        "asset_sha256": hashlib.sha256(f"procedural_fallback:{role}:{index}:{dims}".encode("utf-8")).hexdigest(),
        "source": "procedural_asset_pool_fallback",
        "category": label,
        "quality_overall": round(0.70 - index * 0.03, 3),
        "canonical_path": "",
        "suffix": ".procedural",
        "dimensions_m": [float(dims[0]), float(dims[1]), float(dims[2])],
        "canonical_transform": [1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1],
        "canonical_front_axis": "+Y",
        "procedural_kind": f"fallback_asset_pool_{role}",
    }


def procedural_fallback_asset_pools() -> dict[str, list[dict[str, Any]]]:
    pools: dict[str, list[dict[str, Any]]] = {}
    role_names = sorted(set(base.mod.ROLE_CFG) | set(PROCEDURAL_FALLBACK_ASSET_DIMS))
    for role in role_names:
        dims_list = PROCEDURAL_FALLBACK_ASSET_DIMS.get(role, [(0.60, 0.60, 0.80)])
        pools[role] = [
            procedural_fallback_asset_item(role, tuple(float(v) for v in dims), index)
            for index, dims in enumerate(dims_list)
        ]
    return pools


def assets_table_text_blob_v16_14(record: dict[str, Any], row: sqlite3.Row) -> str:
    values: list[str] = []
    for key in ["asset_id", "display_name", "description", "category", "source", "normalized_category", "tags", "synonyms", "affordances"]:
        value = record.get(key)
        if isinstance(value, list):
            values.extend(str(item) for item in value)
        elif value is not None:
            values.append(str(value))
    for key in ["asset_id", "asset_kind", "normalized_category", "source", "quality_tier"]:
        try:
            value = row[key]
        except Exception:
            value = None
        if value is not None:
            values.append(str(value))
    return " ".join(values).lower()


def assets_table_negative_term_present_v16_101(text: str, term: str) -> bool:
    """Match negative role terms as words/phrases, not arbitrary substrings.

    Provider names and asset paths frequently contain short semantic-looking
    fragments (for example ``ArtVIP`` contains ``tv``).  Substring matching
    turns those metadata fragments into false role exclusions.
    """
    normalized_text = re.sub(r"[^a-z0-9]+", " ", str(text or "").casefold()).strip()
    normalized_term = re.sub(r"[^a-z0-9]+", " ", str(term or "").casefold()).strip()
    if not normalized_text or not normalized_term:
        return False
    return f" {normalized_term} " in f" {normalized_text} "


def assets_table_role_query_terms_v16_15(role: str, cfg: dict[str, Any]) -> list[str]:
    terms: list[str] = []
    for item in cfg.get("cats", []) or []:
        value = str(item).strip().lower()
        if value and value not in terms:
            terms.append(value)
    for item in ROLE_QUERY_ALIASES_V16_15.get(str(role), []):
        value = str(item).strip().lower()
        if value and value not in terms:
            terms.append(value)
    return terms


def assets_table_dims_v16_14(record: dict[str, Any], row: sqlite3.Row) -> list[float] | None:
    raw = record.get("dimensions_m") or record.get("native_bbox_m") or record.get("bbox_m")
    if raw is None:
        try:
            raw = json.loads(row["dimensions_json"] or "null")
        except Exception:
            raw = None
    if isinstance(raw, dict):
        raw = [raw.get("x") or raw.get("width"), raw.get("y") or raw.get("depth"), raw.get("z") or raw.get("height")]
    if not (isinstance(raw, list) and len(raw) >= 3):
        return None
    try:
        dims_out = [round(float(raw[0]), 5), round(float(raw[1]), 5), round(float(raw[2]), 5)]
    except Exception:
        return None
    if any((not math.isfinite(value)) or value <= 0 for value in dims_out):
        return None
    return dims_out


def refine_assets_table_dimensions_for_role_v16_90(
    role: str,
    record: dict[str, Any],
    row: sqlite3.Row,
    dims: list[float],
) -> tuple[list[float], str]:
    """Normalize low-confidence index dimensions into placement dimensions.

    Some COLD HSSD wall mirrors are indexed with a placeholder cube
    ([0.5, 0.5, 0.5]) even though the source name carries the real product
    dimensions, e.g. "700x550mm Mirror".  The generator needs a layout
    footprint, not a database mutation, so we derive a runtime overlay
    width/depth/height for wall-mounted placement and keep provenance in the
    candidate record.
    """

    source = "asset_index_dimensions"
    out = [round(float(value), 5) for value in dims[:3]]
    if str(role) != "mirror":
        text = assets_table_text_blob_v16_14(record, row)
        placeholder_cube = max(out) - min(out) < 1e-4 and 0.45 <= out[0] <= 0.55
        if str(role) == "cup" and placeholder_cube:
            cup_kind = cup_tableware_kind_from_terms_v16_93(semantic_terms_v16_16(text.replace("tableware", "dishware")))
            if cup_kind == "plate":
                return [0.24, 0.24, 0.035], "semantic_tabletop_plate_default"
            if cup_kind == "bowl":
                return [0.16, 0.16, 0.08], "semantic_tabletop_bowl_default"
            if cup_kind == "cup":
                return [0.12, 0.10, 0.12], "semantic_tabletop_cup_default"
        if str(role) == "bathtub" and placeholder_cube:
            bathtub_dims = bathtub_runtime_dimensions_from_text_v16_96(text)
            if bathtub_dims is not None:
                return bathtub_dims
        return out, source
    text = assets_table_text_blob_v16_14(record, row)
    match = re.search(r"\b(\d{3,4})\s*x\s*(\d{3,4})\s*mm\b", text)
    if not match:
        return out, source
    a = float(match.group(1)) / 1000.0
    b = float(match.group(2)) / 1000.0
    width = round(min(a, b), 5)
    height = round(max(a, b), 5)
    depth = 0.04
    if len(out) >= 3:
        positive_thin_axes = [value for value in out if 0.004 <= value <= 0.08]
        if positive_thin_axes:
            depth = max(0.01, min(0.08, min(positive_thin_axes)))
    return [width, round(depth, 5), height], "parsed_mirror_mm_token"


def assets_table_runtime_overlay_for_role_v16_90(
    role: str,
    row: sqlite3.Row,
    record: dict[str, Any],
    dims: list[float],
    dimension_source: str,
) -> dict[str, Any]:
    overlay: dict[str, Any] = {
        "asset_index_admission_status": row["admission_status"],
        "dimension_source_v16_90": dimension_source,
    }
    if str(row["admission_status"]) != "ACTIVE":
        overlay["admission_status"] = "ACTIVE_RUNTIME_OVERLAY"
        overlay["runtime_asset_status_v16_90"] = "source_asset_admitted_by_generation_overlay"
    if str(role) == "mirror":
        overlay.setdefault("canonical_front_axis", "+Y")
        overlay["placement_tags"] = sorted(
            set(list(record.get("placement_tags") or []) + ["wall_mounted", "mirror"])
        )
        overlay["support_relation"] = "on_wall"
        overlay["thin_axis_m"] = min(float(value) for value in dims[:3])
    if str(role) == "cup":
        overlay["placement_tags"] = sorted(
            set(list(record.get("placement_tags") or []) + ["tabletop", "graspable", "small_object"])
        )
        overlay["support_relation"] = "on_top"
    return overlay


def assets_table_candidate_sort_key_v16_94(item: dict[str, Any]) -> tuple[Any, ...]:
    status = str(item.get("asset_index_admission_status") or item.get("admission_status") or "").upper()
    source = str(item.get("source") or "").casefold()
    source_rank = 50
    if "hssd" in source:
        source_rank = 0
    elif "google" in source or "gso" in source or "ycb" in source:
        source_rank = 1
    elif "replicacad" in source:
        source_rank = 2
    elif "interioragent" in source:
        source_rank = 3
    elif "molmo" in source:
        source_rank = 4
    status_rank = 0 if status == "ACTIVE" else 1
    try:
        quality_rank = -float(item.get("quality_overall") or 0.0)
    except (TypeError, ValueError):
        quality_rank = 0.0
    return (
        status_rank,
        source_rank,
        quality_rank,
        str(item.get("asset_id") or item.get("canonical_path") or ""),
    )


def assets_table_root_v16_14(index_path: Path) -> Path:
    override = os.environ.get("RHG_ASSET_ROOT", "").strip()
    if override:
        return Path(override)
    library_root = asset_library_root()
    if index_path.absolute() == library_root / "registry/asset_index.sqlite3":
        return library_root / "models/robohousegen"
    for parent in index_path.resolve().parents:
        if parent.name == "assets":
            return parent
    return index_path.resolve().parent


def remap_legacy_absolute_asset_path_v16_15(path: Path, asset_root: Path) -> list[Path]:
    """Map stale absolute asset paths from indexed machines onto RHG_ASSET_ROOT."""
    candidates: list[Path] = []
    if not path.is_absolute():
        return candidates
    text = path.as_posix()
    markers = (
        "assets/",
        "/assets/",
    )
    for marker in markers:
        if marker not in text:
            continue
        tail = text.split(marker, 1)[1]
        if tail:
            candidates.append(asset_root / tail)
    # Older source records may point at a different asset-library mount.
    parts = path.parts
    for idx, part in enumerate(parts):
        if part == "assets" and idx + 1 < len(parts):
            candidates.append(asset_root.joinpath(*parts[idx + 1:]))
            break
    out: list[Path] = []
    seen: set[str] = set()
    for candidate in candidates:
        key = candidate.as_posix()
        if key not in seen:
            seen.add(key)
            out.append(candidate)
    return out


def resolve_assets_table_canonical_path_v16_14(index_path: Path, record: dict[str, Any]) -> Path | None:
    suffixes = {".glb", ".gltf", ".usd", ".usda", ".usdc"}
    rels: list[Path] = []
    runtime = record.get("runtime_compatibility") or {}
    for raw_path in (record.get("usd_path"), record.get("canonical_path"), record.get("local_path"), runtime.get("canonical_usd_path")):
        if raw_path:
            candidate = Path(str(raw_path))
            if candidate.suffix.lower() in suffixes:
                rels.append(candidate)
    for file_info in record.get("files") or []:
        if not isinstance(file_info, dict):
            continue
        rel = file_info.get("relative_path") or file_info.get("path")
        if not rel:
            continue
        path = Path(str(rel))
        if path.suffix.lower() in suffixes:
            rels.append(path)
    asset_root = assets_table_root_v16_14(index_path)
    asset_id = str(record.get("asset_id") or "")
    provider = asset_id.split(":", 1)[0].lower() if ":" in asset_id else ""
    name = asset_id.split(":", 1)[1] if ":" in asset_id else asset_id
    provider_aliases = [provider]
    if provider == "gso":
        provider_aliases.extend(["GSO-fuel", "gso"])
    candidate_roots = []
    for alias in provider_aliases:
        if not alias:
            continue
        candidate_roots.extend([
            asset_root / "high_quality" / alias / name,
            asset_root / alias / name,
            asset_root / "converted" / alias / name,
        ])
    candidate_roots.extend([asset_root, index_path.parent, index_path.parent.parent])
    seen_roots: set[str] = set()
    unique_roots: list[Path] = []
    for root in candidate_roots:
        key = str(root)
        if key not in seen_roots:
            seen_roots.add(key)
            unique_roots.append(root)
    for rel in rels:
        candidates = remap_legacy_absolute_asset_path_v16_15(rel, asset_root)
        candidates.extend([rel] if rel.is_absolute() else [root / rel for root in unique_roots])
        for candidate in candidates:
            try:
                if candidate.is_file():
                    return candidate
            except OSError:
                continue
    return None


def load_asset_pools_from_assets_table_v16_14(
    index_path: Path,
    *,
    admission_statuses: tuple[str, ...] = ("ACTIVE",),
    roles: tuple[str, ...] | None = None,
) -> dict[str, list[dict[str, Any]]]:
    global ASSETS_TABLE_POOL_DIAGNOSTICS
    conn = open_asset_index_readonly_v17(index_path)
    conn.row_factory = sqlite3.Row
    statuses = tuple(str(status).strip().upper() for status in admission_statuses if str(status).strip())
    statuses = statuses or ("ACTIVE",)
    placeholders = ",".join("?" for _ in statuses)
    # The v1.1 index uses ROOM for some valid, individually addressable ArtVIP
    # furniture assets.  Filtering only OBJECT silently removes those assets
    # before role mapping (for example beds and wardrobes).  Keep the allowed
    # kinds explicit so scene/lighting/material records are not admitted by
    # accident, while preserving the source kind in diagnostics and candidates.
    role_asset_kinds = ("OBJECT", "ROOM")
    kind_placeholders = ",".join("?" for _ in role_asset_kinds)
    try:
        rows = conn.execute(
            "select asset_id, asset_kind, normalized_category, source, admission_status, dimensions_json, "
            "dimension_confidence, quality_tier, record_json from assets "
            f"where admission_status in ({placeholders}) and asset_kind in ({kind_placeholders})",
            (*statuses, *role_asset_kinds),
        ).fetchall()
    finally:
        conn.close()
    parsed_all: list[tuple[sqlite3.Row, dict[str, Any], list[float] | None, Path | None, str, str | None]] = []
    for row in rows:
        failure_reason: str | None = None
        try:
            record = json.loads(row["record_json"] or "{}")
        except Exception:
            record = {}
            failure_reason = "record_json_parse_failed"
        blob = assets_table_text_blob_v16_14(record, row)
        dims_item = assets_table_dims_v16_14(record, row) if record else None
        if not dims_item and failure_reason is None:
            failure_reason = "missing_or_invalid_dimensions"
        path = resolve_assets_table_canonical_path_v16_14(index_path, record) if record else None
        if not path and failure_reason is None:
            failure_reason = "canonical_path_unresolved"
        parsed_all.append((row, record, dims_item, path, blob, failure_reason))
        if failure_reason:
            continue
    pools: dict[str, list[dict[str, Any]]] = {}
    diagnostics_roles: dict[str, Any] = {}
    role_names = tuple(roles) if roles is not None else tuple(base.mod.ROLE_CFG)
    for role in role_names:
        cfg = base.mod.ROLE_CFG.get(role)
        if not cfg:
            pools[str(role)] = []
            diagnostics_roles[str(role)] = {
                "empty_reason": "role_not_in_role_cfg",
                "role_pool_count_before_filter": 0,
                "final_pool_count_after_filter": None,
            }
            continue
        cats = assets_table_role_query_terms_v16_15(str(role), cfg)
        neg = [str(item).lower() for item in cfg.get("neg", [])]
        pool: list[dict[str, Any]] = []
        query_term_matched_count = 0
        negative_filtered_count = 0
        dimension_or_path_failed_count = 0
        role_mapping_filtered_count = 0
        status_filtered_count = 0
        for row, record, dims_item, path, blob, failure_reason in parsed_all:
            category = str(record.get("category") or row["normalized_category"] or "").lower()
            if not any(cat in category or cat in blob for cat in cats):
                continue
            query_term_matched_count += 1
            if any(assets_table_negative_term_present_v16_101(blob, item) for item in neg):
                negative_filtered_count += 1
                continue
            if failure_reason or dims_item is None or path is None:
                dimension_or_path_failed_count += 1
                continue
            if row["admission_status"] != "ACTIVE" and str(role) not in ASSET_INDEX_COLD_SUPPLEMENT_ROLES_V16_90:
                status_filtered_count += 1
                continue
            dims_item, dimension_source = refine_assets_table_dimensions_for_role_v16_90(
                str(role),
                record,
                row,
                dims_item,
            )
            area = float(dims_item[0]) * float(dims_item[1])
            if not (float(cfg["min_area"]) <= area <= float(cfg["max_area"]) and float(cfg["min_h"]) <= float(dims_item[2]) <= float(cfg["max_h"])):
                role_mapping_filtered_count += 1
                continue
            confidence = row["dimension_confidence"] if row["dimension_confidence"] is not None else 0.75
            item = {
                "role": role,
                "asset_id": row["asset_id"],
                "asset_index_kind": row["asset_kind"],
                "asset_sha256": str(record.get("content_hash") or row["asset_id"]),
                "source": row["source"] or record.get("source") or "assets_table",
                "category": record.get("category") or row["normalized_category"],
                "normalized_category": row["normalized_category"],
                "display_name": record.get("display_name"),
                "tags": list(record.get("tags") or []) if isinstance(record.get("tags"), list) else [],
                "quality_overall": float(confidence),
                "quality_tier": row["quality_tier"],
                "canonical_path": str(path),
                "suffix": path.suffix.lower(),
                "dimensions_m": dims_item,
                "canonical_transform": record.get("canonical_transform") if isinstance(record.get("canonical_transform"), list) else [1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1],
                "canonical_front_axis": record.get("functional_front_axis") or record.get("front_axis") or record.get("canonical_front_axis") or "+Y",
                "assets_table_index_v16_14": str(index_path),
            }
            item.update(
                assets_table_runtime_overlay_for_role_v16_90(
                    str(role),
                    row,
                    record,
                    dims_item,
                    dimension_source,
                )
            )
            if not strict_role_category_ok(item, str(role)):
                role_mapping_filtered_count += 1
                continue
            pool.append(item)
        pool_count_before_limit = len(pool)
        limit = max(0, int(cfg.get("limit", 50)))
        pool = sorted(pool, key=assets_table_candidate_sort_key_v16_94)[:limit] if limit else []
        pools[role] = pool
        if query_term_matched_count == 0:
            empty_reason = "no_assets_matched_query"
        elif not pool:
            empty_reason = "role_mapping_or_dimension_filtered_all"
        else:
            empty_reason = None
        diagnostics_roles[str(role)] = {
            "query_terms": cats,
            "query_term_matched_count": query_term_matched_count,
            "negative_filtered_count": negative_filtered_count,
            "admission_status_filtered_count": status_filtered_count,
            "dimension_or_path_failed_count": dimension_or_path_failed_count,
            "role_mapping_filtered_count": role_mapping_filtered_count,
            "role_pool_count_before_limit": pool_count_before_limit,
            "role_limit_applied_count": max(0, pool_count_before_limit - len(pool)),
            "role_pool_count_before_filter": len(pool),
            "material_filter_removed_count": 0,
            "final_pool_count_after_filter": None,
            "empty_reason": empty_reason,
            "sample_asset_ids_before_filter": [str(item.get("asset_id") or "") for item in pool[:5]],
        }
    ASSETS_TABLE_POOL_DIAGNOSTICS = {
        "schema": "robohousegen.assets_table_pool_diagnostics.v17",
        "enabled": True,
        "index_path": str(index_path),
        "role_asset_kinds": list(role_asset_kinds),
        "admission_statuses": list(statuses),
        "object_row_count": len(rows),
        "asset_kind_counts": dict(
            Counter(str(row["asset_kind"] or "") for row in rows)
        ),
        "resolved_candidate_row_count": sum(1 for *_rest, failure_reason in parsed_all if not failure_reason),
        "roles": diagnostics_roles,
    }
    return pools


def functional_overlap_pair_allowed_v16_14(a: dict[str, Any], bb: dict[str, Any]) -> bool:
    role_set = {str(a.get("role", "")), str(bb.get("role", ""))}
    if role_set == {"oven", "range_hood"}:
        return True
    ak = (a.get("item") or {}).get("procedural_kind") or (a.get("item") or {}).get("replaces_procedural_kind") or (a.get("item") or {}).get("layout_slot_id")
    bk = (bb.get("item") or {}).get("procedural_kind") or (bb.get("item") or {}).get("replaces_procedural_kind") or (bb.get("item") or {}).get("layout_slot_id")
    key_set = {str(ak), str(bk)}
    if "kitchen_upper_cabinet" in key_set and role_set & {"sink", "oven", "range_hood"}:
        return True
    if "kitchen_upper_cabinet" in key_set and key_set & {"kitchen_counter", "kitchen_sink", "cooktop", "range_hood", "kitchen_cooktop", "kitchen_range_hood"}:
        return True
    return key_set == {"range_hood", "cooktop"} or key_set == {"kitchen_range_hood", "kitchen_cooktop"}


POOL_KEY_FALLBACK_ROLE_V16_13B = {
    "upright_refrigerator": "refrigerator",
    "dining_table_real": "dining_table",
    "bath_sink": "sink",
    "media_console": "cabinet",
    "living_media_console": "cabinet",
    "kitchen_counter": "cabinet",
    "kitchen_sink": "sink",
    "kitchen_cooktop": "oven",
    "kitchen_range_hood": "range_hood",
    "bathroom_fixture_bundle": "sink",
}


def fallback_role_for_pool_key_v16_13b(pool_key: str) -> str:
    key = str(pool_key)
    if key in POOL_KEY_FALLBACK_ROLE_V16_13B:
        return POOL_KEY_FALLBACK_ROLE_V16_13B[key]
    if key.endswith("_real"):
        key = key[:-5]
    if key.startswith("bath_"):
        key = key[5:]
    if key.startswith("living_"):
        key = key[7:]
    if key.startswith("kitchen_"):
        key = key[8:]
    return POOL_KEY_FALLBACK_ROLE_V16_13B.get(key, key)


def asset_failed_visual_material_gate_v16_58(item: dict[str, Any], path_text: str) -> bool:
    if str(item.get("selection_bucket") or "") in {
        "blocked_material_import_loss",
        "blocked_dark_preview_material",
    }:
        return True
    if str(item.get("material_import_gate_v16_58") or "").lower() in {"blocked", "failed", "reject"}:
        return True
    try:
        if int(item.get("probe_empty_node_material_count") or 0) > 0 and int(item.get("probe_texture_node_count") or 0) == 0:
            return True
    except (TypeError, ValueError):
        pass
    if any(token in path_text for token in KNOWN_MATERIAL_IMPORT_LOSS_ASSET_TOKENS_V16_58):
        return True
    if any(token in path_text for token in KNOWN_DARK_PREVIEW_ASSET_TOKENS_V16_58):
        return True
    return False


def hssd_glb_pool_item_v16_95(item: dict[str, Any], path_text: str | None = None) -> bool:
    suffix = str(item.get("suffix") or "").lower()
    text = path_text if path_text is not None else " ".join(
        str(item.get(key) or "")
        for key in ("asset_id", "source", "category", "canonical_path", "runtime_path", "path", "selection_bucket")
    ).lower()
    if not suffix:
        for ext in (".glb", ".gltf", ".usdc", ".usda", ".usd"):
            if ext in text:
                suffix = ext
                break
    is_hssd = "hssd:" in text or "hssd-hab" in text or "source': 'hssd" in text
    return suffix == ".glb" and is_hssd


def asset_is_blender_safe_v16_13b(item: dict[str, Any]) -> bool:
    """Return whether an asset can enter the Blender render path.

    The 4090-5 HSSD GLB subset currently keeps KHR_texture_basisu compressed
    textures after runtime repair. Blender 4.3's bundled importer rejects those
    files, so keeping them in the pool creates empty renders. USD/USDC/ArtVIP
    assets remain eligible.
    """
    suffix = str(item.get("suffix") or "").lower()
    path_text = " ".join(
        str(item.get(key) or "")
        for key in ("asset_id", "source", "category", "canonical_path", "runtime_path", "path", "selection_bucket")
    ).lower()
    if BLENDER_SAFE_ASSET_FILTER_ENABLED and any(token in path_text for token in KNOWN_BLENDER_CRASH_ASSET_TOKENS_V16_21P):
        return False
    if BLENDER_SAFE_ASSET_FILTER_ENABLED and asset_failed_visual_material_gate_v16_58(item, path_text):
        return False
    if not suffix:
        for ext in (".usdc", ".usda", ".usd", ".glb"):
            if ext in path_text:
                suffix = ext
                break
    is_hssd = "hssd:" in path_text or "hssd-hab" in path_text or "source': 'hssd" in path_text
    if source_probed_safe_hssd_glb_v16_85(item, path_text):
        return True
    if (
        BLENDER_SAFE_ASSET_FILTER_ENABLED
        and suffix == ".glb"
        and is_hssd
        and not is_basisu_stripped_rescue_asset_v16_30c(item)
    ):
        if ALLOW_HSSD_GLB_SOURCE_PROBE_V16_95:
            item["hssd_glb_safety_override_v16_95"] = "source_probe_mode"
            return True
        return False
    return True


def source_probed_safe_hssd_glb_v16_85(item: dict[str, Any], path_text: str) -> bool:
    for token, reason in KNOWN_SOURCE_PROBED_SAFE_HSSD_GLB_ASSET_TOKENS_V16_85.items():
        if token in path_text:
            item["hssd_glb_safety_override_v16_85"] = reason
            return True
    return False


def manual_real_asset_item_v16_15(
    *,
    role: str,
    asset_id: str,
    path: Path,
    dims: tuple[float, float, float],
    category: str,
    source: str,
) -> dict[str, Any]:
    asset_sha256_source = "path_sha256_missing_file"
    asset_sha256 = hashlib.sha256(path.as_posix().encode("utf-8")).hexdigest()
    if path.exists() and path.is_file():
        digest = hashlib.sha256()
        with path.open("rb") as handle:
            for chunk in iter(lambda: handle.read(1024 * 1024), b""):
                digest.update(chunk)
        asset_sha256 = digest.hexdigest()
        asset_sha256_source = "file_content_sha256"
    return {
        "role": role,
        "asset_id": asset_id,
        "asset_sha256": asset_sha256,
        "asset_sha256_source_v16_21p": asset_sha256_source,
        "source": source,
        "category": category,
        "quality_overall": 0.82,
        "quality_tier": "manual_v16_15",
        "canonical_path": str(path),
        "suffix": path.suffix.lower(),
        "dimensions_m": [round(float(dims[0]), 5), round(float(dims[1]), 5), round(float(dims[2]), 5)],
        "canonical_transform": [1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1],
        "canonical_front_axis": "+Y",
        "real_asset_coverage_supplement_v16_15": "filesystem_semantic_path",
    }


SOFT_FURNISHING_SLOT_ROLE_PRIORITY_V16_78 = (
    ("rug", ("rug", "carpet", "area_rug")),
    ("lamp", ("table_lamp", "desk_lamp", "floor_lamp", "lamp", "light", "lighting")),
    ("book", ("book", "notebook", "magazine")),
    ("cup", ("cup", "mug", "bowl", "plate", "tray", "fruit", "food", "tableware")),
    ("plant", ("plant", "potted_plant")),
    ("vase", ("vase", "flower", "flowerpot", "decoration", "decor")),
    ("pillow", ("pillow", "cushion")),
)


def _soft_furnishing_empty_pool_report_v16_78(*, reason: str) -> dict[str, Any]:
    return {
        "schema": "robohousegen.soft_furnishing_pool_overlay.v16_78",
        "enabled": False,
        "overlay_path": str(SOFT_FURNISHING_OVERLAY_PATH) if SOFT_FURNISHING_OVERLAY_PATH else None,
        "candidate_mode": None,
        "inserted_count": 0,
        "deduplicated_count": 0,
        "skipped_count": 0,
        "inserted_by_pool_key": {},
        "skipped_by_reason": {reason: 1} if reason else {},
    }


def load_soft_furnishing_overlay_v16_78(path: Path | None) -> dict[str, Any]:
    if path is None:
        return {}
    try:
        if not path.exists():
            return {}
        raw = json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return {}
    return raw if isinstance(raw, dict) else {}


def soft_furnishing_role_for_candidate_v16_78(candidate: dict[str, Any], module: str) -> str | None:
    slots = candidate.get("functional_slots") or candidate.get("target_slots") or []
    slot_text = " ".join(str(slot) for slot in slots if slot is not None)
    candidate_text = " ".join(
        str(value)
        for value in (
            candidate.get("canonical_role", ""),
            candidate.get("fine_type", ""),
            candidate.get("raw_label", ""),
            slot_text,
            candidate.get("asset_id", ""),
        )
    ).lower()
    for role, tokens in SOFT_FURNISHING_SLOT_ROLE_PRIORITY_V16_78:
        if any(token in candidate_text for token in tokens):
            return role
    module_text = str(module or "").lower()
    for role, tokens in SOFT_FURNISHING_SLOT_ROLE_PRIORITY_V16_78:
        if any(token in module_text for token in tokens):
            return role
    return None


def _soft_furnishing_candidate_path_v16_78(candidate: dict[str, Any]) -> str:
    return str(candidate.get("runtime_path") or candidate.get("canonical_path") or candidate.get("path") or "").strip()


def _soft_furnishing_candidate_dims_v16_78(candidate: dict[str, Any]) -> list[float] | None:
    dims = candidate.get("dimensions_m")
    if not isinstance(dims, (list, tuple)) or len(dims) < 3:
        return None
    try:
        out = [round(float(dims[0]), 5), round(float(dims[1]), 5), round(float(dims[2]), 5)]
    except (TypeError, ValueError):
        return None
    if any(value <= 0 for value in out):
        return None
    return out


def _soft_furnishing_rug_size_from_text_v16_78(text: str) -> tuple[float, float] | None:
    patterns = (
        r"(?<!\d)(\d+)[_\.](\d+)_x_?(\d+)(?!\d)",
        r"(?<!\d)(\d+)_x_?(\d+)(?!\d)",
        r"(?<!\d)(\d+(?:\.\d+)?)x(\d+(?:\.\d+)?)(?!\d)",
    )
    for pattern in patterns:
        match = re.search(pattern, text.lower())
        if not match:
            continue
        if len(match.groups()) == 3:
            x_ft = float(f"{match.group(1)}.{match.group(2)}")
            y_ft = float(match.group(3))
        else:
            x_ft = float(match.group(1))
            y_ft = float(match.group(2))
        if 1.0 <= x_ft <= 14.0 and 1.0 <= y_ft <= 16.0:
            return round(x_ft * 0.3048, 2), round(y_ft * 0.3048, 2)
    return None


def normalize_soft_furnishing_dims_v16_78(candidate: dict[str, Any], role: str, dims: list[float]) -> list[float]:
    if role != "rug":
        return dims
    text = " ".join(
        str(value)
        for value in (
            candidate.get("asset_id", ""),
            candidate.get("canonical_role", ""),
            candidate.get("fine_type", ""),
            " ".join(str(slot) for slot in (candidate.get("functional_slots") or [])),
        )
    ).lower()
    parsed = _soft_furnishing_rug_size_from_text_v16_78(text)
    if parsed:
        return [parsed[0], parsed[1], 0.025]
    x, y, z = dims
    if z > 0.12 or min(x, y) < 0.50 or max(x, y) < 0.70:
        return [1.80, 1.20, 0.025]
    return [round(float(x), 5), round(float(y), 5), min(round(float(z), 5), 0.08)]


def soft_furnishing_pool_item_v16_78(
    candidate: dict[str, Any],
    *,
    room: str,
    module: str,
    candidate_index: int,
    candidate_mode: str | None,
) -> tuple[str, dict[str, Any]] | tuple[None, None]:
    if not bool(candidate.get("runtime_eligibility", True)):
        return None, None
    asset_id = str(candidate.get("asset_id") or "").strip()
    path_text = _soft_furnishing_candidate_path_v16_78(candidate)
    dims = _soft_furnishing_candidate_dims_v16_78(candidate)
    role = soft_furnishing_role_for_candidate_v16_78(candidate, module)
    if not asset_id or not path_text or dims is None or role is None:
        return None, None
    dims = normalize_soft_furnishing_dims_v16_78(candidate, role, dims)
    suffix = Path(path_text).suffix.lower()
    if not suffix:
        suffix = str(candidate.get("suffix") or "").lower()
    slots = [str(slot) for slot in (candidate.get("functional_slots") or []) if slot is not None]
    canonical_role = str(candidate.get("canonical_role") or "")
    category_terms = [
        role,
        "" if canonical_role == "tableware" else canonical_role,
        str(candidate.get("fine_type") or ""),
        " ".join(slots),
    ]
    if role == "cup":
        category_terms.append("cup bowl plate tray dishware")
    elif role == "rug":
        category_terms.append("rug carpet")
    elif role == "lamp":
        category_terms.append("lamp light table lamp")
    elif role == "book":
        category_terms.append("book notebook magazine")
    elif role == "plant":
        category_terms.append("plant potted flowerpot")
    elif role == "vase":
        category_terms.append("vase decoration flowerpot")
    item = {
        "role": role,
        "asset_id": asset_id,
        "asset_sha256": hashlib.sha256(f"{asset_id}|{path_text}".encode("utf-8")).hexdigest(),
        "asset_sha256_source_v16_78": "asset_id_runtime_path_hash",
        "source": "soft_furnishing_overlay_v16_78",
        "category": " ".join(term for term in category_terms if term).strip(),
        "quality_overall": float(candidate.get("quality_overall", 0.80) or 0.80),
        "quality_tier": str(candidate.get("quality_tier") or "soft_furnishing_overlay_v16_78"),
        "canonical_path": str(candidate.get("canonical_path") or path_text),
        "runtime_path": str(candidate.get("runtime_path") or path_text),
        "path": path_text,
        "suffix": suffix,
        "dimensions_m": dims,
        "canonical_transform": candidate.get("canonical_transform") or [1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1],
        "canonical_front_axis": candidate.get("canonical_front_axis") or "+Y",
        "placement_tags": list(candidate.get("placement_tags") or []),
        "support_relation": list(candidate.get("support_relation") or []),
        "functional_slots": slots,
        "room_prior": list(candidate.get("room_prior") or [room]),
        "soft_furnishing_overlay_v16_78": {
            "room": room,
            "module": module,
            "candidate_index": candidate_index,
            "candidate_mode": candidate_mode,
            "original_canonical_role": candidate.get("canonical_role"),
        },
    }
    return role, item


def _iter_soft_furnishing_overlay_modules_v16_78(overlay: dict[str, Any]):
    rooms = overlay.get("rooms") if isinstance(overlay, dict) else None
    if not isinstance(rooms, dict):
        return
    for room_name, modules in rooms.items():
        if isinstance(modules, dict):
            iterable = [
                dict(value, module=key, room=value.get("room", room_name) if isinstance(value, dict) else room_name)
                for key, value in modules.items()
                if isinstance(value, dict)
            ]
        elif isinstance(modules, list):
            iterable = [module for module in modules if isinstance(module, dict)]
        else:
            iterable = []
        for module in iterable:
            yield str(module.get("room") or room_name), str(module.get("module") or ""), module


def inject_soft_furnishing_overlay_pools_v16_78(
    pools: dict[str, list[dict[str, Any]]],
    overlay: dict[str, Any] | None,
) -> dict[str, Any]:
    if not isinstance(overlay, dict) or not overlay:
        return _soft_furnishing_empty_pool_report_v16_78(reason="overlay_missing_or_empty")
    summary = overlay.get("summary") if isinstance(overlay.get("summary"), dict) else {}
    candidate_mode = summary.get("candidate_mode")
    report: dict[str, Any] = {
        "schema": "robohousegen.soft_furnishing_pool_overlay.v16_78",
        "enabled": True,
        "overlay_path": str(SOFT_FURNISHING_OVERLAY_PATH) if SOFT_FURNISHING_OVERLAY_PATH else None,
        "candidate_mode": candidate_mode,
        "inserted_count": 0,
        "deduplicated_count": 0,
        "skipped_count": 0,
        "inserted_by_pool_key": {},
        "skipped_by_reason": {},
        "inserted_asset_ids_sample": [],
    }

    existing_by_pool: dict[str, set[str]] = {
        str(pool_key): {str(item.get("asset_id") or "") for item in items}
        for pool_key, items in pools.items()
    }

    def skip(reason: str) -> None:
        report["skipped_count"] += 1
        skipped = report["skipped_by_reason"]
        skipped[reason] = int(skipped.get(reason, 0)) + 1

    for room, module_name, module in _iter_soft_furnishing_overlay_modules_v16_78(overlay):
        candidates = module.get("candidate_assets")
        if not isinstance(candidates, list):
            continue
        for candidate_index, candidate in enumerate(candidates):
            if not isinstance(candidate, dict):
                skip("candidate_not_dict")
                continue
            role, item = soft_furnishing_pool_item_v16_78(
                candidate,
                room=room,
                module=module_name,
                candidate_index=candidate_index,
                candidate_mode=str(candidate_mode) if candidate_mode is not None else None,
            )
            if role is None or item is None:
                skip("candidate_not_chain_ready")
                continue
            if not strict_role_category_ok(item, role):
                skip(f"strict_role_filter_rejected:{role}")
                continue
            pool = pools.setdefault(role, [])
            seen = existing_by_pool.setdefault(role, {str(existing.get("asset_id") or "") for existing in pool})
            asset_id = str(item.get("asset_id") or "")
            if asset_id in seen:
                report["deduplicated_count"] += 1
                continue
            pool.insert(0, item)
            seen.add(asset_id)
            report["inserted_count"] += 1
            inserted_by_pool = report["inserted_by_pool_key"]
            inserted_by_pool[role] = int(inserted_by_pool.get(role, 0)) + 1
            if len(report["inserted_asset_ids_sample"]) < 20:
                report["inserted_asset_ids_sample"].append(asset_id)
    return report


def build_soft_furnishing_usage_report_v16_78(entities: list[dict[str, Any]]) -> dict[str, Any]:
    used_by_role: defaultdict[str, int] = defaultdict(int)
    used_by_module: defaultdict[str, int] = defaultdict(int)
    used_assets: list[str] = []
    for entity in entities:
        if not isinstance(entity, dict):
            continue
        item = entity.get("item") if isinstance(entity.get("item"), dict) else {}
        meta = entity.get("soft_furnishing_overlay_v16_78") or item.get("soft_furnishing_overlay_v16_78")
        if not isinstance(meta, dict):
            continue
        role = str(entity.get("role") or item.get("role") or "")
        module = str(meta.get("module") or "")
        if role:
            used_by_role[role] += 1
        if module:
            used_by_module[module] += 1
        if entity.get("asset_id"):
            used_assets.append(str(entity.get("asset_id")))
    return {
        "schema": "robohousegen.soft_furnishing_usage.v16_78",
        "used_count": len(used_assets),
        "used_by_role": dict(sorted(used_by_role.items())),
        "used_by_module": dict(sorted(used_by_module.items())),
        "used_asset_ids_sample": used_assets[:20],
    }


def kitchen_counter_index_supplements_v16_58(index_path: Path | None, *, limit: int = 12) -> list[dict[str, Any]]:
    if index_path is None or not index_path.exists():
        return []
    try:
        conn = sqlite3.connect(index_path)
        conn.row_factory = sqlite3.Row
        rows = conn.execute(
            "select asset_id, asset_kind, normalized_category, source, admission_status, dimensions_json, "
            "dimension_confidence, quality_tier, record_json from assets where admission_status='ACTIVE'"
        ).fetchall()
    except Exception:
        return []
    candidates: list[dict[str, Any]] = []
    for row in rows:
        try:
            record = json.loads(row["record_json"] or "{}")
        except Exception:
            continue
        dims_item = assets_table_dims_v16_14(record, row)
        if not dims_item:
            continue
        path = resolve_assets_table_canonical_path_v16_14(index_path, record)
        if not path:
            continue
        confidence = row["dimension_confidence"] if row["dimension_confidence"] is not None else 0.75
        item = {
            "role": "cabinet",
            "asset_id": row["asset_id"],
            "asset_sha256": str(record.get("content_hash") or row["asset_id"]),
            "source": row["source"] or record.get("source") or "assets_table",
            "category": record.get("category") or row["normalized_category"],
            "quality_overall": float(confidence),
            "quality_tier": row["quality_tier"],
            "canonical_path": str(path),
            "suffix": path.suffix.lower(),
            "dimensions_m": dims_item,
            "canonical_transform": record.get("canonical_transform") if isinstance(record.get("canonical_transform"), list) else [1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1],
            "canonical_front_axis": record.get("functional_front_axis") or record.get("front_axis") or record.get("canonical_front_axis") or "+Y",
            "assets_table_index_v16_14": str(index_path),
            "kitchen_counter_index_supplement_v16_58": True,
        }
        if kitchen_counter_candidate_ok_v16_58(item):
            candidates.append(item)
    candidates = kitchen_counter_candidates_v16_58(candidates)
    return candidates[: max(0, int(limit))]


def supplement_asset_index_role_pools_v16_89(
    pools: dict[str, list[dict[str, Any]]],
    index_path: Path | None,
    *,
    roles: tuple[str, ...] = ("mirror",),
    limit_per_role: int = 24,
) -> dict[str, list[dict[str, Any]]]:
    """Add role-valid assets from the SQLite index even when base pools load.

    The normal path can come from an older `load_pools()` implementation with a
    sparse role map.  This adapter reuses the v17 assets-table schema parser so
    a role can be backfilled from the same generic query/dimension logic used by
    the fallback loader, instead of hard-coding one filesystem asset per role.
    """
    out = {role: list(items) for role, items in pools.items()}
    if index_path is None or not Path(index_path).exists():
        return out
    try:
        index_pools = load_asset_pools_from_assets_table_v16_14(
            Path(index_path),
            admission_statuses=("ACTIVE", "COLD"),
            roles=tuple(str(role) for role in roles),
        )
    except Exception:
        return out
    diagnostic_roles = ASSETS_TABLE_POOL_DIAGNOSTICS.setdefault("roles", {}) if isinstance(ASSETS_TABLE_POOL_DIAGNOSTICS, dict) else {}
    for role in roles:
        pool = out.setdefault(role, [])
        seen = {str(item.get("asset_id") or "") for item in pool}
        added = 0
        skipped_missing_path = 0
        skipped_cold_role_not_enabled = 0
        runtime_overlay_added = 0
        for item in index_pools.get(role, []):
            if added >= max(0, int(limit_per_role)):
                break
            asset_id = str(item.get("asset_id") or "")
            if not asset_id or asset_id in seen:
                continue
            if (
                str(item.get("asset_index_admission_status") or "") != "ACTIVE"
                and str(role) not in ASSET_INDEX_COLD_SUPPLEMENT_ROLES_V16_90
            ):
                skipped_cold_role_not_enabled += 1
                continue
            path = Path(str(item.get("canonical_path") or ""))
            if not path.exists():
                skipped_missing_path += 1
                continue
            if not strict_role_category_ok(item, role):
                continue
            supplemented = copy.deepcopy(item)
            supplemented["asset_index_role_supplement_v16_89"] = True
            supplemented["asset_index_role_supplement_source_v16_89"] = str(index_path)
            pool.append(supplemented)
            seen.add(asset_id)
            added += 1
            if supplemented.get("admission_status") == "ACTIVE_RUNTIME_OVERLAY":
                runtime_overlay_added += 1
        if diagnostic_roles is not None:
            role_diag = diagnostic_roles.setdefault(str(role), {})
            role_diag["asset_index_role_supplement_added_count_v16_89"] = int(added)
            role_diag["asset_index_role_supplement_skipped_missing_path_v16_89"] = int(skipped_missing_path)
            role_diag["asset_index_role_supplement_skipped_cold_role_not_enabled_v16_90"] = int(skipped_cold_role_not_enabled)
            role_diag["asset_index_role_supplement_runtime_overlay_added_v16_90"] = int(runtime_overlay_added)
            role_diag["role_pool_count_before_filter_including_index_supplements_v16_89"] = len(pool)
            role_diag["sample_asset_ids_before_filter_including_index_supplements_v16_89"] = [
                str(item.get("asset_id") or "")
                for item in pool[:5]
            ]
    return out


def supplement_real_asset_pools_v16_15(pools: dict[str, list[dict[str, Any]]]) -> dict[str, list[dict[str, Any]]]:
    asset_root_raw = os.environ.get("RHG_ASSET_ROOT", "").strip()
    if asset_root_raw:
        asset_root = Path(asset_root_raw)
    else:
        index_raw = os.environ.get("RHG_ASSET_INDEX", "").strip()
        if not index_raw:
            return pools
        asset_root = assets_table_root_v16_14(Path(index_raw))
    if not asset_root.exists():
        return pools
    out = {role: list(items) for role, items in pools.items()}
    supplement_before_counts = {str(role): len(items) for role, items in out.items()}

    def has_strict(role: str) -> bool:
        return any(strict_role_category_ok(item, role) for item in out.get(role, []))

    def first_existing_path(paths: list[Path]) -> Path | None:
        for path in paths:
            if path.exists():
                return path
        return None

    def first_existing_glob(patterns: list[Path]) -> Path | None:
        for pattern in patterns:
            text = str(pattern)
            if "*" not in text:
                if pattern.exists():
                    return pattern
                continue
            matches = sorted(Path(match) for match in glob.glob(text))
            for match in matches:
                if match.is_file():
                    return match
        return None

    def append_unique(pool_key: str, item: dict[str, Any], *, front: bool = False) -> None:
        aid = str(item.get("asset_id") or "")
        pool = out.setdefault(pool_key, [])
        if any(str(existing.get("asset_id") or "") == aid for existing in pool):
            return
        if front:
            pool.insert(0, item)
        else:
            pool.append(item)

    critical_role_safety_supplements = [
        (
            "bed",
            manual_real_asset_item_v16_15(
                role="bed",
                asset_id="manual_v16_81:bed:artvip_childrenroom_model_bed",
                path=asset_root / "high_quality" / "ArtVIP" / "Interactive_scene" / "childrenroom" / "bed" / "model_bed.usd",
                dims=(1.50, 2.00, 0.62),
                category="bedroom bed bed frame mattress headboard",
                source="ArtVIP filesystem safety supplement",
            ),
        ),
        (
            "refrigerator",
            manual_real_asset_item_v16_15(
                role="refrigerator",
                asset_id="manual_v16_81:refrigerator:artvip_small_living_room_fridge",
                path=asset_root / "high_quality" / "ArtVIP" / "Scenes" / "small_living_room" / "fridge" / "model_fridge.usd",
                dims=(0.64, 0.68, 1.78),
                category="kitchen refrigerator fridge upright appliance",
                source="ArtVIP filesystem safety supplement",
            ),
        ),
        (
            "oven",
            manual_real_asset_item_v16_15(
                role="oven",
                asset_id="manual_v16_81:oven:artvip_oven_2",
                path=asset_root / "high_quality" / "ArtVIP" / "Articulated_objects" / "small_appliances" / "oven" / "oven_2" / "model_oven_2.usd",
                dims=(0.62, 0.58, 0.86),
                category="kitchen oven stove cooktop appliance",
                source="ArtVIP filesystem safety supplement",
            ),
        ),
        (
            "range_hood",
            manual_real_asset_item_v16_15(
                role="range_hood",
                asset_id="manual_v16_81:range_hood:artvip_extractor_001",
                path=asset_root / "high_quality" / "ArtVIP" / "Articulated_objects" / "major_appliances" / "range_hood" / "extractor_001" / "model_extractor_001.usd",
                dims=(0.78, 0.46, 0.42),
                category="kitchen range hood extractor vent appliance",
                source="ArtVIP filesystem safety supplement",
            ),
        ),
    ]
    for role, item in reversed(critical_role_safety_supplements):
        if Path(str(item.get("canonical_path") or "")).exists():
            append_unique(role, item, front=True)

    dining_table_supplements = [
        manual_real_asset_item_v16_15(
            role="dining_table",
            asset_id="manual_v16_62:dining_table:polyhaven_round_wooden_table_01",
            path=asset_root / "polyhaven" / "round_wooden_table_01" / "round_wooden_table_01_2k.usdc",
            dims=(1.39935, 1.39935, 1.00502),
            category="furniture tables dining table round wooden table",
            source="Poly Haven filesystem supplement",
        ),
        manual_real_asset_item_v16_15(
            role="dining_table",
            asset_id="manual_v16_62:dining_table:polyhaven_wooden_table_02",
            path=asset_root / "polyhaven" / "wooden_table_02" / "wooden_table_02_2k.usdc",
            dims=(1.13442, 0.70602, 0.79954),
            category="furniture tables dining table wooden table",
            source="Poly Haven filesystem supplement",
        ),
    ]
    for item in reversed(dining_table_supplements):
        if Path(str(item.get("canonical_path") or "")).exists():
            append_unique("dining_table", item, front=True)

    coffee_table_supplements = [
        manual_real_asset_item_v16_15(
            role="coffee_table",
            asset_id="manual_v16_82:coffee_table:artvip_tea_table_007",
            path=asset_root / "high_quality" / "ArtVIP" / "Articulated_objects" / "small_furniture" / "tea_table" / "tea table007" / "model_tea_table_001.usd",
            dims=(1.05, 0.60, 0.42),
            category="coffee table tea table center table low living room table",
            source="ArtVIP filesystem safety supplement",
        ),
        manual_real_asset_item_v16_15(
            role="coffee_table",
            asset_id="manual_v16_82:coffee_table:artvip_tea_table_008",
            path=asset_root / "high_quality" / "ArtVIP" / "Articulated_objects" / "small_furniture" / "tea_table" / "tea table008" / "model_tea_table_002.usd",
            dims=(1.02, 0.58, 0.42),
            category="coffee table tea table center table low living room table",
            source="ArtVIP filesystem safety supplement",
        ),
    ]
    for item in reversed(coffee_table_supplements):
        if Path(str(item.get("canonical_path") or "")).exists():
            append_unique("coffee_table", item, front=True)

    bath_sink_supplements = [
        manual_real_asset_item_v16_15(
            role="sink",
            asset_id="manual_v16_84:bath_sink:lightwheel_manipulation_sink004",
            path=asset_root / "high_quality" / "Lightwheel-simready-c5f0feec" / "Lightwheel_OpenSource" / "Manipulation" / "Sink004" / "Sink004.usd",
            dims=(0.77, 0.51, 0.70),
            category="bathroom washbasin vanity sink basin",
            source="Lightwheel Manipulation filesystem bath sink supplement",
        ),
        manual_real_asset_item_v16_15(
            role="sink",
            asset_id="manual_v16_81:sink:lightwheel_kitchenroom_sink054",
            path=asset_root / "high_quality" / "Lightwheel-simready-c5f0feec" / "Lightwheel_OpenSource" / "Locomotion" / "KitchenRoom" / "Sink054" / "Sink054.usd",
            dims=(0.78, 0.56, 0.42),
            category="sink basin kitchen sink washbasin",
            source="Lightwheel filesystem safety supplement",
        ),
        manual_real_asset_item_v16_15(
            role="sink",
            asset_id="manual_v16_63:bath_sink:interioragent_kujiale_0003_basin_0000",
            path=asset_root / "high_quality" / "InteriorAgent" / "kujiale_0003" / "Meshes" / "basin_0000.usd",
            dims=(0.58, 0.46, 0.84),
            category="bathroom basin washbasin vanity sink",
            source="InteriorAgent filesystem supplement",
        ),
        manual_real_asset_item_v16_15(
            role="sink",
            asset_id="manual_v16_63:bath_sink:interioragent_kujiale_0004_basin_0000",
            path=asset_root / "high_quality" / "InteriorAgent" / "kujiale_0004" / "Meshes" / "basin_0000.usd",
            dims=(0.58, 0.46, 0.84),
            category="bathroom basin washbasin vanity sink",
            source="InteriorAgent filesystem supplement",
        ),
        manual_real_asset_item_v16_15(
            role="sink",
            asset_id="manual_v16_83:bath_sink:hssd_bathroom_sink_cabinet0003",
            path=asset_root / "high_quality" / "hssd-hab" / "objects" / "1" / "112dc87e26450400941c6eaff60866bc19badc64.glb",
            dims=(0.55, 0.46, 0.72),
            category="bathroom vanity washbasin sink cabinet",
            source="HSSD filesystem semantic candidate",
        ),
    ]
    for item in reversed(bath_sink_supplements):
        if Path(str(item.get("canonical_path") or "")).exists():
            if is_bath_sink(item):
                append_unique("bath_sink", item, front=True)
            append_unique("sink", item, front=True)

    dedicated_cabinet_supplements = [
        (
            "kitchen_counter",
            manual_real_asset_item_v16_15(
                role="cabinet",
                asset_id="manual_v16_82:kitchen_counter:lightwheel_kitchen_cabinet001",
                path=asset_root / "high_quality" / "Lightwheel-simready-c5f0feec" / "Lightwheel_OpenSource" / "Locomotion" / "KitchenRoom" / "Kitchen_Cabinet001" / "Kitchen_Cabinet001.usd",
                dims=(1.65, 0.58, 0.90),
                category="kitchen counter base cabinet worktop cupboard",
                source="Lightwheel filesystem safety supplement",
            ),
        ),
        (
            "kitchen_upper_cabinet",
            manual_real_asset_item_v16_15(
                role="cabinet",
                asset_id="manual_v16_82:kitchen_upper_cabinet:lightwheel_kitchen_topcabinet",
                path=asset_root / "high_quality" / "Lightwheel-simready-c5f0feec" / "Lightwheel_OpenSource" / "Locomotion" / "KitchenRoom" / "Kitchen_TopCabinet" / "Kitchen_TopCabinet.usd",
                dims=(1.45, 0.34, 0.70),
                category="kitchen upper wall cabinet hanging cupboard",
                source="Lightwheel filesystem safety supplement",
            ),
        ),
        (
            "media_console",
            manual_real_asset_item_v16_15(
                role="cabinet",
                asset_id="manual_v16_82:media_console:artvip_kitchen_with_parlor_tvcabinet",
                path=asset_root / "high_quality" / "ArtVIP" / "Interactive_scene" / "kitchen_with_parlor" / "tvcabinet" / "model_tvcabinet.usd",
                dims=(1.55, 0.42, 0.52),
                category="media console tv cabinet tv stand low cabinet",
                source="ArtVIP filesystem safety supplement",
            ),
        ),
        (
            "cabinet",
            manual_real_asset_item_v16_15(
                role="cabinet",
                asset_id="manual_v16_82:cabinet:artvip_bookcase006",
                path=asset_root / "high_quality" / "ArtVIP" / "Articulated_objects" / "small_furniture" / "bookcase" / "bookcase006" / "model_bookcase006.usd",
                dims=(0.78, 0.32, 1.55),
                category="bookcase bookshelf cabinet storage",
                source="ArtVIP filesystem safety supplement",
            ),
        ),
    ]
    for pool_key, item in reversed(dedicated_cabinet_supplements):
        if not Path(str(item.get("canonical_path") or "")).exists():
            continue
        append_unique(pool_key, item, front=True)
        if pool_key == "media_console":
            append_unique("cabinet", item, front=True)

    if not has_strict("toilet"):
        toilet_paths = [
            asset_root / "high_quality" / "ArtVIP" / "Articulated_objects" / "major_appliances" / "toilet" / "closestool_1" / "model_closestool_1.usd",
            asset_root / "high_quality" / "ArtVIP" / "Articulated_objects" / "major_appliances" / "toilet" / "closestool_1" / "model_closestool_1.usda",
            asset_root / "high_quality" / "ArtVIP" / "Articulated_objects" / "major_appliances" / "toilet" / "closestool_2" / "model_closestool_2.usd",
            asset_root / "high_quality" / "ArtVIP" / "Articulated_objects" / "major_appliances" / "toilet" / "closestool_3" / "model_closestool_3.usd",
            asset_root / "high_quality" / "ArtVIP" / "Articulated_objects" / "major_appliances" / "toilet" / "closestool_4" / "model_closestool_4.usd",
        ]
        path = first_existing_path(toilet_paths)
        if path:
            out.setdefault("toilet", []).append(manual_real_asset_item_v16_15(
                role="toilet",
                asset_id=f"manual_v16_15:toilet:{path.stem}",
                path=path,
                dims=(0.46, 0.68, 0.78),
                category="bathroom toilet closestool",
                source="ArtVIP filesystem supplement",
            ))

    if not has_strict("wardrobe"):
        wardrobe_patterns = [
            asset_root / "high_quality" / "ArtVIP" / "Scenes" / "children_room" / "wardrobe" / "model_wardrobe.*",
            asset_root / "high_quality" / "ArtVIP" / "Interactive_scene" / "childrenroom" / "wardrobe" / "model_wardrobe.*",
            asset_root / "high_quality" / "ArtVIP" / "Interactive_scene" / "smalllivingroom" / "wardrobe_21" / "model_wardrobe_21.*",
            asset_root / "high_quality" / "ArtVIP" / "Articulated_objects" / "Ikea_furniture" / "*wardrobe*" / "model_*.usd",
            asset_root / "high_quality" / "ArtVIP" / "Articulated_objects" / "large_furniture" / "wardrobe" / "*" / "model_*.usd",
            asset_root / "high_quality" / "ArtVIP" / "Articulated_objects" / "large_furniture" / "wardrobe" / "*" / "*.usdc",
        ]
        wardrobe_paths = [
            Path(str(pattern).replace(".*", suffix)) if ".*" in str(pattern) else pattern
            for pattern in wardrobe_patterns
            for suffix in (".usd", ".usda")
        ]
        path = first_existing_glob(wardrobe_paths)
        if path:
            out.setdefault("wardrobe", []).append(manual_real_asset_item_v16_15(
                role="wardrobe",
                asset_id=f"manual_v16_15:wardrobe:{path.stem}",
                path=path,
                dims=(1.66, 0.68, 2.00),
                category="bedroom wardrobe closet",
                source="ArtVIP filesystem supplement",
            ))

    if not has_strict("shower"):
        shower_paths = [
            asset_root / "high_quality" / "ArtVIP" / "Articulated_objects" / "household_items" / "showerhead" / "showerhead" / "model_Showerhead.usd",
            asset_root / "high_quality" / "ArtVIP" / "Articulated_objects" / "household_items" / "showerhead" / "showerhead" / "model_Showerhead.usda",
            asset_root / "high_quality" / "ArtVIP" / "Articulated_objects" / "household_items" / "showerhead" / "model_Showerhead.usd",
            asset_root / "high_quality" / "ArtVIP" / "Articulated_objects" / "household_items" / "showerhead" / "model_Showerhead.usda",
        ]
        path = first_existing_path(shower_paths)
        if path:
            out.setdefault("shower", []).append(manual_real_asset_item_v16_15(
                role="shower",
                asset_id=f"manual_v16_15:showerhead:{path.stem}",
                path=path,
                dims=(0.18, 0.12, 0.36),
                category="bathroom showerhead wall fixture",
                source="ArtVIP filesystem supplement",
            ))
    if not has_strict("plant"):
        plant_specs = [
            (
                asset_root / "high_quality" / "ArtVIP" / "Scenes" / "small_living_room" / "item" / "potted_plant" / "model_potted_plant.usd",
                (0.42, 0.42, 0.95),
            ),
            (
                asset_root / "high_quality" / "ArtVIP" / "Scenes" / "large_living_room" / "item" / "potted_plant" / "model_potted_plant.usd",
                (0.56, 0.56, 1.25),
            ),
            (
                asset_root / "high_quality" / "ArtVIP" / "Interactive_scene" / "smalllivingroom" / "itm" / "potted_plant001" / "model_potted_plant001.usd",
                (0.42, 0.42, 1.05),
            ),
        ]
        for path, dims in plant_specs:
            if not path.exists():
                continue
            out.setdefault("plant", []).append(manual_real_asset_item_v16_15(
                role="plant",
                asset_id=f"manual_v16_58:plant:{path.parent.name}:{path.stem}",
                path=path,
                dims=dims,
                category="potted plant flowerpot green plant",
                source="ArtVIP filesystem supplement",
            ))

    final_preview_supplements = [
        (
            "side_table",
            manual_real_asset_item_v16_15(
                role="side_table",
                asset_id="manual_v16_83:side_table:artvip_gullaberg_bedside",
                path=asset_root / "high_quality" / "ArtVIP" / "Articulated_objects" / "Ikea_furniture" / "GULLABERG_Bedside_table_with_1_drawe_with_shelf_white_53x43x69cm" / "model_GULLABERG_Bedside_table_with_1_drawe_with_shelf_white_53x43x69cm.usd",
                dims=(0.53, 0.44, 0.69),
                category="side table nightstand bedside table bedroom small table",
                source="ArtVIP filesystem strict preview supplement",
            ),
        ),
        (
            "table_lamp",
            manual_real_asset_item_v16_15(
                role="lamp",
                asset_id="manual_v16_84:table_lamp:polyhaven_desk_lamp_arm_01",
                path=asset_root / "polyhaven" / "desk_lamp_arm_01" / "desk_lamp_arm_01_2k.usdc",
                dims=(0.36, 0.24, 0.54),
                category="table lamp desk lamp bedside lamp lighting",
                source="Poly Haven filesystem strict preview supplement",
            ),
        ),
        (
            "table_lamp",
            manual_real_asset_item_v16_15(
                role="lamp",
                asset_id="manual_v16_83:table_lamp:interioragent_kujiale_0003_table_lamp_0000",
                path=asset_root / "high_quality" / "InteriorAgent" / "kujiale_0003" / "Meshes" / "table_lamp_0000.usd",
                dims=(0.34, 0.30, 0.60),
                category="table lamp bedside lamp lighting",
                source="InteriorAgent filesystem strict preview supplement",
            ),
        ),
        (
            "plant",
            manual_real_asset_item_v16_15(
                role="plant",
                asset_id="manual_v16_83:plant:artvip_kitchen_with_parlor_potted_plant002",
                path=asset_root / "high_quality" / "ArtVIP" / "Interactive_scene" / "kitchen_with_parlor" / "itm" / "potted_plant002" / "model_potted_plant002.usd",
                dims=(0.66, 0.28, 0.99),
                category="potted plant flowerpot green plant",
                source="ArtVIP filesystem strict preview supplement",
            ),
        ),
        (
            "book",
            manual_real_asset_item_v16_15(
                role="book",
                asset_id="manual_v16_83:book:polyhaven_book_encyclopedia_set_01",
                path=asset_root / "polyhaven" / "book_encyclopedia_set_01" / "book_encyclopedia_set_01_2k.usdc",
                dims=(0.55, 0.16, 0.24),
                category="book encyclopedia set stacked books reading material",
                source="Poly Haven filesystem strict preview supplement",
            ),
        ),
        (
            "rug",
            manual_real_asset_item_v16_15(
                role="rug",
                asset_id="manual_v16_60:rug:lightwheel_sm_carpet_18_0",
                path=asset_root / "high_quality" / "Lightwheel-simready-c5f0feec" / "Lightwheel_OpenSource" / "Locomotion" / "Apartment" / "Props" / "SM_carpet_18_0.usd",
                dims=(2.20, 1.45, 0.025),
                category="living bedroom dining rug carpet area rug",
                source="Lightwheel filesystem supplement",
            ),
        ),
        (
            "mirror",
            manual_real_asset_item_v16_15(
                role="mirror",
                asset_id="manual_v16_60:mirror:interioragent_kujiale_0003_mirror_0000",
                path=asset_root / "high_quality" / "InteriorAgent" / "kujiale_0003" / "Meshes" / "mirror_0000.usd",
                dims=(0.50, 0.04, 0.72),
                category="bathroom wall mirror",
                source="InteriorAgent filesystem supplement",
            ),
        ),
        (
            "desk",
            manual_real_asset_item_v16_15(
                role="desk",
                asset_id="manual_v16_60:desk:nordkisa_dressing_table",
                path=asset_root / "high_quality" / "ArtVIP" / "Articulated_objects" / "Ikea_furniture" / "NORDKISA_Dressing_table_bamboo_76x47cm(2)" / "model_NORDKISA_Dressing_table_bamboo_76x47cm(2).usd",
                dims=(0.95, 0.46, 0.76),
                category="bedroom desk dressing table writing table",
                source="ArtVIP filesystem supplement",
            ),
        ),
        (
            "cup",
            manual_real_asset_item_v16_15(
                role="cup",
                asset_id="manual_v16_80:cup:gso_cole_hardware_mug_classic_blue",
                path=asset_root / "high_quality" / "GSO-fuel" / "usd" / "Cole_Hardware_Mug_Classic_Blue.usdc",
                dims=(0.16, 0.10, 0.13),
                category="cup mug drinkware dishware",
                source="GoogleResearch on Gazebo Fuel supplement",
            ),
        ),
        (
            "cup",
            manual_real_asset_item_v16_15(
                role="cup",
                asset_id="manual_v16_80:bowl:gso_room_essentials_bowl_turquiose",
                path=asset_root / "high_quality" / "GSO-fuel" / "usd" / "Room_Essentials_Bowl_Turquiose.usdc",
                dims=(0.16, 0.09, 0.16),
                category="bowl dishware cup tableware",
                source="GoogleResearch on Gazebo Fuel supplement",
            ),
        ),
        (
            "dining_plate",
            manual_real_asset_item_v16_15(
                role="cup",
                asset_id="manual_v16_82:dining_plate:gso_threshold_dinner_plate_square_rim_white_porcelain",
                path=asset_root / "high_quality" / "GSO-fuel" / "usd" / "Threshold_Dinner_Plate_Square_Rim_White_Porcelain.usdc",
                dims=(0.27, 0.27, 0.035),
                category="plate dish tableware dining plate",
                source="GoogleResearch on Gazebo Fuel supplement",
            ),
        ),
        (
            "vase",
            manual_real_asset_item_v16_15(
                role="vase",
                asset_id="manual_v16_60:vase:gso_footed_bowl_sand",
                path=asset_root / "high_quality" / "GSO-fuel" / "usd" / "Footed_Bowl_Sand.usdc",
                dims=(0.13, 0.09, 0.08),
                category="vase decoration bowl decor centerpiece",
                source="GoogleResearch on Gazebo Fuel supplement",
            ),
        ),
    ]
    for role, item in final_preview_supplements:
        if not Path(str(item.get("canonical_path") or "")).exists():
            continue
        append_unique(role, item, front=True)
        if role == "side_table":
            append_unique("nightstand", item, front=True)
        elif role == "table_lamp":
            append_unique("lamp", item, front=True)
        if role == "desk":
            append_unique("bedroom_desk", item, front=True)
        elif role == "dining_plate":
            append_unique("cup", item, front=True)
        elif role == "cup" and "plate:" in str(item.get("asset_id") or ""):
            append_unique("dining_plate", item, front=True)
        elif role == "cup":
            append_unique("table_cup", item, front=True)
            append_unique("bath_counter_bottle", item, front=True)
        elif role == "vase":
            append_unique("small_bowl", item, front=True)
    index_path_raw = os.environ.get("RHG_ASSET_INDEX", "").strip()
    if not index_path_raw:
        index_path_raw = str(getattr(base.mod, "INDEX", ""))
    out = supplement_asset_index_role_pools_v16_89(
        out,
        Path(index_path_raw) if index_path_raw else None,
        roles=("mirror", "cup", "sofa", "bathtub"),
        limit_per_role=ASSET_INDEX_ROLE_SUPPLEMENT_LIMIT_V16_90,
    )
    kitchen_counter_supplements = kitchen_counter_index_supplements_v16_58(Path(index_path_raw) if index_path_raw else None)
    for item in reversed(kitchen_counter_supplements):
        aid = str(item.get("asset_id") or "")
        if not any(str(existing.get("asset_id") or "") == aid for existing in out.get("kitchen_counter", [])):
            out.setdefault("kitchen_counter", []).insert(0, dict(item))

    kitchen_counter_path = asset_root / "high_quality" / "ArtVIP" / "Articulated_objects" / "large_furniture" / "counter" / "counter" / "model_cupboard.usd"
    kitchen_counter_item = manual_real_asset_item_v16_15(
        role="cabinet",
        asset_id=f"manual_v16_21p:kitchen_counter:{kitchen_counter_path.stem}",
        path=kitchen_counter_path,
        dims=(2.40, 0.62, 0.88),
        category="kitchen counter cupboard cabinet base cabinet",
        source="ArtVIP filesystem supplement",
    )
    out.setdefault("kitchen_counter", []).append(dict(kitchen_counter_item))
    if isinstance(ASSETS_TABLE_POOL_DIAGNOSTICS, dict):
        diagnostic_roles = ASSETS_TABLE_POOL_DIAGNOSTICS.setdefault("roles", {})
        for role, items in out.items():
            before = int(supplement_before_counts.get(str(role), 0))
            after = len(items)
            if after == before:
                continue
            role_diag = diagnostic_roles.setdefault(str(role), {})
            role_diag["filesystem_supplement_added_count"] = max(0, after - before)
            role_diag["role_pool_count_before_filter_including_supplements"] = after
            role_diag["sample_asset_ids_before_filter_including_supplements"] = [
                str(item.get("asset_id") or "")
                for item in items[:5]
            ]
    return out


def required_pool_missing_roles_v16_15(pools: dict[str, list[dict[str, Any]]]) -> list[str]:
    if STRICT_REAL_ASSET_COVERAGE_ENABLED:
        roles = CRITICAL_REAL_ASSET_ROLES_V16_15 - OPTIONAL_REAL_ASSET_ROLES_V16_82
    else:
        roles = set(base.mod.ROLE_CFG)
    return [role for role in sorted(roles) if not pools.get(role)]


def asset_material_precheck_index_v17() -> dict[str, Any]:
    global ASSET_MATERIAL_PRECHECK_INDEX
    content_hash = None
    if ASSET_MATERIAL_PRECHECK_PATH:
        try:
            content_hash = hashlib.sha256(ASSET_MATERIAL_PRECHECK_PATH.read_bytes()).hexdigest()
        except OSError:
            pass
    if (
        ASSET_MATERIAL_PRECHECK_INDEX is None
        or ASSET_MATERIAL_PRECHECK_INDEX.get("path") != (str(ASSET_MATERIAL_PRECHECK_PATH) if ASSET_MATERIAL_PRECHECK_PATH else None)
        or ASSET_MATERIAL_PRECHECK_INDEX.get("content_sha256") != content_hash
    ):
        ASSET_MATERIAL_PRECHECK_INDEX = load_material_precheck_index(ASSET_MATERIAL_PRECHECK_PATH)
    return ASSET_MATERIAL_PRECHECK_INDEX


def asset_material_precheck_decision_v17(item: dict[str, Any]) -> dict[str, Any]:
    return material_precheck_decision_for_asset(
        item,
        asset_material_precheck_index_v17(),
        require_known=ASSET_MATERIAL_PRECHECK_REQUIRE_KNOWN,
    )


def configured_material_admission_v17(item: dict[str, Any], role: str, index: dict[str, Any] | None = None) -> dict[str, Any]:
    # Material precheck is an audit concern, not a generation-time admission gate.
    # Keep the audit/index helpers above for reports, but do not reject a candidate
    # here based on missing, unknown, or procedural material metadata.
    return {"admitted": True, "status": "material_precheck_disabled_v16_101", "failure_kind": "disabled"}


def asset_admission_reasons_v17(item: dict[str, Any], pool_key: str | None, output_role: str) -> list[str]:
    reasons = []
    procedural = entity_is_procedural_or_placeholder_v16_15(item)
    wanted_kind = TABLEWARE_ALIAS_KIND_BY_POOL_V16_98.get(str(pool_key or item.get("asset_pool_key") or item.get("replaces_procedural_kind") or ""))
    if wanted_kind is None and output_role in {"plate", "bowl", "mug"}:
        wanted_kind = "cup" if output_role == "mug" else output_role
    actual_kind = tableware_kind_for_asset_v17(item)
    if not procedural and (output_role in {"cup", "plate", "bowl", "mug"} or wanted_kind) and (
        actual_kind is None or (wanted_kind is not None and actual_kind != wanted_kind)
    ):
        reasons.append("tableware_semantic_filter")
    return reasons


def asset_candidate_admitted_v17(item: dict[str, Any], pool_key: str | None, output_role: str) -> bool:
    return not asset_admission_reasons_v17(item, pool_key, output_role)


def _increment_report_count(target: dict[str, int], key: Any, amount: int = 1) -> None:
    text = str(key or "unknown")
    target[text] = int(target.get(text, 0)) + int(amount)


def filter_blender_safe_asset_pools_v16_13b(
    pools: dict[str, list[dict[str, Any]]],
    *,
    fallback_enabled: bool | None = None,
) -> tuple[dict[str, list[dict[str, Any]]], dict[str, Any]]:
    fallback_enabled = ALLOW_PROCEDURAL_ASSET_FALLBACK if fallback_enabled is None else bool(fallback_enabled)
    fallback_pools = procedural_fallback_asset_pools()
    filtered: dict[str, list[dict[str, Any]]] = {}
    removed_by_pool_key: dict[str, int] = {}
    removed_examples: dict[str, list[str]] = {}
    removed_by_filter_reason: dict[str, int] = {}
    semantic_removed_by_pool_key: dict[str, int] = {}
    material_precheck_removed_by_failure_kind: dict[str, int] = {}
    material_precheck_removed_by_status: dict[str, int] = {}
    material_precheck_removed_examples: dict[str, list[dict[str, Any]]] = {}
    material_precheck_not_checked_by_pool_key: dict[str, int] = {}
    backfilled: list[str] = []
    empty: list[str] = []
    material_precheck_index: dict[str, Any] | None = None
    for pool_key, items in pools.items():
        kept: list[dict[str, Any]] = []
        removed_ids: list[str] = []
        for item in items:
            wanted_kind = TABLEWARE_ALIAS_KIND_BY_POOL_V16_98.get(str(pool_key))
            actual_kind = tableware_kind_for_asset_v17(item)
            semantic_ok = not (str(pool_key) == "cup" or wanted_kind) or (
                actual_kind is not None and (wanted_kind is None or actual_kind == wanted_kind)
            )
            if entity_is_procedural_or_placeholder_v16_15(item):
                semantic_ok = True
            blender_safe = not BLENDER_SAFE_ASSET_FILTER_ENABLED or asset_is_blender_safe_v16_13b(item)
            if semantic_ok and blender_safe:
                kept.append(item)
            else:
                asset_key = str(item.get("asset_id") or item.get("canonical_path") or item.get("runtime_path") or "unknown")
                removed_ids.append(asset_key)
                if not semantic_ok:
                    _increment_report_count(removed_by_filter_reason, "tableware_semantic_filter")
                    _increment_report_count(semantic_removed_by_pool_key, pool_key)
                if not blender_safe:
                    _increment_report_count(removed_by_filter_reason, "blender_safe_filter")
        if removed_ids:
            removed_by_pool_key[str(pool_key)] = len(removed_ids)
            removed_examples[str(pool_key)] = removed_ids[:5]
        fallback_role = fallback_role_for_pool_key_v16_13b(str(pool_key))
        if not kept and fallback_enabled and not (
            strict_visible_procedural_block_enabled_v16_60(fallback_role)
        ):
            fallback_items = copy.deepcopy(fallback_pools.get(fallback_role) or fallback_pools.get(str(pool_key)) or [])
            if not fallback_items:
                dims = PROCEDURAL_FALLBACK_ASSET_DIMS.get(fallback_role, [(0.60, 0.60, 0.80)])[0]
                fallback_items = [procedural_fallback_asset_item(fallback_role, dims, 0)]
            for fallback_item in fallback_items:
                fallback_item["asset_pool_filter_v16_13b"] = "backfilled_after_hssd_glb_filter"
                fallback_item["asset_pool_filter_source_pool_key"] = str(pool_key)
            kept = list(fallback_items)
            if kept:
                backfilled.append(str(pool_key))
        if not kept:
            empty.append(str(pool_key))
        filtered[pool_key] = kept
    alias_empty_before = {
        key
        for key in TABLEWARE_ALIAS_KIND_BY_POOL_V16_98
        if not filtered.get(key)
    }
    filtered = backfill_tableware_alias_pools_v16_98(filtered)
    for key in TABLEWARE_ALIAS_KIND_BY_POOL_V16_98:
        if not filtered.get(key) and key not in empty:
            empty.append(key)
    for key in sorted(alias_empty_before):
        if filtered.get(key):
            backfilled.append(key)
            if key in empty:
                empty.remove(key)
    asset_pool_diagnostics = copy.deepcopy(ASSETS_TABLE_POOL_DIAGNOSTICS)
    diagnostic_roles = asset_pool_diagnostics.setdefault("roles", {})
    for pool_key, kept in filtered.items():
        role_diag = diagnostic_roles.setdefault(str(pool_key), {})
        removed_total = int(removed_by_pool_key.get(str(pool_key), 0))
        role_diag["material_filter_removed_count"] = removed_total
        role_diag["tableware_semantic_removed_count"] = semantic_removed_by_pool_key.get(str(pool_key), 0)
        role_diag["final_pool_count_after_filter"] = len(kept)
        if len(kept) == 0:
            previous_reason = role_diag.get("empty_reason")
            if semantic_removed_by_pool_key.get(str(pool_key), 0) > 0:
                role_diag["empty_reason"] = "tableware_semantic_filtered_all"
            elif removed_total > 0:
                role_diag["empty_reason"] = "material_filter_removed_all"
            elif previous_reason:
                role_diag["empty_reason"] = previous_reason
            else:
                role_diag["empty_reason"] = "no_candidates_after_filter"
        else:
            role_diag["empty_reason"] = None
        role_diag["sample_asset_ids_after_filter"] = [
            str(item.get("asset_id") or "")
            for item in kept[:5]
        ]
    report = {
        "schema": "robohousegen.asset_pool_filter.v16_13b",
        "enabled": BLENDER_SAFE_ASSET_FILTER_ENABLED,
        "removed_count": sum(removed_by_pool_key.values()),
        "removed_by_pool_key": removed_by_pool_key,
        "removed_by_filter_reason": removed_by_filter_reason,
        "removed_examples": removed_examples,
        "backfilled_pool_keys": sorted(backfilled),
        "empty_pool_keys": sorted(empty),
        "fallback_enabled": fallback_enabled,
        "material_precheck": {
            "schema": "robohavengen.asset_material_pool_filter.v17",
            "enabled": ASSET_MATERIAL_PRECHECK_ENABLED,
            "precheck_path": str(ASSET_MATERIAL_PRECHECK_PATH) if ASSET_MATERIAL_PRECHECK_PATH else None,
            "require_known": ASSET_MATERIAL_PRECHECK_REQUIRE_KNOWN,
            "status": MATERIAL_PRECHECK_STATUS,
            "status_zh": MATERIAL_PRECHECK_STATUS_ZH,
            "package_status": "not_evaluated",
            "gate_enabled": False,
            "admission_policy": "not_used_for_asset_call",
            "removed_count": sum(material_precheck_removed_by_failure_kind.values()),
            "removed_by_failure_kind": material_precheck_removed_by_failure_kind,
            "removed_by_status": material_precheck_removed_by_status,
            "removed_examples": material_precheck_removed_examples,
            "not_prechecked_by_pool_key": material_precheck_not_checked_by_pool_key,
            "index_diagnostics": list((material_precheck_index or {}).get("diagnostics") or []),
        },
        "asset_pool_diagnostics_v17": asset_pool_diagnostics,
        "known_crash_asset_tokens_v16_21p": list(KNOWN_BLENDER_CRASH_ASSET_TOKENS_V16_21P),
        "known_material_import_loss_tokens_v16_58": list(KNOWN_MATERIAL_IMPORT_LOSS_ASSET_TOKENS_V16_58),
        "known_dark_preview_asset_tokens_v16_58": list(KNOWN_DARK_PREVIEW_ASSET_TOKENS_V16_58),
        "status": MATERIAL_PRECHECK_STATUS,
        "status_zh": MATERIAL_PRECHECK_STATUS_ZH,
        "package_status": "not_evaluated",
        "policy": "remove_hssd_glb_basisu_known_blender_crash_material_loss_dark_preview_assets;material_precheck_not_admission_gate",
    }
    return filtered, report


def load_asset_pools_v16_13(*, apply_admission: bool = True) -> dict[str, list[dict[str, Any]]]:
    global ASSET_POOL_SOURCE, ASSET_POOL_LOAD_ERROR, ASSET_POOL_FILTER_REPORT, SOFT_FURNISHING_POOL_REPORT
    try:
        index_path = Path(os.environ.get("RHG_ASSET_INDEX", "").strip() or str(base.mod.INDEX))
        adapter = select_asset_index_adapter_v17(index_path)
        if adapter["selected_adapter"] == "assets":
            pools = load_asset_pools_from_assets_table_v16_14(index_path)
            source = "assets_table_index_v16_14"
        else:
            base.mod.INDEX = index_path
            pools = base.mod.load_pools()
            source = "asset_index"
        pools = supplement_real_asset_pools_v16_15(pools)
        SOFT_FURNISHING_POOL_REPORT = inject_soft_furnishing_overlay_pools_v16_78(
            pools,
            load_soft_furnishing_overlay_v16_78(SOFT_FURNISHING_OVERLAY_PATH),
        )
        if apply_admission:
            pools, ASSET_POOL_FILTER_REPORT = filter_blender_safe_asset_pools_v16_13b(pools)
        else:
            ASSET_POOL_FILTER_REPORT = {
                "enabled": False, "status": "raw_candidates_not_admitted",
                "package_status": "not_evaluated",
            }
        ASSETS_TABLE_POOL_DIAGNOSTICS.update(adapter)
        missing_roles = required_pool_missing_roles_v16_15(pools)
        if apply_admission and missing_roles and not STRICT_REAL_ASSET_COVERAGE_ENABLED:
            raise RuntimeError(f"asset pool has empty required roles: {missing_roles[:8]}")
        ASSET_POOL_SOURCE = (
            ("assets_table_index_v16_14_blender_safe" if source == "assets_table_index_v16_14" else "asset_index_blender_safe_v16_13b")
            if apply_admission and BLENDER_SAFE_ASSET_FILTER_ENABLED else source
        )
        ASSET_POOL_LOAD_ERROR = ""
        return pools
    except Exception as exc:
        ASSET_POOL_LOAD_ERROR = f"{type(exc).__name__}: {exc}"
        ASSET_POOL_SOURCE = "asset_index_load_failed"
        raise


def rotated(items: list[dict[str, Any]], offset: int) -> list[dict[str, Any]]:
    if not items:
        return []
    offset %= len(items)
    return items[offset:] + items[:offset]


def asset_quality_score_v16_101(item: dict[str, Any]) -> float:
    """Turn quality metadata into a preference weight, never a hard selection."""
    from real_assets.asset_selection import asset_quality_score_v16_101 as shared_quality_score
    return shared_quality_score(item)


def seeded_weighted_asset_order_v16_101(
    items: list[dict[str, Any]],
    *,
    seed: int,
    output_role: str,
    local_use_counts: dict[str, int],
    preferred_ids: set[str] | None = None,
) -> list[dict[str, Any]]:
    """Produce a reproducible weighted permutation while retaining every candidate."""
    preferred_ids = preferred_ids or set()
    rng = random.Random(seed)
    weighted: list[tuple[float, str, dict[str, Any]]] = []
    for index, item in enumerate(items):
        asset_id = str(item.get("asset_id") or item.get("canonical_path") or item.get("runtime_path") or index)
        reuse_count = int(local_use_counts.get(asset_id, 0)) + int(BATCH_ASSET_USE_COUNTS_V16_101.get(("*", asset_id), 0))
        weight = asset_quality_score_v16_101(item) / (1.0 + ASSET_REUSE_PENALTY_V16_101 * reuse_count)
        if asset_id in preferred_ids:
            weight *= 2.0
        # Exponential-race keys are a weighted random permutation, not weighted top-1.
        unit = max(1e-12, rng.random())
        key = -math.log(unit) / max(weight, 1e-8)
        weighted.append((key, asset_id, item))
    weighted.sort(key=lambda row: (row[0], row[1]))
    return [item for _, _, item in weighted]


def diversity_bucket_order(items: list[dict[str, Any]], output_role: str, scene_index: int, cursor: int) -> list[dict[str, Any]]:
    """Interleave small/medium/large candidates without losing the base script's rotation.

    v4 sorted fit-sensitive roles strictly by footprint, which made repeated small assets
    dominate cabinets, wardrobes, desks, dining chairs and plants. v6 preserves enough
    small candidates for tight rooms, but rotates through medium/large buckets first so
    successful first-fit placement is no longer always the smallest mesh.
    """
    if output_role not in DIVERSITY_BUCKET_ROLES or len(items) < 6:
        return items
    ranked = sorted(items, key=asset_footprint)
    n = len(ranked)
    small_ids = {item["asset_id"] for item in ranked[: max(1, int(n * 0.35))]}
    medium_ids = {item["asset_id"] for item in ranked[max(1, int(n * 0.25)): max(2, int(n * 0.78))]}
    large_ids = {item["asset_id"] for item in ranked[max(2, int(n * 0.68)):]}
    groups = {
        "small": [item for item in items if item["asset_id"] in small_ids],
        "medium": [item for item in items if item["asset_id"] in medium_ids],
        "large": [item for item in items if item["asset_id"] in large_ids],
    }
    seed = scene_index * 17 + cursor * 7 + len(output_role) * 3
    for idx, name in enumerate(["small", "medium", "large"]):
        groups[name] = rotated(groups[name], seed + idx * 5)
    if output_role == "plant":
        pattern = ["medium", "large", "small", "medium", "small", "large"]
    elif output_role in {"cabinet", "wardrobe", "desk"}:
        pattern = ["medium", "small", "large", "medium", "large", "small"]
    else:
        pattern = ["medium", "small", "medium", "large", "small", "large"]
    out: list[dict[str, Any]] = []
    seen: set[str] = set()
    while any(groups.values()) and len(out) < len(items):
        progressed = False
        for name in pattern:
            if groups[name]:
                item = groups[name].pop(0)
                aid = item["asset_id"]
                if aid not in seen:
                    out.append(item)
                    seen.add(aid)
                    progressed = True
        if not progressed:
            break
    for item in items:
        if item["asset_id"] not in seen:
            out.append(item)
            seen.add(item["asset_id"])
    return out


def is_soft_furnishing_overlay_item_v16_78(item: dict[str, Any]) -> bool:
    return bool(item.get("soft_furnishing_overlay_v16_78")) or str(item.get("source") or "") == "soft_furnishing_overlay_v16_78"


def is_compact_fit_sensitive_candidate_v16_78(item: dict[str, Any], output_role: str) -> bool:
    x, y, z = dims3(item)
    min_xy, max_xy = min(x, y), max(x, y)
    if output_role == "plant":
        return max_xy <= 0.70 and z <= 1.60
    if output_role == "rug":
        return z <= 0.10 and min_xy <= 1.80 and max_xy <= 2.50
    return False


def fit_sensitive_soft_candidate_order_v16_78(items: list[dict[str, Any]], output_role: str) -> list[dict[str, Any]]:
    if output_role not in {"plant", "rug"} or len(items) < 8:
        return items
    buckets: list[list[dict[str, Any]]] = [
        [],
        [],
        [],
        [],
    ]
    for item in items:
        compact = is_compact_fit_sensitive_candidate_v16_78(item, output_role)
        soft = is_soft_furnishing_overlay_item_v16_78(item)
        if compact and soft:
            buckets[0].append(item)
        elif compact:
            buckets[1].append(item)
        elif soft:
            buckets[2].append(item)
        else:
            buckets[3].append(item)
    out: list[dict[str, Any]] = []
    seen: set[str] = set()
    for bucket in buckets:
        for item in bucket:
            aid = str(item.get("asset_id") or id(item))
            if aid in seen:
                continue
            seen.add(aid)
            out.append(item)
    return out


def supplement_fit_sensitive_compact_candidates_v16_78(
    items: list[dict[str, Any]],
    full_pool: list[dict[str, Any]],
    output_role: str,
    *,
    limit: int = 30,
) -> list[dict[str, Any]]:
    if output_role not in {"plant", "rug"}:
        return items
    seen = {str(item.get("asset_id") or id(item)) for item in items}
    supplemented = list(items)
    added = 0
    for item in full_pool:
        if not is_compact_fit_sensitive_candidate_v16_78(item, output_role):
            continue
        aid = str(item.get("asset_id") or id(item))
        if aid in seen:
            continue
        supplemented.append(item)
        seen.add(aid)
        added += 1
        if added >= limit:
            break
    return supplemented



def local_fallback_seed_plans() -> list[dict[str, Any]]:
    seed_root = os.environ.get("RHG_FLOORPLAN_SEED_ROOT", "").strip()
    if not seed_root:
        return []
    candidates = sorted(Path(seed_root).expanduser().resolve().glob(
        "fullhome_asset_v16_*/composition_manifest.runtime.json"))
    plans: list[dict[str, Any]] = []
    for path in candidates:
        try:
            manifest = json.loads(path.read_text(encoding="utf-8"))
        except Exception:
            continue
        plan = manifest.get("floor_plan")
        if not isinstance(plan, dict) or not plan.get("rooms"):
            continue
        plan = copy.deepcopy(plan)
        plan["rplan_source_file"] = plan.get("rplan_source_file") or str(path)
        plan["local_fallback_seed_manifest"] = str(path)
        plans.append(plan)
    return plans


def _plan_extent_xy_v16_21p(plan: dict[str, Any]) -> tuple[float, float, float, float]:
    rooms = plan.get("rooms") or []
    if not rooms:
        return 0.0, 0.0, 0.0, 0.0
    xs: list[float] = []
    ys: list[float] = []
    for room in rooms:
        try:
            x0, y0, x1, y1 = [float(value) for value in room.get("bounds_m", [0.0, 0.0, 0.0, 0.0])]
        except (TypeError, ValueError):
            continue
        xs.extend([x0, x1])
        ys.extend([y0, y1])
    if not xs or not ys:
        return 0.0, 0.0, 0.0, 0.0
    return min(xs), min(ys), max(xs), max(ys)


def _mirror_interval_v16_21p(interval: Any, lo: float, hi: float) -> Any:
    if not isinstance(interval, list) or len(interval) != 2:
        return interval
    try:
        a, b2 = float(interval[0]), float(interval[1])
    except (TypeError, ValueError):
        return interval
    span = lo + hi
    return [round(span - b2, 3), round(span - a, 3)]


def _swap_cardinal_side_v16_21p(side: Any, *, mirror_x: bool, mirror_y: bool) -> Any:
    if not isinstance(side, str):
        return side
    out = side
    if mirror_x:
        out = {"E": "W", "W": "E"}.get(out, out)
    if mirror_y:
        out = {"N": "S", "S": "N"}.get(out, out)
    return out


def _mirror_wall_record_v16_21p(record: dict[str, Any], *, mirror_x: bool, mirror_y: bool, extent: tuple[float, float, float, float]) -> dict[str, Any]:
    out = copy.deepcopy(record)
    min_x, min_y, max_x, max_y = extent
    orient = str(out.get("wall_orientation") or "")
    if orient == "V" and mirror_x and out.get("wall_line_m") is not None:
        out["wall_line_m"] = round(min_x + max_x - float(out["wall_line_m"]), 3)
    if orient == "H" and mirror_y and out.get("wall_line_m") is not None:
        out["wall_line_m"] = round(min_y + max_y - float(out["wall_line_m"]), 3)
    interval_axis_mirrored = (orient == "H" and mirror_x) or (orient == "V" and mirror_y)
    if interval_axis_mirrored:
        lo, hi = (min_x, max_x) if orient == "H" else (min_y, max_y)
        for key in ("door_interval_m", "open_interval_m", "overlap_interval_m", "window_interval_m"):
            if key in out:
                out[key] = _mirror_interval_v16_21p(out[key], lo, hi)
    for key in ("side", "wall_side", "opening_side"):
        if key in out:
            out[key] = _swap_cardinal_side_v16_21p(out[key], mirror_x=mirror_x, mirror_y=mirror_y)
    return out


def rplan_batch_variant_v16_21p(plan: dict[str, Any], variant_index: int) -> dict[str, Any]:
    if int(variant_index) <= 0:
        return copy.deepcopy(plan)
    variant_cycle = int(variant_index) % 4
    mirror_x = variant_cycle in {1, 3}
    mirror_y = variant_cycle in {2, 3}
    if not mirror_x and not mirror_y:
        return copy.deepcopy(plan)
    kind = "mirror_xy" if mirror_x and mirror_y else ("mirror_x" if mirror_x else "mirror_y")
    out = copy.deepcopy(plan)
    extent = _plan_extent_xy_v16_21p(out)
    min_x, min_y, max_x, max_y = extent
    for room in out.get("rooms", []) or []:
        try:
            x0, y0, x1, y1 = [float(value) for value in room.get("bounds_m", [0.0, 0.0, 0.0, 0.0])]
        except (TypeError, ValueError):
            continue
        if mirror_x:
            x0, x1 = min_x + max_x - x1, min_x + max_x - x0
        if mirror_y:
            y0, y1 = min_y + max_y - y1, min_y + max_y - y0
        room["bounds_m"] = [round(x0, 3), round(y0, 3), round(x1, 3), round(y1, 3)]
    for key in ("topology_adjacencies", "doors", "windows"):
        if isinstance(out.get(key), list):
            out[key] = [
                _mirror_wall_record_v16_21p(record, mirror_x=mirror_x, mirror_y=mirror_y, extent=extent)
                if isinstance(record, dict)
                else record
                for record in out[key]
            ]
    base_plan_id = str(out.get("plan_id") or out.get("rplan_source_file") or "rplan_seed")
    out["plan_id"] = f"{base_plan_id}__batch_variant_{kind}_{int(variant_index):02d}"
    out["rplan_batch_variant_v16_21p"] = {
        "enabled": True,
        "variant_index": int(variant_index),
        "kind": kind,
        "mirror_x": mirror_x,
        "mirror_y": mirror_y,
        "base_plan_id": base_plan_id,
        "extent_xy_m": [round(value, 3) for value in extent],
    }
    return out


def _sequential_seed_plans_v16_12(plans: list[dict[str, Any]], start: int, scene_count: int) -> list[dict[str, Any]]:
    selected: list[dict[str, Any]] = []
    use_counts: dict[int, int] = defaultdict(int)
    for i in range(scene_count):
        index = (start + i) % len(plans)
        if os.environ.get('RHG_DOOR_INSTALLATION_POLICY', 'qualified_floorplans_v1') != 'legacy':
            from real_assets.floorplan_exclusions import exclusion
            rejected = exclusion(plans[index])
            if rejected:
                raise ValueError('floorplan_excluded: ' + rejected['source_id'])
        variant_index = use_counts[index]
        use_counts[index] += 1
        selected.append(rplan_batch_variant_v16_21p(plans[index], variant_index))
    return selected


def load_seed_plans() -> list[dict[str, Any]]:
    global RPLAN_TOPOLOGY_FILTER_REPORT
    if not _path_exists_safe(RPLAN_SEEDS):
        plans = local_fallback_seed_plans()
        if plans:
            start = int(os.environ.get("RHG_RPLAN_INDEX", os.environ.get("RHG_RPLAN_START_INDEX", "0")))
            if RPLAN_TOPOLOGY_FILTER_ENABLED:
                selected, report = select_rplan_plans_v16_12(
                    plans,
                    start_index=start,
                    scene_count=SCENE_COUNT,
                    candidate_count=RPLAN_TOPOLOGY_FILTER_CANDIDATES,
                    sampling_policy=os.environ.get('RHG_RPLAN_SAMPLING_POLICY','legacy_window'),
                    seed=SEED,
                )
                RPLAN_TOPOLOGY_FILTER_REPORT = report
                return selected
            RPLAN_TOPOLOGY_FILTER_REPORT = {
                "schema": "robohousegen.rplan_topology_filter.v16_12",
                "enabled": False,
                "candidate_count": 1,
                "source": "local_fallback_seed_plans",
                "scenes": [],
            }
            return _sequential_seed_plans_v16_12(plans, start, SCENE_COUNT)
        raise SystemExit(f"RPLAN seed file is missing and local fallback has {len(plans)} plans, need {SCENE_COUNT}: {RPLAN_SEEDS}")
    data = json.loads(RPLAN_SEEDS.read_text(encoding="utf-8"))
    plans = data.get("plans", [])
    if not plans:
        raise SystemExit(f"RPLAN seed file has no plans: {RPLAN_SEEDS}")
    # V14 defaults to a wider, more conventional residential RPLAN seed for one-scene
    # semantic-layout testing. Bulk generation can still set RHG_RPLAN_INDEX or pass
    # a shuffled seed file; this only avoids repeatedly testing the narrow 45966 plan.
    start = int(os.environ.get("RHG_RPLAN_INDEX", os.environ.get("RHG_RPLAN_START_INDEX", "15")))
    if RPLAN_TOPOLOGY_FILTER_ENABLED:
        selected, report = select_rplan_plans_v16_12(
            plans,
            start_index=start,
            scene_count=SCENE_COUNT,
            candidate_count=RPLAN_TOPOLOGY_FILTER_CANDIDATES,
            sampling_policy=os.environ.get('RHG_RPLAN_SAMPLING_POLICY','legacy_window'),
            seed=SEED,
        )
        RPLAN_TOPOLOGY_FILTER_REPORT = report
        return selected
    RPLAN_TOPOLOGY_FILTER_REPORT = {
        "schema": "robohousegen.rplan_topology_filter.v16_12",
        "enabled": False,
        "candidate_count": 1,
        "source": str(RPLAN_SEEDS),
        "scenes": [],
    }
    return _sequential_seed_plans_v16_12(plans, start, SCENE_COUNT)


def b(room: dict[str, Any]) -> tuple[float, float, float, float]:
    return tuple(float(v) for v in room["bounds_m"])  # type: ignore[return-value]


def c(room: dict[str, Any]) -> tuple[float, float]:
    x0, y0, x1, y1 = b(room)
    return (x0 + x1) / 2.0, (y0 + y1) / 2.0


def dims(room: dict[str, Any]) -> tuple[float, float]:
    x0, y0, x1, y1 = b(room)
    return x1 - x0, y1 - y0


def interval_overlap(a0: float, a1: float, b0: float, b1: float) -> tuple[float, float, float]:
    lo = max(min(a0, a1), min(b0, b1))
    hi = min(max(a0, a1), max(b0, b1))
    return lo, hi, max(0.0, hi - lo)



PUBLIC_TYPES = {"living_room", "dining_room"}
PRIVATE_TYPES = {"master_bedroom", "guest_bedroom"}
SERVICE_TYPES = {"kitchen", "bathroom"}
BALCONY_TYPES = {"balcony"}
OPEN_TYPE_PAIRS = {
    frozenset(("living_room", "dining_room")),
    frozenset(("kitchen", "dining_room")),
    frozenset(("kitchen", "living_room")),
    # V14: balcony attached to a bedroom/living room must be a usable opening,
    # not a solid wall accidentally created by the single-door policy.
    frozenset(("balcony", "master_bedroom")),
    frozenset(("balcony", "guest_bedroom")),
    frozenset(("balcony", "living_room")),
}
FORBIDDEN_DOOR_TYPE_PAIRS = {
    frozenset(("kitchen", "bathroom")),
    frozenset(("master_bedroom", "guest_bedroom")),
    frozenset(("bathroom", "master_bedroom")),
    frozenset(("bathroom", "guest_bedroom")),
}


def type_pair(rec: dict[str, Any]) -> frozenset[str]:
    return frozenset(str(t) for t in rec.get("room_types", []))


def is_forbidden_door_rec(rec: dict[str, Any]) -> bool:
    return type_pair(rec) in FORBIDDEN_DOOR_TYPE_PAIRS


def room_type(plan: dict[str, Any], room_id: str) -> str:
    return str(base.room_by_id(plan, room_id).get("room_type", ""))


def room_area_m2_v16_21p(room: dict[str, Any]) -> float:
    x0, y0, x1, y1 = b(room)
    return round(max(0.0, x1 - x0) * max(0.0, y1 - y0), 5)


def rooms_geometrically_adjacent_v16_21p(a: dict[str, Any], bb: dict[str, Any]) -> bool:
    ax0, ay0, ax1, ay1 = b(a)
    bx0, by0, bx1, by1 = b(bb)
    for aedge, bedge in [(ax1, bx0), (bx1, ax0)]:
        if abs(aedge - bedge) <= ADJ_GAP_M and interval_overlap(ay0, ay1, by0, by1)[2] >= 0.50:
            return True
    for aedge, bedge in [(ay1, by0), (by1, ay0)]:
        if abs(aedge - bedge) <= ADJ_GAP_M and interval_overlap(ax0, ax1, bx0, bx1)[2] >= 0.50:
            return True
    return False


def room_has_balcony_access_v16_21p(plan: dict[str, Any], room_id: str) -> bool:
    rid = str(room_id)
    for rec in plan.get("topology_adjacencies", []) or []:
        ids = {str(v) for v in rec.get("room_ids", [])}
        types = {str(v) for v in rec.get("room_types", [])}
        if rid in ids and ("balcony" in ids or "balcony" in types):
            return True
    rooms = {str(room.get("room_id")): room for room in plan.get("rooms", [])}
    room = rooms.get(rid)
    if not room:
        return False
    for other in rooms.values():
        if str(other.get("room_type")) == "balcony" or str(other.get("room_id")) == "balcony":
            if rooms_geometrically_adjacent_v16_21p(room, other):
                return True
    return False


def normalize_master_guest_room_roles_v16_21p(plan: dict[str, Any]) -> dict[str, Any]:
    """Use residential convention: larger bedroom is master; area tie goes to balcony access."""
    out = copy.deepcopy(plan)
    bedrooms = [
        room for room in out.get("rooms", [])
        if str(room.get("room_id")) in {"master", "guest"}
        or str(room.get("room_type")) in {"master_bedroom", "guest_bedroom"}
    ]
    if len(bedrooms) < 2:
        return out

    ranked = sorted(
        bedrooms[:2],
        key=lambda room: (
            room_area_m2_v16_21p(room),
            1 if room_has_balcony_access_v16_21p(out, str(room.get("room_id"))) else 0,
        ),
        reverse=True,
    )
    master_old = str(ranked[0].get("room_id"))
    guest_old = str(ranked[1].get("room_id"))
    id_map = {master_old: "master", guest_old: "guest"}
    type_by_id = {"master": "master_bedroom", "guest": "guest_bedroom"}

    for room in out.get("rooms", []):
        old_id = str(room.get("room_id"))
        if old_id in id_map:
            new_id = id_map[old_id]
            room["room_id"] = new_id
            room["room_type"] = type_by_id[new_id]

    def remap_ids(values: list[Any]) -> list[str]:
        return [id_map.get(str(value), str(value)) for value in values]

    def remap_types_for_ids(values: list[Any], ids: list[str]) -> list[str]:
        if len(values) == len(ids):
            return [type_by_id.get(room_id, str(value)) for room_id, value in zip(ids, values)]
        return [str(value) for value in values]

    for key in ("topology_adjacencies", "doors"):
        for rec in out.get(key, []) or []:
            if isinstance(rec.get("room_ids"), list):
                new_ids = remap_ids(rec["room_ids"])
                rec["room_ids"] = new_ids
                if isinstance(rec.get("room_types"), list):
                    rec["room_types"] = remap_types_for_ids(rec["room_types"], new_ids)
            for id_key in ("door_id", "portal_id"):
                if rec.get(id_key):
                    parts = [id_map.get(part, part) for part in str(rec[id_key]).split("__")]
                    rec[id_key] = "__".join(parts)

    for window in out.get("windows", []) or []:
        old_id = str(window.get("room_id"))
        if old_id in id_map:
            new_id = id_map[old_id]
            window["room_id"] = new_id
            window["room_type"] = type_by_id[new_id]
            if window.get("window_id"):
                parts = [id_map.get(part, part) for part in str(window["window_id"]).split("__")]
                window["window_id"] = "__".join(parts)

    out["bedroom_role_policy_v16_21p"] = {
        "schema": "robohousegen.bedroom_role_policy.v16_21p",
        "rule": "larger_bedroom_is_master_area_tie_prefers_balcony_access",
        "master_source_room_id": master_old,
        "guest_source_room_id": guest_old,
    }
    return out


def other_room(rec: dict[str, Any], room_id: str) -> str | None:
    ids = rec.get("room_ids", [])
    if len(ids) != 2 or room_id not in ids:
        return None
    return ids[1] if ids[0] == room_id else ids[0]


def door_score(plan: dict[str, Any], rec: dict[str, Any], room_id: str) -> float:
    if rec.get("balcony_opening_suppressed_v16_21p"):
        return -1e9
    other = other_room(rec, room_id)
    if other is None:
        return -1e9
    rt = room_type(plan, room_id)
    ot = room_type(plan, other)
    pair = frozenset((rt, ot))
    if pair in FORBIDDEN_DOOR_TYPE_PAIRS:
        return -1e9
    if rec.get("open_connection"):
        return -1e9
    score = float(rec.get("overlap_len_m", 0.0))
    # Prefer normal circulation through living/dining. This prevents every geometric
    # adjacency from becoming a door cut, which was the v5 failure mode.
    if rt in PRIVATE_TYPES:
        if ot == "living_room":
            score += 100.0
        elif ot == "dining_room":
            score += 65.0
        else:
            score -= 100.0
    elif rt == "bathroom":
        if ot == "living_room":
            score += 95.0
        elif ot == "dining_room":
            score += 55.0
        else:
            score -= 120.0
    elif rt == "kitchen":
        if ot in {"living_room", "dining_room"}:
            score += 80.0
        else:
            score -= 120.0
    elif rt == "balcony":
        if ot in {"master_bedroom", "guest_bedroom", "living_room"}:
            score += 70.0
        elif ot == "dining_room":
            score += 45.0
        else:
            score -= 60.0
    else:
        # Public rooms do not request their own doors; private/service rooms attach
        # to them. Keep this low so public-public does not become a door accidentally.
        score -= 10.0
    # A short overlap leaves weird stub walls around the opening; down-rank it.
    if float(rec.get("overlap_len_m", 0.0)) < 1.25:
        score -= 35.0
    return score


def choose_door_adjacencies(plan: dict[str, Any], adjs: list[dict[str, Any]]) -> set[tuple[str, str]]:
    by_room: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for rec in adjs:
        if rec.get("open_connection") or rec.get("balcony_opening_suppressed_v16_21p") or is_forbidden_door_rec(rec):
            continue
        for rid in rec.get("room_ids", []):
            by_room[rid].append(rec)
    selected: set[tuple[str, str]] = set()

    def key_for(rec: dict[str, Any]) -> tuple[str, str]:
        a, b = rec["room_ids"]
        return tuple(sorted((a, b)))  # type: ignore[return-value]

    # First let each enclosed room pick one main circulation door. Public living/dining
    # may receive many doors, but bedrooms/bath/kitchen no longer get multiple cuts.
    for room in plan.get("rooms", []):
        rid = room["room_id"]
        rt = str(room.get("room_type", ""))
        if rt in PUBLIC_TYPES or rt in BALCONY_TYPES:
            continue
        # Kitchen is often open to living/dining; if it has such an open connection,
        # do not also punch a swing-door hole elsewhere.
        if rt == "kitchen":
            has_open_public = any(
                rec.get("open_connection") and rid in rec.get("room_ids", []) and room_type(plan, other_room(rec, rid) or "") in PUBLIC_TYPES
                for rec in adjs
            )
            if has_open_public:
                continue
        candidates = sorted(by_room.get(rid, []), key=lambda rec: door_score(plan, rec, rid), reverse=True)
        if candidates and door_score(plan, candidates[0], rid) > 0:
            selected.add(key_for(candidates[0]))

    selected_room_counts: defaultdict[str, int] = defaultdict(int)
    for a, b in selected:
        selected_room_counts[a] += 1
        selected_room_counts[b] += 1

    # Balcony may have one opening, but it must not create a second hole in a bedroom.
    # Prefer public-room access; otherwise only connect to a private room if that room
    # has no main access yet. This keeps every private/service room to one visible door cut.
    for room in plan.get("rooms", []):
        rid = room["room_id"]
        if str(room.get("room_type", "")) not in BALCONY_TYPES:
            continue
        candidates = sorted(by_room.get(rid, []), key=lambda rec: door_score(plan, rec, rid), reverse=True)
        chosen = None
        for rec in candidates:
            other = other_room(rec, rid)
            if other is None or door_score(plan, rec, rid) <= 0:
                continue
            ot = room_type(plan, other)
            if ot in PUBLIC_TYPES or selected_room_counts[other] == 0:
                chosen = rec
                break
        if chosen is not None:
            selected.add(key_for(chosen))
            a, b = key_for(chosen)
            selected_room_counts[a] += 1
            selected_room_counts[b] += 1
    return selected


def add_plan_topology(plan: dict[str, Any], *, include_windows: bool = True) -> dict[str, Any]:
    if not include_windows:
        plan['window_input_candidates'] = plan.pop('windows', [])
        plan['windows'] = []
    rooms = plan.get("rooms", [])
    source_open_pairs = {frozenset(pair) for pair in plan.get("open_room_type_pairs", [])}
    open_pairs = source_open_pairs | OPEN_TYPE_PAIRS
    raw_adjs: list[dict[str, Any]] = []
    seen: set[tuple[Any, ...]] = set()
    for i, ra in enumerate(rooms):
        ax0, ay0, ax1, ay1 = b(ra)
        for rb in rooms[i + 1:]:
            bx0, by0, bx1, by1 = b(rb)
            candidates = []
            for aedge, bedge in [(ax1, bx0), (bx1, ax0)]:
                gap = abs(aedge - bedge)
                lo, hi, ov = interval_overlap(ay0, ay1, by0, by1)
                if gap <= ADJ_GAP_M and ov >= 0.75:
                    candidates.append(("V", (aedge + bedge) / 2.0, lo, hi, ov, gap))
            for aedge, bedge in [(ay1, by0), (by1, ay0)]:
                gap = abs(aedge - bedge)
                lo, hi, ov = interval_overlap(ax0, ax1, bx0, bx1)
                if gap <= ADJ_GAP_M and ov >= 0.75:
                    candidates.append(("H", (aedge + bedge) / 2.0, lo, hi, ov, gap))
            if not candidates:
                continue
            orient, line, lo, hi, ov, gap = sorted(candidates, key=lambda item: (-item[4], item[5]))[0]
            key = tuple(sorted([ra["room_id"], rb["room_id"]])) + (orient, round(line, 2), round(lo, 2), round(hi, 2))
            if key in seen:
                continue
            seen.add(key)
            pair = frozenset([ra["room_type"], rb["room_type"]])
            open_connection = pair in open_pairs
            raw_adjs.append({
                "room_ids": [ra["room_id"], rb["room_id"]],
                "room_types": [ra["room_type"], rb["room_type"]],
                "wall_orientation": orient,
                "wall_line_m": round(line, 3),
                "overlap_interval_m": [round(lo, 3), round(hi, 3)],
                "overlap_len_m": round(ov, 3),
                "edge_gap_m": round(gap, 3),
                "open_connection": bool(open_connection),
            })

    select_primary_balcony_openings_v16_21p(raw_adjs)
    selected = choose_door_adjacencies(plan, raw_adjs)

    def _door_key_for(rec: dict[str, Any]) -> tuple[str, str]:
        a, bb = rec["room_ids"]
        return tuple(sorted((a, bb)))  # type: ignore[return-value]

    # V15.3: Astra/VLM caught scenes where the master bedroom was geometrically
    # adjacent to public circulation but remained sealed by a solid wall.  After
    # the normal circulation graph picks doors, force every enclosed private/service
    # room to have at least one usable access door if any adjacency span permits it.
    for room in rooms:
        rid = str(room.get("room_id"))
        rt = str(room.get("room_type", ""))
        if rt in PUBLIC_TYPES or rt in BALCONY_TYPES:
            continue
        if any(rid in key for key in selected):
            continue
        room_recs = [rec for rec in raw_adjs if rid in rec.get("room_ids", []) and not rec.get("open_connection") and not rec.get("balcony_opening_suppressed_v16_21p") and not is_forbidden_door_rec(rec) and float(rec.get("overlap_len_m", 0.0)) >= 0.74]
        if not room_recs:
            continue
        def forced_score(rec: dict[str, Any]) -> float:
            other = other_room(rec, rid)
            ot = room_type(plan, other or "")
            score = float(rec.get("overlap_len_m", 0.0))
            if ot in PUBLIC_TYPES:
                score += 200.0
            elif ot in SERVICE_TYPES:
                score -= 60.0
            elif ot in PRIVATE_TYPES:
                score -= 90.0
            return score
        selected.add(_door_key_for(sorted(room_recs, key=forced_score, reverse=True)[0]))

    adjs: list[dict[str, Any]] = []
    doors: list[dict[str, Any]] = []
    for rec in raw_adjs:
        rec = dict(rec)
        ids = rec["room_ids"]
        pair_key = tuple(sorted(ids))
        if rec.get("open_connection"):
            lo, hi = [float(v) for v in rec["overlap_interval_m"]]
            is_balcony_opening = is_balcony_connection_rec_v16_21p(rec)
            interval = balcony_portal_interval_v16_21p(lo, hi) if is_balcony_opening else fixed_residential_portal_interval_v16_21p(lo, hi)
            if interval is not None:
                o0, o1 = interval
                clear_width = round(max(0.0, o1 - o0), 3)
                rec["open_interval_m"] = [round(o0, 3), round(o1, 3)]
                rec["clear_width_m"] = clear_width
                rec["opening_height_m"] = round(float(DOOR_HEIGHT_M), 3)
                rec["head_height_m"] = round(float(DOOR_HEIGHT_M), 3)
                rec["sill_height_m"] = 0.0
                if is_balcony_opening:
                    rec["balcony_side_clearance_m"] = round(float(BALCONY_PORTAL_SIDE_CLEARANCE_M), 3)
                    rec["connection_kind"] = "balcony_open_connection_side_clearance_450mm"
            else:
                rec["portal_contract_violation_v16_21p"] = {
                    "kind": "balcony_overlap_too_short_for_450mm_side_clearance_portal" if is_balcony_opening else "open_connection_overlap_too_short_for_one_meter_portal",
                    "required_width_m": round(float(DOOR_WIDTH_M), 3),
                    "available_overlap_m": round(max(0.0, hi - lo), 3),
                }
            if not rec.get("connection_kind"):
                rec["connection_kind"] = "open_public_connection"
        elif rec.get("balcony_opening_suppressed_v16_21p"):
            rec["connection_kind"] = rec.get("connection_kind", "solid_wall_suppressed_balcony_adjacency_v16_21p")
        elif is_forbidden_door_rec(rec):
            rec["connection_kind"] = "solid_wall_forbidden_service_private_pair"
        elif pair_key in selected and float(rec.get("overlap_len_m", 0.0)) >= 0.74:
            lo, hi = [float(v) for v in rec["overlap_interval_m"]]
            interval = fixed_residential_portal_interval_v16_21p(lo, hi)
            if interval is not None:
                d0, d1 = interval
                rec["door_interval_m"] = [round(d0, 3), round(d1, 3)]
                door = {
                    "door_id": f"door__{ids[0]}__{ids[1]}",
                    "room_ids": ids,
                    "room_types": rec["room_types"],
                    "wall_orientation": rec["wall_orientation"],
                    "wall_line_m": rec["wall_line_m"],
                    "door_interval_m": rec["door_interval_m"],
                    "door_width_m": round(float(DOOR_WIDTH_M), 3),
                    "door_height_m": round(float(DOOR_HEIGHT_M), 3),
                    "opening_height_m": round(float(DOOR_HEIGHT_M), 3),
                    "head_height_m": round(float(DOOR_HEIGHT_M), 3),
                    "sill_height_m": 0.0,
                    "source": "circulation_graph_selected_v8",
                }
                doors.append(door)
                rec["door_id"] = door["door_id"]
                rec["connection_kind"] = "selected_single_room_access"
            else:
                rec["portal_contract_violation_v16_21p"] = {
                    "kind": "door_overlap_too_short_for_one_meter_portal",
                    "required_width_m": round(float(DOOR_WIDTH_M), 3),
                    "available_overlap_m": round(max(0.0, hi - lo), 3),
                }
                rec["connection_kind"] = "solid_wall_short_overlap"
        else:
            rec["connection_kind"] = "solid_wall_no_door"
        adjs.append(rec)

    plan["topology_adjacencies"] = adjs
    plan["doors"] = doors
    plan["wall_generation"] = {
        "method": "merged_bbox_adjacency_single_shared_wall_v8_circulation_graph",
        "adjacency_gap_tolerance_m": ADJ_GAP_M,
        "default_door_width_m": DOOR_WIDTH_M,
        "default_door_height_m": DOOR_HEIGHT_M,
        "door_policy": "door cuts selected by circulation graph; bedrooms/bath/kitchen get one main access; forbidden bedroom-bedroom and kitchen-bath cuts are kept as solid walls",
    }
    add_exterior_entry_door(plan)
    if include_windows:
        add_exterior_windows(plan)
    return plan


RPLAN_REQUIRED_ROOM_TYPES_V16_12 = {
    "kitchen",
    "dining_room",
    "living_room",
    "bathroom",
    "master_bedroom",
    "guest_bedroom",
    "balcony",
}
RPLAN_TOPOLOGY_SCORE_WEIGHTS_V16_12 = {
    "required_room_set": 1.0,
    "public_adjacency": 2.0,
    "privacy_access": 2.2,
    "service_access": 1.8,
    "balcony_boundary": 1.0,
    "compact_connectivity": 1.5,
    "living_media_wall_feasibility": 1.5,
}


def _rplan_topology_snapshot_v16_12(plan: dict[str, Any]) -> dict[str, Any]:
    if isinstance(plan.get("topology_adjacencies"), list) and isinstance(plan.get("doors"), list):
        return copy.deepcopy(plan)
    return add_plan_topology(copy.deepcopy(plan))


def _rplan_type_pair_v16_12(values: list[str] | tuple[str, ...]) -> frozenset[str]:
    return frozenset(str(value) for value in values if value is not None)


def _rplan_room_type_map_v16_12(plan: dict[str, Any]) -> dict[str, str]:
    return {str(room.get("room_id")): str(room.get("room_type", "")) for room in plan.get("rooms", [])}


def _rplan_active_edges_v16_12(plan: dict[str, Any], adjs: list[dict[str, Any]], doors: list[dict[str, Any]]) -> set[frozenset[str]]:
    door_pairs = {
        frozenset(str(room_id) for room_id in door.get("room_ids", []) if room_id is not None)
        for door in doors
        if len(door.get("room_ids", [])) == 2
    }
    active: set[frozenset[str]] = set(door_pairs)
    for adj in adjs:
        room_ids = [str(room_id) for room_id in adj.get("room_ids", []) if room_id is not None]
        if len(room_ids) != 2:
            continue
        pair = frozenset(room_ids)
        if adj.get("open_connection") or adj.get("door_id") or adj.get("connection_kind") == "selected_single_room_access":
            active.add(pair)
    return active


def _rplan_type_pairs_from_edges_v16_12(
    room_types: dict[str, str],
    edges: set[frozenset[str]],
) -> set[frozenset[str]]:
    pairs: set[frozenset[str]] = set()
    for edge in edges:
        if len(edge) != 2:
            continue
        types = [room_types.get(room_id, "") for room_id in edge]
        if all(types):
            pairs.add(frozenset(types))
    return pairs


def living_media_wall_feasibility_v16_16(plan: dict[str, Any]) -> dict[str, Any]:
    snapshot = _rplan_topology_snapshot_v16_12(plan)
    try:
        room = base.room_by_id(snapshot, "living")
    except Exception:
        return {
            "score": 0.0,
            "best_overlap_area_m2": 999.0,
            "best_side": None,
            "candidates": [],
            "issue_id": "living_room_missing_for_media_wall",
        }
    media_dims = FIXED_ASSET_DIMS["media_console"]
    candidates: list[dict[str, Any]] = []
    for side in ["N", "S", "E", "W"]:
        anchor = media_wall_anchor_avoiding_windows(snapshot, room, "living", side, media_dims, wall_back_inset(media_dims[1]))
        source = "solid_wall_segment"
        if anchor is None:
            anchor = slot_wall_anchor(room, side, wall_back_inset(media_dims[1]))
            source = "fallback_center"
        door_overlap, open_overlap = wall_anchor_keepout_overlap_v16_15(
            snapshot,
            "living",
            (float(anchor[0]), float(anchor[1])),
            media_dims,
            float(anchor[2]),
            clearance=0.018,
        )
        total_overlap = max(0.0, float(door_overlap)) + max(0.0, float(open_overlap))
        candidates.append({
            "side": side,
            "anchor": [round(float(anchor[0]), 4), round(float(anchor[1]), 4), round(float(anchor[2]), 4)],
            "source": source,
            "door_overlap_area_m2": round(float(door_overlap), 5),
            "open_overlap_area_m2": round(float(open_overlap), 5),
            "total_overlap_area_m2": round(total_overlap, 5),
        })
    best = min(candidates, key=lambda item: (float(item["total_overlap_area_m2"]), float(item["open_overlap_area_m2"]), float(item["door_overlap_area_m2"]))) if candidates else None
    best_overlap = float(best["total_overlap_area_m2"]) if best else 999.0
    score = round(max(0.0, min(10.0, 10.0 * (1.0 - best_overlap / 0.18))), 3)
    issue_id = None if best_overlap <= 0.03 else "living_media_wall_no_clear_portal_safe_candidate"
    return {
        "score": score,
        "best_overlap_area_m2": round(best_overlap, 5),
        "best_side": best.get("side") if best else None,
        "candidates": candidates,
        "issue_id": issue_id,
    }


def score_rplan_topology_v16_12(plan: dict[str, Any]) -> dict[str, Any]:
    snapshot = _rplan_topology_snapshot_v16_12(plan)
    rooms = snapshot.get("rooms", []) or []
    room_types = _rplan_room_type_map_v16_12(snapshot)
    adjs = [adj for adj in snapshot.get("topology_adjacencies", []) if isinstance(adj, dict)]
    doors = [door for door in snapshot.get("doors", []) if isinstance(door, dict)]
    internal_doors = [door for door in doors if len(door.get("room_ids", [])) == 2]
    active_edges = _rplan_active_edges_v16_12(snapshot, adjs, doors)
    active_type_pairs = _rplan_type_pairs_from_edges_v16_12(room_types, active_edges)
    issue_kinds: list[str] = []
    room_types_present = set(room_types.values())
    missing_room_types = sorted(RPLAN_REQUIRED_ROOM_TYPES_V16_12 - room_types_present)

    required_room_score = round(
        10.0 * len(RPLAN_REQUIRED_ROOM_TYPES_V16_12 & room_types_present) / max(1, len(RPLAN_REQUIRED_ROOM_TYPES_V16_12)),
        3,
    )
    if missing_room_types:
        issue_kinds.append("missing_required_room_type")

    expected_public_pairs = [
        frozenset(("living_room", "dining_room")),
        frozenset(("dining_room", "kitchen")),
    ]
    public_hits = sum(1 for pair in expected_public_pairs if pair in active_type_pairs)
    public_score = round(10.0 * public_hits / len(expected_public_pairs), 3)
    if public_hits < len(expected_public_pairs):
        issue_kinds.append("missing_public_adjacency")

    door_type_pairs = [
        _rplan_type_pair_v16_12(tuple(str(value) for value in door.get("room_types", [])))
        if door.get("room_types")
        else _rplan_type_pair_v16_12(tuple(room_types.get(str(room_id), "") for room_id in door.get("room_ids", [])))
        for door in internal_doors
    ]
    door_type_pairs = [pair for pair in door_type_pairs if len(pair) == 2]
    private_door_counts: defaultdict[str, int] = defaultdict(int)
    for door, pair in zip(internal_doors, door_type_pairs):
        for room_id in door.get("room_ids", []):
            room_type_value = room_types.get(str(room_id), "")
            if room_type_value in PRIVATE_TYPES:
                private_door_counts[room_type_value] += 1

    hard_reject = False
    privacy_score = 10.0
    for private_type in sorted(PRIVATE_TYPES):
        count = private_door_counts.get(private_type, 0)
        if count > 1:
            issue_kinds.append("private_room_multiple_access_doors")
            privacy_score -= 3.0 * (count - 1)
    for pair in door_type_pairs:
        if pair == frozenset(("master_bedroom", "guest_bedroom")):
            issue_kinds.append("direct_private_private_door")
            hard_reject = True
        if pair & PRIVATE_TYPES and pair & {"kitchen"}:
            issue_kinds.append("direct_private_service_door")
            privacy_score -= 3.0
    privacy_score = round(max(0.0, min(10.0, privacy_score)), 3)

    bathroom_count = sum(1 for pair in door_type_pairs if "bathroom" in pair)
    service_score = 10.0 if bathroom_count == 1 else 7.0 if bathroom_count > 1 else 0.0
    if bathroom_count == 0:
        issue_kinds.append("service_room_without_access")
    elif bathroom_count > 1:
        issue_kinds.append("service_room_multiple_access_doors")
    for pair in door_type_pairs:
        if "bathroom" in pair and pair & {"dining_room", "kitchen"}:
            issue_kinds.append("direct_service_public_door")
            service_score -= 4.0
    if not (frozenset(("dining_room", "kitchen")) in active_type_pairs or frozenset(("living_room", "kitchen")) in active_type_pairs):
        issue_kinds.append("kitchen_without_public_adjacency")
        service_score -= 3.0
    service_score = round(max(0.0, min(10.0, service_score)), 3)

    balcony_adjs = [
        adj for adj in adjs
        if "balcony" in _rplan_type_pair_v16_12(tuple(str(value) for value in adj.get("room_types", [])))
    ]
    balcony_score = 10.0 if balcony_adjs else 0.0
    if not balcony_adjs:
        issue_kinds.append("balcony_without_boundary")
    for adj in balcony_adjs:
        pair = _rplan_type_pair_v16_12(tuple(str(value) for value in adj.get("room_types", [])))
        if pair & PRIVATE_TYPES and adj.get("open_connection"):
            issue_kinds.append("open_private_balcony_boundary")
            balcony_score -= 4.0
        if pair == frozenset(("balcony", "dining_room")):
            issue_kinds.append("balcony_directly_connected_to_dining")
            balcony_score -= 3.0
        if pair == frozenset(("balcony", "kitchen")) or pair == frozenset(("balcony", "bathroom")):
            issue_kinds.append("balcony_connected_to_service_room")
            balcony_score -= 5.0
    balcony_score = round(max(0.0, min(10.0, balcony_score)), 3)

    room_id_by_type: defaultdict[str, list[str]] = defaultdict(list)
    for room_id, room_type_value in room_types.items():
        room_id_by_type[room_type_value].append(room_id)
    required_room_ids = {
        room_id
        for room_type_value in RPLAN_REQUIRED_ROOM_TYPES_V16_12
        for room_id in room_id_by_type.get(room_type_value, [])
    }
    living_ids = set(room_id_by_type.get("living_room", []))
    graph: defaultdict[str, set[str]] = defaultdict(set)
    for edge in active_edges:
        if len(edge) != 2:
            continue
        left, right = tuple(edge)
        graph[left].add(right)
        graph[right].add(left)
    reached: set[str] = set()
    frontier = list(living_ids)
    while frontier:
        current = frontier.pop()
        if current in reached:
            continue
        reached.add(current)
        frontier.extend(sorted(graph.get(current, set()) - reached))
    connectivity_score = round(10.0 * len(required_room_ids & reached) / max(1, len(required_room_ids)), 3)
    if required_room_ids - reached:
        issue_kinds.append("required_room_not_reachable_from_living")
    media_wall_feasibility = living_media_wall_feasibility_v16_16(snapshot)
    media_wall_score = float(media_wall_feasibility.get("score", 0.0))
    if media_wall_feasibility.get("issue_id"):
        issue_kinds.append(str(media_wall_feasibility["issue_id"]))

    component_scores = {
        "required_room_set": required_room_score,
        "public_adjacency": public_score,
        "privacy_access": privacy_score,
        "service_access": service_score,
        "balcony_boundary": balcony_score,
        "compact_connectivity": connectivity_score,
        "living_media_wall_feasibility": media_wall_score,
    }
    total_weight = sum(RPLAN_TOPOLOGY_SCORE_WEIGHTS_V16_12.values())
    weighted_score = round(
        sum(component_scores[key] * RPLAN_TOPOLOGY_SCORE_WEIGHTS_V16_12[key] for key in component_scores) / max(1e-6, total_weight),
        3,
    )
    door_summary = {
        "internal_door_count": len(internal_doors),
        "exterior_door_count": len(doors) - len(internal_doors),
        "room_door_counts": dict(sorted(private_door_counts.items())),
        "door_type_pairs": [sorted(pair) for pair in door_type_pairs],
    }
    adjacency_summary = {
        "adjacency_count": len(adjs),
        "active_edge_count": len(active_edges),
        "active_type_pairs": [sorted(pair) for pair in sorted(active_type_pairs, key=lambda value: sorted(value))],
        "required_room_types": sorted(RPLAN_REQUIRED_ROOM_TYPES_V16_12),
        "missing_room_types": missing_room_types,
    }
    return {
        "schema": "robohousegen.rplan_topology_score.v16_12",
        "plan_id": snapshot.get("plan_id") or snapshot.get("rplan_source_file") or "unnamed_rplan",
        "score": weighted_score,
        "hard_reject": hard_reject or bool(missing_room_types),
        "component_scores": component_scores,
        "weights": dict(RPLAN_TOPOLOGY_SCORE_WEIGHTS_V16_12),
        "issue_kinds": sorted(set(issue_kinds)),
        "door_summary": door_summary,
        "adjacency_summary": adjacency_summary,
        "media_wall_feasibility": media_wall_feasibility,
    }


def select_rplan_plans_v16_12(
    plans: list[dict[str, Any]],
    *,
    start_index: int,
    scene_count: int,
    candidate_count: int,
    sampling_policy: str = 'legacy_window',
    seed: int = 0,
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    if not plans:
        raise ValueError("RPLAN topology filter requires at least one plan")
    count = max(1, min(int(candidate_count), len(plans)))
    selected_plans: list[dict[str, Any]] = []
    scene_reports: list[dict[str, Any]] = []
    used_plan_indices: set[int] = set()
    selected_plan_use_counts: dict[int, int] = defaultdict(int)
    rng = random.Random(seed)
    random_indices = list(range(len(plans)))
    if sampling_policy == 'qualified_random':
        rng.shuffle(random_indices)
    elif sampling_policy not in {'legacy_window','indexed_quality'}:
        raise ValueError('Unknown RPLAN sampling policy')
    score_cache = {}
    def score_at(index):
        if index not in score_cache:
            score_cache[index] = score_rplan_topology_v16_12(plans[index])
            if os.environ.get('RHG_DOOR_INSTALLATION_POLICY', 'qualified_floorplans_v1') != 'legacy':
                from real_assets.floorplan_exclusions import exclusion
                rejected = exclusion(plans[index])
                if rejected:
                    score_cache[index]['hard_reject'] = True
                    score_cache[index]['issue_kinds'] = sorted(set(score_cache[index]['issue_kinds'] + ['floorplan_excluded_' + rejected['source_id']]))
                    score_cache[index]['exclusion'] = rejected
        return score_cache[index]
    for scene_index in range(max(0, int(scene_count))):
        candidate_indices = [
            (int(start_index) + scene_index * count + offset) % len(plans)
            for offset in range(count)
        ]
        if sampling_policy == 'qualified_random':
            candidate_indices = [random_indices[(scene_index*count+offset) % len(plans)] for offset in range(count)]
            if not any(index not in used_plan_indices and not score_at(index).get('hard_reject') for index in candidate_indices):
                for index in random_indices:
                    if index not in candidate_indices:
                        candidate_indices.append(index)
                    if index not in used_plan_indices and not score_at(index).get('hard_reject'):
                        break
        candidate_reports: list[dict[str, Any]] = []
        scored_candidates: list[tuple[int, dict[str, Any]]] = []
        for offset, plan_index in enumerate(candidate_indices):
            score = score_at(plan_index)
            already_selected = plan_index in used_plan_indices
            candidate_report = {
                "candidate_offset": offset,
                "plan_index": plan_index,
                "plan_id": score.get("plan_id"),
                "score": score.get("score"),
                "hard_reject": score.get("hard_reject"),
                "already_selected_in_batch": already_selected,
                "issue_kinds": score.get("issue_kinds"),
                "component_scores": score.get("component_scores"),
                "media_wall_feasibility": score.get("media_wall_feasibility"),
            }
            candidate_reports.append(candidate_report)
            scored_candidates.append((plan_index, score))
        eligible = [(index, score) for index, score in scored_candidates if not score.get("hard_reject")]
        if not eligible and (sampling_policy != 'legacy_window' or any(score.get('exclusion') for _, score in scored_candidates)):
            raise ValueError('No qualified RPLAN floor plan satisfies the hard topology constraints')
        pool = eligible or scored_candidates
        min_reuse_count = min(selected_plan_use_counts.get(index, 0) for index, _score in pool)
        least_used_pool = [
            (index, score)
            for index, score in pool
            if selected_plan_use_counts.get(index, 0) == min_reuse_count
        ]
        pool = least_used_pool
        if sampling_policy == 'qualified_random':
            best_score = max(float(score.get('score',0)) for _,score in pool)
            quality_pool = [(index,score) for index,score in pool if float(score.get('score',0)) >= best_score*.9]
            selected_index,selected_score = rng.choices(quality_pool,weights=[max(.001,float(score.get('score',0)))**4 for _,score in quality_pool],k=1)[0]
        else:
            selected_index, selected_score = max(pool, key=lambda item: float(item[1].get("score", 0.0)))
        selected_repeat_index = selected_plan_use_counts.get(selected_index, 0)
        selected_plan_use_counts[selected_index] = selected_repeat_index + 1
        used_plan_indices.add(selected_index)
        selected_plan = rplan_batch_variant_v16_21p(plans[selected_index], selected_repeat_index)
        selected_from_unused_pool = selected_repeat_index == 0
        selected_plan["rplan_topology_filter_v16_12"] = {
            "enabled": True,
            "candidate_count": count,
            "start_index": int(start_index),
            "scene_index": scene_index,
            "selected_plan_index": selected_index,
            "selected_plan_id": selected_score.get("plan_id"),
            "selected_from_unused_pool": selected_from_unused_pool,
            "selected_repeat_index": selected_repeat_index,
            "selected_variant_kind": (selected_plan.get("rplan_batch_variant_v16_21p") or {}).get("kind"),
            "selected_score": selected_score,
            "sampling_policy":sampling_policy,
            "sampling_seed":seed if sampling_policy == 'qualified_random' else None,
            "candidate_summaries": candidate_reports,
        }
        selected_plans.append(selected_plan)
        scene_reports.append({
            "scene_index": scene_index,
            "candidate_indices": candidate_indices,
            "candidates": candidate_reports,
            "selected_plan_index": selected_index,
            "selected_plan_id": selected_score.get("plan_id"),
            "selected_repeat_index": selected_repeat_index,
            "selected_variant_kind": (selected_plan.get("rplan_batch_variant_v16_21p") or {}).get("kind"),
            "selected_score": selected_score.get("score"),
        })
    return selected_plans, {
        "schema": "robohousegen.rplan_topology_filter.v16_12",
        "enabled": True,
        "source_plan_count": len(plans),
        "start_index": int(start_index),
        "candidate_count": count,
        "scene_count": int(scene_count),
        "sampling_policy":sampling_policy,
        "sampling_seed":seed if sampling_policy == 'qualified_random' else None,
        "unique_selected_plan_count": len({item["selected_plan_index"] for item in scene_reports}),
        "variant_selected_plan_count": sum(1 for item in scene_reports if item.get("selected_repeat_index", 0) > 0),
        "scenes": scene_reports,
    }


def add_exterior_entry_door(plan: dict[str, Any]) -> None:
    """Add one explicit apartment entrance on a public room exterior wall.

    RPLAN samples encode room boxes and internal adjacencies, but this test chain
    needs an auditable real-home entrance. Prefer the dining-room north exterior
    wall because it is public circulation and does not conflict with the living
    TV wall/sofa group in the current seed.
    """
    if any(d.get("exterior") or "exterior" in d.get("room_types", []) for d in plan.get("doors", [])):
        return
    rooms = {r.get("room_id"): r for r in plan.get("rooms", [])}
    for rid in ["dining", "living"]:
        room = rooms.get(rid)
        if not room:
            continue
        x0, y0, x1, y1 = b(room)
        candidates = [
            ("H", y1, x0, x1, "N"),
            ("H", y0, x0, x1, "S"),
            ("V", x0, y0, y1, "W"),
            ("V", x1, y0, y1, "E"),
        ]
        # Remove edges already used by open/internal adjacencies.
        used: list[tuple[str, float, float, float]] = []
        for adj in plan.get("topology_adjacencies", []):
            if rid not in adj.get("room_ids", []):
                continue
            used.append((str(adj.get("wall_orientation")), float(adj.get("wall_line_m", 0.0)), float(adj.get("overlap_interval_m", [0, 0])[0]), float(adj.get("overlap_interval_m", [0, 0])[1])))
        for orient, line, lo, hi, side in candidates:
            length = hi - lo
            if length < 1.35:
                continue
            if any(uo == orient and abs(ul - line) < 0.18 and interval_overlap(lo, hi, ulo, uhi)[2] > 0.03 for uo, ul, ulo, uhi in used):
                continue
            # Place toward one end to avoid central dining/living furniture.
            mid = lo + min(max(0.72, length * 0.28), length - 0.72)
            width = round(float(DOOR_WIDTH_M), 3)
            d0 = round(mid - width / 2.0, 3)
            d1 = round(mid + width / 2.0, 3)
            if d0 < lo or d1 > hi:
                interval = fixed_residential_portal_interval_v16_21p(lo, hi)
                if interval is None:
                    continue
                d0, d1 = interval
            if round(d1 - d0, 3) != round(float(DOOR_WIDTH_M), 3):
                continue
            door = {
                "door_id": f"door__entry__{rid}",
                "room_ids": [rid],
                "room_types": [room_type(plan, rid), "exterior"],
                "wall_orientation": orient,
                "wall_line_m": round(line, 3),
                "door_interval_m": [round(d0, 3), round(d1, 3)],
                "door_width_m": round(float(DOOR_WIDTH_M), 3),
                "door_height_m": round(float(DOOR_HEIGHT_M), 3),
                "opening_height_m": round(float(DOOR_HEIGHT_M), 3),
                "head_height_m": round(float(DOOR_HEIGHT_M), 3),
                "sill_height_m": 0.0,
                "source": "v14_3_public_exterior_entry",
                "exterior": True,
                "connection_kind": "exterior_entry_door",
                "side": side,
            }
            plan.setdefault("doors", []).append(door)
            return


def main_balcony_opening_rec_for_room_v16_21p(plan: dict[str, Any], room_id: str) -> dict[str, Any] | None:
    best: dict[str, Any] | None = None
    best_width = 0.0
    for adj in plan.get("topology_adjacencies", []):
        if not adj.get("open_connection"):
            continue
        if str(room_id) not in {str(v) for v in adj.get("room_ids", [])}:
            continue
        if not is_balcony_connection_rec_v16_21p(adj):
            continue
        interval = adj.get("open_interval_m") or adj.get("overlap_interval_m")
        if not interval or len(interval) < 2:
            continue
        lo, hi = [float(v) for v in interval]
        width = round(max(0.0, hi - lo), 3)
        if width >= 0.72 and width > best_width:
            best_width = width
            best = adj
    return best


def balcony_opening_width_for_room_v16_21p(plan: dict[str, Any], room_id: str) -> float | None:
    rec = main_balcony_opening_rec_for_room_v16_21p(plan, room_id)
    if not rec:
        return None
    interval = rec.get("open_interval_m") or rec.get("overlap_interval_m")
    if not interval or len(interval) < 2:
        return None
    lo, hi = [float(v) for v in interval]
    width = round(max(0.0, hi - lo), 3)
    return width if width >= 0.72 else None


def used_wall_intervals_by_room_v16_21p(plan: dict[str, Any]) -> dict[str, list[tuple[str, float, float, float]]]:
    used_by_room: dict[str, list[tuple[str, float, float, float]]] = defaultdict(list)
    for adj in plan.get("topology_adjacencies", []):
        orient = str(adj.get("wall_orientation"))
        line = float(adj.get("wall_line_m", 0.0))
        lo, hi = [float(v) for v in adj.get("overlap_interval_m", [0, 0])]
        for rid in adj.get("room_ids", []):
            used_by_room[str(rid)].append((orient, line, lo, hi))
    for door in plan.get("doors", []):
        orient = str(door.get("wall_orientation"))
        line = float(door.get("wall_line_m", 0.0))
        lo, hi = [float(v) for v in door.get("door_interval_m", [0, 0])]
        for rid in door.get("room_ids", []):
            used_by_room[str(rid)].append((orient, line, lo, hi))
    return used_by_room


def room_edge_defs_v16_21p(room: dict[str, Any]) -> dict[str, tuple[str, float, float, float]]:
    x0, y0, x1, y1 = b(room)
    return {
        "S": ("H", y0, x0, x1),
        "N": ("H", y1, x0, x1),
        "W": ("V", x0, y0, y1),
        "E": ("V", x1, y0, y1),
    }


def wall_side_is_used_v16_21p(
    used_by_room: dict[str, list[tuple[str, float, float, float]]],
    room_id: str,
    orient: str,
    line: float,
    lo: float,
    hi: float,
) -> bool:
    for uo, ul, ulo, uhi in used_by_room.get(str(room_id), []):
        if uo == orient and abs(ul - line) < 0.28 and interval_overlap(lo, hi, ulo, uhi)[2] > 0.03:
            return True
    return False


def free_window_interval_on_wall_side_v16_21p(
    used_by_room: dict[str, list[tuple[str, float, float, float]]],
    room_id: str,
    orient: str,
    line: float,
    lo: float,
    hi: float,
    width: float,
    *,
    margin: float,
    allow_shrink: bool,
) -> tuple[float, float] | None:
    """Find a window interval on the unused part of a partially occupied wall side."""

    def quantized_interval(center_m: float, width_m: float, seg_lo_m: float, seg_hi_m: float) -> tuple[float, float]:
        width_q = round(float(width_m), 3)
        left = round(float(center_m) - width_q / 2.0, 3)
        right = round(left + width_q, 3)
        if right > float(seg_hi_m) + 1e-6:
            right = round(float(seg_hi_m), 3)
            left = round(right - width_q, 3)
        if left < float(seg_lo_m) - 1e-6:
            left = round(float(seg_lo_m), 3)
            right = round(left + width_q, 3)
        return left, right

    usable_lo = float(lo) + float(margin)
    usable_hi = float(hi) - float(margin)
    if usable_hi - usable_lo < 0.72:
        return None
    blocked: list[tuple[float, float]] = []
    for uo, ul, ulo, uhi in used_by_room.get(str(room_id), []):
        if uo != orient or abs(float(ul) - float(line)) >= 0.28:
            continue
        overlap_lo, overlap_hi, overlap = interval_overlap(float(lo), float(hi), float(ulo), float(uhi))
        if overlap <= 0.03:
            continue
        blocked.append((
            max(usable_lo, overlap_lo - float(margin)),
            min(usable_hi, overlap_hi + float(margin)),
        ))
    blocked.sort()
    free_segments: list[tuple[float, float]] = []
    cursor = usable_lo
    for block_lo, block_hi in blocked:
        if block_lo > cursor:
            free_segments.append((cursor, block_lo))
        cursor = max(cursor, block_hi)
    if cursor < usable_hi:
        free_segments.append((cursor, usable_hi))
    free_segments = [segment for segment in free_segments if segment[1] - segment[0] >= 0.72]
    if not free_segments:
        return None
    requested_width = float(width)
    for seg_lo, seg_hi in sorted(free_segments, key=lambda segment: segment[1] - segment[0], reverse=True):
        seg_len = seg_hi - seg_lo
        actual_width = min(requested_width, seg_len) if allow_shrink else requested_width
        if actual_width < 0.72 or actual_width > seg_len + 1e-6:
            continue
        center = (seg_lo + seg_hi) / 2.0
        return quantized_interval(center, actual_width, seg_lo, seg_hi)
    return None


def balcony_window_preferred_sides_v16_21p(plan: dict[str, Any], room_id: str) -> list[str]:
    rec = main_balcony_opening_rec_for_room_v16_21p(plan, room_id)
    if not rec:
        return ["E", "N", "S", "W"]
    if str(rec.get("wall_orientation")) == "H":
        return ["S", "N", "E", "W"]
    return ["E", "W", "N", "S"]


def apartment_bounds_v16_21p(plan: dict[str, Any]) -> tuple[float, float, float, float] | None:
    rooms = [room for room in plan.get("rooms", []) if isinstance(room.get("bounds_m"), list)]
    if not rooms:
        return None
    boxes = [b(room) for room in rooms]
    return min(box[0] for box in boxes), min(box[1] for box in boxes), max(box[2] for box in boxes), max(box[3] for box in boxes)


def bedroom_window_ids_v1(plan: dict[str, Any]) -> list[str]:
    """Rooms that follow the bedroom window rules: master, guest and every further bedroom of the plan (bedroom_3 ... of a type that
    contains "bedroom", the id and type task_scene_setup.residential_plan gives a third bedroom)."""
    further = sorted(
        str(r.get("room_id")) for r in plan.get("rooms", [])
        if str(r.get("room_id")).startswith("bedroom_") and "bedroom" in str(r.get("room_type", ""))
    )
    return ["master", "guest", *further]


def bedroom_window_preferred_sides_v16_21p(plan: dict[str, Any], room_id: str) -> list[str]:
    """Prefer the bedroom's actual south/north exterior face for daylight windows."""
    try:
        room = base.room_by_id(plan, room_id)
    except Exception:
        return ["S", "N", "E", "W"]
    bounds = apartment_bounds_v16_21p(plan)
    if bounds is None:
        return ["S", "N", "E", "W"]
    _, home_y0, _, home_y1 = bounds
    x0, y0, x1, y1 = b(room)
    height = max(0.01, home_y1 - home_y0)
    eps = max(0.12, height * 0.04)
    touches_south = abs(y0 - home_y0) <= eps
    touches_north = abs(y1 - home_y1) <= eps
    if touches_south and not touches_north:
        return ["S", "N", "E", "W"]
    if touches_north and not touches_south:
        return ["N", "S", "E", "W"]
    room_cy = (y0 + y1) / 2.0
    home_cy = (home_y0 + home_y1) / 2.0
    return ["S", "N", "E", "W"] if room_cy <= home_cy else ["N", "S", "E", "W"]


def exterior_window_interval_for_width_v16_21p(
    plan: dict[str, Any],
    room_id: str,
    width: float,
    preferred_sides: list[str],
    *,
    margin: float = 0.22,
) -> tuple[str, str, float, float, float] | None:
    rooms = {str(r.get("room_id")): r for r in plan.get("rooms", [])}
    room = rooms.get(str(room_id))
    if not room:
        return None
    used_by_room = used_wall_intervals_by_room_v16_21p(plan)
    for side in preferred_sides:
        orient, line, lo, hi = room_edge_defs_v16_21p(room)[side]
        interval = free_window_interval_on_wall_side_v16_21p(
            used_by_room,
            room_id,
            orient,
            line,
            lo,
            hi,
            float(width),
            margin=margin,
            allow_shrink=False,
        )
        if interval is None:
            continue
        w0, w1 = interval
        from bed_head_window_contract import bed_window_candidate_allowed
        if not bed_window_candidate_allowed(plan,{'window_id':f'window__{room_id}__{side.lower()}',
                'room_id':room_id,'side':side,'window_interval_m':[w0,w1],
                'wall_orientation':orient,'wall_line_m':round(line,3)}):
            continue
        return side, orient, round(line, 3), w0, w1
    return None


def rebind_existing_bedroom_windows_to_preferred_face_v16_21p(plan: dict[str, Any], windows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Move pre-existing bedroom windows back to the required south/north face.

    RPLAN inputs can already contain bedroom windows.  If we only normalize
    their height, a south-facing bedroom may keep a north/west window forever
    and bypass the procedural south/north rule.  Rebinding happens before
    missing-window supplementation so the rest of the chain still sees one
    canonical bedroom window per room.
    """
    updated_windows = list(windows)
    vertical = window_vertical_contract_v16_21p(float(plan.get("wall_height_m", SCENE_WALL_HEIGHT_M)))
    for rid in bedroom_window_ids_v1(plan):
        preferred_sides = bedroom_window_preferred_sides_v16_21p(plan, rid)
        if not preferred_sides:
            continue
        preferred_primary = preferred_sides[0]
        if preferred_primary not in {"S", "N"}:
            continue
        existing_index = next((idx for idx, win in enumerate(updated_windows) if str(win.get("room_id")) == rid), None)
        if existing_index is None:
            continue
        current = dict(updated_windows[existing_index])
        current_width = round(float(current.get("window_width_m") or 0.0), 3)
        target_width = round(float(window_rule_width_v1(plan, rid) or BEDROOM_WINDOW_WIDTH_M), 3)
        if str(current.get("side")) == preferred_primary and (abs(current_width - target_width) <= 0.01
                or (WINDOW_RULES_ENABLED and float(BEDROOM_WINDOW_WIDTH_M) - 0.01 <= current_width <= target_width + 0.01)):
            continue
        target_plan = dict(plan)
        target_plan["windows"] = [win for idx, win in enumerate(updated_windows) if idx != existing_index]
        target = exterior_window_interval_for_width_v16_21p(
            target_plan,
            rid,
            target_width,
            preferred_sides,
            margin=0.34,
        )
        if target is None:
            continue
        side, orient, line, w0, w1 = target
        current.update({
            "window_id": f"window__{rid}__{side.lower()}",
            "room_id": rid,
            "room_type": room_type(plan, rid),
            "wall_orientation": orient,
            "wall_line_m": line,
            "window_interval_m": [w0, w1],
            "window_width_m": round(w1 - w0, 3),
            "sill_height_m": vertical["sill_height_m"],
            "head_height_m": vertical["head_height_m"],
            "side": side,
            "source": "v16_21p_bedroom_window_rebound_to_south_north_face_and_1p5m_contract",
            "exterior": True,
        })
        updated_windows[existing_index] = current
    return updated_windows


def align_existing_balcony_windows_to_opening_v16_21p(plan: dict[str, Any]) -> None:
    target_width = balcony_opening_width_for_room_v16_21p(plan, "balcony")
    if target_width is None:
        return
    target = exterior_window_interval_for_width_v16_21p(
        plan,
        "balcony",
        target_width,
        balcony_window_preferred_sides_v16_21p(plan, "balcony"),
    )
    if target is None:
        return
    side, orient, line, w0, w1 = target
    vertical = window_vertical_contract_v16_21p(float(plan.get("wall_height_m", SCENE_WALL_HEIGHT_M)))
    windows = list(plan.get("windows", []))
    found = False
    for index, window in enumerate(windows):
        if str(window.get("room_id")) != "balcony":
            continue
        updated = dict(window)
        updated.update({
            "window_id": str(updated.get("window_id") or f"window__balcony__{side.lower()}"),
            "room_id": "balcony",
            "room_type": room_type(plan, "balcony"),
            "wall_orientation": orient,
            "wall_line_m": line,
            "window_interval_m": [w0, w1],
            "window_width_m": round(w1 - w0, 3),
            "sill_height_m": vertical["sill_height_m"],
            "head_height_m": vertical["head_height_m"],
            "side": side,
            "source": "v16_21p_balcony_window_width_matches_main_balcony_opening",
            "exterior": True,
        })
        windows[index] = updated
        found = True
    if not found:
        windows.append({
            "window_id": f"window__balcony__{side.lower()}",
            "room_id": "balcony",
            "room_type": room_type(plan, "balcony"),
            "wall_orientation": orient,
            "wall_line_m": line,
            "window_interval_m": [w0, w1],
            "window_width_m": round(w1 - w0, 3),
            "sill_height_m": vertical["sill_height_m"],
            "head_height_m": vertical["head_height_m"],
            "side": side,
            "source": "v16_21p_balcony_window_width_matches_main_balcony_opening",
            "exterior": True,
        })
    plan["windows"] = windows


def window_room_vertical_v1(plan: dict[str, Any], room_id: str, default: dict[str, float]) -> dict[str, float]:
    """Sill and head for a room from the window rules (kitchen 1.05 m, bathroom 1.5 m, others 0.9 m); balconies keep the default."""
    if not WINDOW_RULES_ENABLED:
        return default
    import window_rules
    kind = window_rules.kind_of(room_type(plan, room_id), room_id)
    if kind is None or kind == "balcony":
        return default
    sill, head = window_rules.vertical(kind, float(SCENE_WALL_HEIGHT_M))
    return {"sill_height_m": sill, "head_height_m": head}


def window_rule_width_v1(plan: dict[str, Any], room_id: str) -> float | None:
    """Opening width that reaches the window-to-floor ratio with margin, within the room kind's range; None when the rules do not apply."""
    if not WINDOW_RULES_ENABLED:
        return None
    import window_rules
    kind = window_rules.kind_of(room_type(plan, room_id), room_id)
    room = next((r for r in plan.get("rooms", []) if str(r.get("room_id")) == str(room_id)), None)
    if room is None or kind in (None, "balcony"):
        return None
    x0, y0, x1, y1 = b(room)
    thickness = float(plan.get("wall_thickness_m", 0.2))
    return window_rules.target_width(kind, window_rules.floor_area(room, thickness), max(x1 - x0, y1 - y0) - thickness,
                                     wall_height=float(SCENE_WALL_HEIGHT_M))


def window_rule_min_width_v1(room_id: str) -> float:
    """Lower end of the room kind's width range (0 when the rules do not apply)."""
    if not WINDOW_RULES_ENABLED:
        return 0.0
    import window_rules
    kind = window_rules.kind_of(None, room_id)
    rule = window_rules.ROOM_RULES.get(kind) if kind else None
    return float(rule["width"][0]) if rule and rule.get("width") else 0.0


def supplement_windows_for_ratio_v1(plan: dict[str, Any], windows: list[dict[str, Any]], rooms: dict[str, Any],
                                    used_by_room: dict[str, list[tuple[str, float, float, float]]],
                                    preferred_sides: dict[str, list[str]]) -> list[dict[str, Any]]:
    """Second window on another exterior wall for rooms whose window-to-floor ratio stays below 1/7 (rule max_windows permitting)."""
    if not WINDOW_RULES_ENABLED:
        return windows
    import window_rules
    from bed_head_window_contract import bed_window_candidate_allowed
    out = list(windows)
    wall_h = float(SCENE_WALL_HEIGHT_M)
    thickness = float(plan.get("wall_thickness_m", 0.2))
    for rid, room in rooms.items():
        kind = window_rules.kind_of(room_type(plan, rid), rid)
        rule = window_rules.ROOM_RULES.get(kind) if kind else None
        if not rule or not rule.get("daylight") or rule["max_windows"] < 2:
            continue
        mine = [w for w in out if str(w.get("room_id")) == rid]
        if not mine:
            continue
        summary = window_rules.room_summary(room, mine, wall_h, thickness, kind)
        if summary["daylight_ok"] or len(mine) >= rule["max_windows"]:
            continue
        vert = window_room_vertical_v1(plan, rid, window_vertical_contract_v16_21p(wall_h))
        height = vert["head_height_m"] - max(vert["sill_height_m"], window_rules.LOW_PART_EXCLUDED_BELOW_M)
        missing = summary["daylight_required_m2"] * window_rules.RATIO_DESIGN_MARGIN - summary["counted_area_m2"]
        width = min(max(math.ceil(missing / height * 10 - 1e-9) / 10.0, 0.9), rule["width"][1])
        edge_defs = room_edge_defs_v16_21p(room)
        taken = {str(w.get("side")) for w in mine}
        sides = bedroom_window_preferred_sides_v16_21p(plan, rid) if rid in bedroom_window_ids_v1(plan) else preferred_sides.get(rid, ["N", "S", "E", "W"])
        for side in sides:
            if side in taken:
                continue
            orient, line, lo, hi = edge_defs[side]
            if hi - lo < 1.10:
                continue
            interval = free_window_interval_on_wall_side_v16_21p(used_by_room, rid, orient, line, lo, hi, width, margin=0.40, allow_shrink=True)
            if interval is None or interval[1] - interval[0] < 0.9 - 1e-6:
                continue
            w0, w1 = interval
            candidate = {
                "window_id": f"window__{rid}__{side.lower()}", "room_id": rid, "room_type": room_type(plan, rid),
                "wall_orientation": orient, "wall_line_m": round(line, 3), "window_interval_m": [round(w0, 3), round(w1, 3)],
                "window_width_m": round(w1 - w0, 3), "sill_height_m": vert["sill_height_m"], "head_height_m": vert["head_height_m"],
                "side": side, "source": "window_rules_v1_second_window_for_daylight_ratio", "exterior": True,
            }
            if not bed_window_candidate_allowed(plan, candidate):
                continue
            out.append(candidate)
            break
    return out


def add_exterior_windows(plan: dict[str, Any]) -> None:
    """Add auditable exterior glazing on rooms that need daylight/ventilation.

    The RPLAN-driven test scenes use room rectangles and adjacency topology, but
    no window records. Astra's VLM correctly flags opaque apartments as visually
    implausible, so windows are promoted to first-class floor-plan data here and
    later consumed by the Blender wall builder as real openings plus glass.
    """
    from bed_head_window_contract import bed_window_candidate_allowed,finish_bed_window_exclusions
    if plan.get("windows"):
        align_existing_balcony_windows_to_opening_v16_21p(plan)
    vertical = window_vertical_contract_v16_21p(float(plan.get("wall_height_m", SCENE_WALL_HEIGHT_M)))
    rooms = {str(r.get("room_id")): r for r in plan.get("rooms", [])}
    bedroom_ids = set(bedroom_window_ids_v1(plan))
    target_order = [*bedroom_window_ids_v1(plan), "living", "kitchen", "balcony", "dining"] + (["bath"] if WINDOW_RULES_ENABLED else [])
    preferred_sides = {
        "bath": ["N", "S", "W", "E"],
        "master": ["S", "N", "E", "W"],
        "guest": ["S", "N", "E", "W"],
        "living": ["S", "N", "E", "W"],
        "kitchen": ["W", "S", "N", "E"],
        "balcony": ["E", "N", "S", "W"],
        "dining": ["N", "W", "E", "S"],
    }
    used_by_room = used_wall_intervals_by_room_v16_21p(plan)

    candidates = plan.pop('window_input_candidates',plan.get('windows',[]))
    candidates = normalize_window_verticals_v16_21p(list(candidates),plan.get('wall_height_m',SCENE_WALL_HEIGHT_M))
    candidates = rebind_existing_bedroom_windows_to_preferred_face_v16_21p(plan,candidates)
    windows = [window for window in candidates if bed_window_candidate_allowed(plan,window)]
    existing_window_rooms = {str(window.get("room_id")) for window in windows}
    for rid in target_order:
        if rid in existing_window_rooms:
            continue
        room = rooms.get(rid)
        if not room:
            continue
        edge_defs = room_edge_defs_v16_21p(room)
        best = None
        fallback = None   # window_rules: a wall that only fits a narrower window than the room kind's range is kept as the last resort
        if rid in bedroom_ids:
            side_order = bedroom_window_preferred_sides_v16_21p(plan, rid)
        elif rid == "balcony":
            side_order = balcony_window_preferred_sides_v16_21p(plan, rid)
        else:
            side_order = preferred_sides.get(rid, ["N", "S", "E", "W"])
        for side in side_order:
            orient, line, lo, hi = edge_defs[side]
            length = hi - lo
            if length < 1.10:
                continue
            balcony_open_width = balcony_opening_width_for_room_v16_21p(plan, rid) if rid == "balcony" else None
            # Bedrooms keep some wall cheek for beds/wardrobes; balcony/living can use wider glazing.
            margin = 0.22 if rid in {"living", "balcony"} else 0.34
            if WINDOW_RULES_ENABLED and rid != "balcony":
                margin = max(margin, 0.40)   # window_rules.MIN_OPENING_GAP_M: wall left between a window and a door / window / corner
            if balcony_open_width is not None:
                if float(balcony_open_width) > max(0.72, length - margin * 2.0):
                    continue
                width = float(balcony_open_width)
            elif WINDOW_RULES_ENABLED and window_rule_width_v1(plan, rid):
                width = min(window_rule_width_v1(plan, rid), max(0.82, length - margin * 2.0))
            elif rid in bedroom_ids:
                width = float(BEDROOM_WINDOW_WIDTH_M)
            else:
                width = min(1.65 if rid in {"living", "balcony"} else 1.20, max(0.82, length * 0.46))
            # Rule widths step down (0.1 m) to the old 1.5 m bedroom contract when the wall is too crowded for the full width.
            width_options = [width]
            if WINDOW_RULES_ENABLED and rid in bedroom_ids and width > float(BEDROOM_WINDOW_WIDTH_M) + 1e-6:
                width_options = [round(width - 0.1 * i, 3) for i in range(int(round((width - float(BEDROOM_WINDOW_WIDTH_M)) / 0.1)) + 1)]
            interval = None
            for width_try in width_options:
                interval = free_window_interval_on_wall_side_v16_21p(
                    used_by_room,
                    rid,
                    orient,
                    line,
                    lo,
                    hi,
                    width_try,
                    margin=margin,
                    allow_shrink=balcony_open_width is None and rid not in bedroom_ids,
                )
                if interval is not None:
                    break
            if interval is None:
                continue
            w0, w1 = interval
            candidate = {
                'window_id':f'window__{rid}__{side.lower()}','room_id':rid,'room_type':room_type(plan,rid),
                'wall_orientation':orient,'wall_line_m':round(line,3),
                'window_interval_m':[round(w0,3),round(w1,3)],'window_width_m':round(w1-w0,3),
                **window_room_vertical_v1(plan,rid,vertical),
                'side':side,'source':'v14_4_exterior_daylight_ventilation_glazing','exterior':True,
            }
            if not bed_window_candidate_allowed(plan,candidate):
                continue
            if WINDOW_RULES_ENABLED and balcony_open_width is None and window_rule_min_width_v1(rid) > candidate["window_width_m"] + 1e-6:
                if fallback is None or candidate["window_width_m"] > fallback["window_width_m"]:
                    fallback = candidate
                continue
            best = candidate
            break
        if best is None and fallback is not None:
            best = fallback
        if not best:
            continue
        windows.append(best)
    windows = supplement_windows_for_ratio_v1(plan, windows, rooms, used_by_room, preferred_sides)
    plan["windows"] = windows
    finish_bed_window_exclusions(plan,windows)
    if WINDOW_RULES_ENABLED:
        import window_rules
        window_rules.annotate_plan(plan, wall_height=float(SCENE_WALL_HEIGHT_M))


def entrance_sides(plan: dict[str, Any], room_id: str) -> set[str]:
    room = base.room_by_id(plan, room_id)
    x0, y0, x1, y1 = b(room)
    sides: set[str] = set()
    for door in plan.get("doors", []):
        if room_id not in door.get("room_ids", []):
            continue
        orient = door.get("wall_orientation")
        line = float(door.get("wall_line_m", 0.0))
        if orient == "V":
            sides.add("W" if abs(line - x0) <= abs(line - x1) else "E")
        else:
            sides.add("S" if abs(line - y0) <= abs(line - y1) else "N")
    return sides


def door_zones(plan: dict[str, Any]) -> dict[str, list[list[float]]]:
    out: dict[str, list[list[float]]] = defaultdict(list)
    for door in plan.get("doors", []):
        lo, hi = [float(v) for v in door["door_interval_m"]]
        line = float(door["wall_line_m"])
        # Generation uses a larger no-place buffer than the audit. The audit checks
        # the imported visual footprint, which can be wider than metadata dimensions
        # for televisions, lamps and scanned furniture meshes.
        if door["wall_orientation"] == "V":
            cy = (lo + hi) / 2.0
            zone = [line - 0.72, cy - 0.82, line + 0.72, cy + 0.82]
        else:
            cx = (lo + hi) / 2.0
            zone = [cx - 0.82, line - 0.72, cx + 0.82, line + 0.72]
        for rid in door.get("room_ids", []):
            out[rid].append(zone)
    return out




def room_polygon_from_bounds(room: dict[str, Any]) -> list[list[float]]:
    x0, y0, x1, y1 = b(room)
    return [[round(x0, 3), round(y0, 3)], [round(x1, 3), round(y0, 3)], [round(x1, 3), round(y1, 3)], [round(x0, 3), round(y1, 3)]]


def side_for_wall(room: dict[str, Any], orient: str, line: float) -> str:
    x0, y0, x1, y1 = b(room)
    if orient == "V":
        return "W" if abs(line - x0) <= abs(line - x1) else "E"
    return "S" if abs(line - y0) <= abs(line - y1) else "N"


def inward_vector_for_side(side: str) -> tuple[float, float]:
    return {"N": (0.0, -1.0), "S": (0.0, 1.0), "E": (-1.0, 0.0), "W": (1.0, 0.0)}[side]


def slot_wall_anchor(room: dict[str, Any], side: str, inset: float, offset: float = 0.0) -> tuple[float, float, float]:
    x0, y0, x1, y1 = b(room)
    cx, cy = c(room)
    inset = float(inset) + WALL_FACE_OFFSET_M
    if side == "N":
        return min(x1 - 0.45, max(x0 + 0.45, cx + offset)), y1 - inset, 180.0
    if side == "S":
        return min(x1 - 0.45, max(x0 + 0.45, cx + offset)), y0 + inset, 0.0
    if side == "E":
        return x1 - inset, min(y1 - 0.45, max(y0 + 0.45, cy + offset)), 90.0
    return x0 + inset, min(y1 - 0.45, max(y0 + 0.45, cy + offset)), -90.0


def wall_contact_center(room: dict[str, Any], side: str, center: tuple[float, float, float], depth: float, gap: float = 0.005) -> tuple[float, float, float]:
    """Keep wall-backed furniture visually attached to the room shell.

    Room bounds are wall centerlines.  A 20cm wall has an inner face 10cm inside
    the room; wall-backed objects must touch that face, not the centerline.
    """
    x0, y0, x1, y1 = b(room)
    x, y, yaw = center
    inset = max(0.0, depth / 2.0 + WALL_FACE_OFFSET_M + gap)
    if side == "N":
        y = y1 - inset
    elif side == "S":
        y = y0 + inset
    elif side == "E":
        x = x1 - inset
    elif side == "W":
        x = x0 + inset
    return (x, y, yaw)


def side_order_for_room(plan: dict[str, Any], room_id: str, *, mode: str = "generic") -> list[str]:
    room = base.room_by_id(plan, room_id)
    w, d = dims(room)
    entrances = entrance_sides(plan, room_id)
    if mode == "bed":
        order = ["N", "S"] if d >= w * 0.95 else ["E", "W"]
        opposite = {"N": "S", "S": "N", "E": "W", "W": "E"}
        for s in entrances:
            if opposite.get(s) in order:
                order = [opposite[s]] + [x for x in order if x != opposite[s]]
        order += [x for x in ["N", "S", "E", "W"] if x not in order]
    elif mode == "long_wall":
        order = ["N", "S"] if w >= d else ["E", "W"]
        order += [x for x in ["E", "W", "N", "S"] if x not in order]
    else:
        order = ["E", "W", "N", "S"] if w >= d else ["N", "S", "E", "W"]
    return [s for s in order if s not in entrances] + [s for s in order if s in entrances]


def opening_segment_for_door(door: dict[str, Any]) -> list[list[float]]:
    lo, hi = [float(v) for v in door["door_interval_m"]]
    line = float(door["wall_line_m"])
    if door["wall_orientation"] == "V":
        return [[round(line, 3), round(lo, 3)], [round(line, 3), round(hi, 3)]]
    return [[round(lo, 3), round(line, 3)], [round(hi, 3), round(line, 3)]]


def opening_segment_for_window(window: dict[str, Any]) -> list[list[float]]:
    lo, hi = [float(v) for v in window["window_interval_m"]]
    line = float(window["wall_line_m"])
    if window["wall_orientation"] == "V":
        return [[round(line, 3), round(lo, 3)], [round(line, 3), round(hi, 3)]]
    return [[round(lo, 3), round(line, 3)], [round(hi, 3), round(line, 3)]]


def door_keep_out_for_room(plan: dict[str, Any], door: dict[str, Any], room_id: str, depth: float = 0.95) -> list[list[float]]:
    room = base.room_by_id(plan, room_id)
    side = side_for_wall(room, door["wall_orientation"], float(door["wall_line_m"]))
    lo, hi = [float(v) for v in door["door_interval_m"]]
    line = float(door["wall_line_m"])
    pad = 0.12
    if door["wall_orientation"] == "V":
        if side == "W":
            x0, x1 = line, line + depth
        else:
            x0, x1 = line - depth, line
        y0, y1 = lo - pad, hi + pad
    else:
        if side == "S":
            y0, y1 = line, line + depth
        else:
            y0, y1 = line - depth, line
        x0, x1 = lo - pad, hi + pad
    return [[round(x0, 3), round(y0, 3)], [round(x1, 3), round(y0, 3)], [round(x1, 3), round(y1, 3)], [round(x0, 3), round(y1, 3)]]


def door_leaf_pose(plan: dict[str, Any], door: dict[str, Any], swing_room_id: str) -> dict[str, Any]:
    seg = opening_segment_for_door(door)
    (x0, y0), (x1, y1) = seg
    room = base.room_by_id(plan, swing_room_id)
    side = side_for_wall(room, door["wall_orientation"], float(door["wall_line_m"]))
    width = float(door.get("door_width_m") or DOOR_WIDTH_M)
    midx, midy = (x0 + x1) / 2.0, (y0 + y1) / 2.0
    vx, vy = inward_vector_for_side(side)
    return {
        "center_xy_m": [round(midx + vx * width * 0.5, 3), round(midy + vy * width * 0.5, 3)],
        "yaw_deg": {"N": 90.0, "S": 90.0, "E": 0.0, "W": 0.0}[side],
        "open_fraction": 1.0,
        "note": "simplified 90deg open door leaf pose; exact sweep is represented by swing_keep_out_polygon_xy_m",
    }



def side_parallel_length(room: dict[str, Any], side: str) -> float:
    w, d = dims(room)
    return w if side in {"N", "S"} else d


def side_perpendicular_length(room: dict[str, Any], side: str) -> float:
    w, d = dims(room)
    return d if side in {"N", "S"} else w


def side_center_with_offset(room: dict[str, Any], side: str, inset: float, offset: float = 0.0) -> tuple[float, float, float]:
    return slot_wall_anchor(room, side, inset, offset)


def dims_for_side(long_parallel: float, depth_perp: float, height: float, side: str) -> tuple[float, float, float]:
    # The generator stores asset dimensions in local orientation; yaw rotates E/W.
    # A wall-anchored rectangle therefore uses (parallel, depth) before yaw.
    return (round(long_parallel, 3), round(depth_perp, 3), round(height, 3))


def access_sides(plan: dict[str, Any], room_id: str, *, include_open: bool = True) -> set[str]:
    room = base.room_by_id(plan, room_id)
    sides = set(entrance_sides(plan, room_id))
    if include_open:
        for adj in plan.get("topology_adjacencies", []):
            if room_id not in adj.get("room_ids", []):
                continue
            if not adj.get("open_connection") and not adj.get("door_interval_m"):
                continue
            sides.add(side_for_wall(room, adj["wall_orientation"], float(adj["wall_line_m"])))
    return sides


def open_connection_sides(plan: dict[str, Any], room_id: str) -> set[str]:
    room = base.room_by_id(plan, room_id)
    out: set[str] = set()
    for adj in plan.get("topology_adjacencies", []):
        if room_id not in adj.get("room_ids", []) or not adj.get("open_connection"):
            continue
        out.add(side_for_wall(room, adj["wall_orientation"], float(adj["wall_line_m"])))
    return out


def bath_allows_bathtub(room: dict[str, Any]) -> bool:
    w, d = dims(room)
    area = max(0.0, w * d)
    return area >= MIN_BATHTUB_AREA_M2 and min(w, d) >= MIN_BATHTUB_SHORT_SIDE_M and max(w, d) >= MIN_BATHTUB_LONG_SIDE_M


def room_conditioned_has_asset_v16_27(slot_id: str, replaced_kind: str | None = None) -> bool:
    return bool(
        room_conditioned_slot_asset_v16_20(slot_id)
        or room_conditioned_replaced_kind_asset_v16_20(replaced_kind)
    )


def bath_should_use_bathtub_v16_27(room: dict[str, Any]) -> bool:
    if not bath_allows_bathtub(room):
        return False
    if not ROOM_CONDITIONED_ASSET_RETRIEVAL_ENABLED:
        return True
    if room_conditioned_has_asset_v16_27("bath_bathtub", "bathtub"):
        return True
    if room_conditioned_has_asset_v16_27("bath_shower", "shower_stall"):
        return False
    return True


def item_box_for_slot(center: tuple[float, float], dims_xyz: tuple[float, float, float], yaw: float, clearance: float = 0.0) -> list[float]:
    item = {"dimensions_m": [dims_xyz[0], dims_xyz[1], dims_xyz[2]]}
    return base.box_from(center, item, yaw, clearance=clearance)


def box_overlap_area(a: list[float], bb: list[float]) -> float:
    return base.box_area(base.intersection(a, bb))


def open_connection_keepout_boxes_v16_15(plan: dict[str, Any], room_id: str, *, depth: float = 0.62, pad: float = 0.10) -> list[list[float]]:
    room = base.room_by_id(plan, room_id)
    out: list[list[float]] = []
    for adj in plan.get("topology_adjacencies", []):
        if room_id not in adj.get("room_ids", []) or not adj.get("open_connection"):
            continue
        lo, hi = [float(v) for v in (adj.get("open_interval_m") or adj.get("overlap_interval_m", [0.0, 0.0]))]
        if hi <= lo:
            continue
        line = float(adj.get("wall_line_m", 0.0))
        side = side_for_wall(room, str(adj.get("wall_orientation")), line)
        if str(adj.get("wall_orientation")) == "V":
            if side == "W":
                x0, x1 = line, line + depth
            else:
                x0, x1 = line - depth, line
            y0, y1 = lo - pad, hi + pad
        else:
            if side == "S":
                y0, y1 = line, line + depth
            else:
                y0, y1 = line - depth, line
            x0, x1 = lo - pad, hi + pad
        out.append([x0, y0, x1, y1])
    return out


def box_blocks_actual_open_connection_segment_v16_88(
    plan: dict[str, Any],
    room_id: str,
    box: list[float],
    *,
    interval_tol_m: float = 0.025,
    perpendicular_tol_m: float = 0.045,
) -> bool:
    room = base.room_by_id(plan, room_id)
    for adj in plan.get("topology_adjacencies", []):
        if room_id not in adj.get("room_ids", []) or not adj.get("open_connection"):
            continue
        lo, hi = [float(v) for v in (adj.get("open_interval_m") or adj.get("overlap_interval_m", [0.0, 0.0]))]
        if hi <= lo:
            continue
        orientation = str(adj.get("wall_orientation"))
        line = float(adj.get("wall_line_m", 0.0))
        side = side_for_wall(room, orientation, line)
        if orientation == "V":
            interval_overlap = min(float(box[3]), hi - interval_tol_m) - max(float(box[1]), lo + interval_tol_m)
            if interval_overlap <= 0:
                continue
            touches_wall_line = (
                float(box[0]) <= line + perpendicular_tol_m
                if side == "W"
                else float(box[2]) >= line - perpendicular_tol_m
            )
            if not touches_wall_line:
                continue
            return True
        if orientation == "H":
            interval_overlap = min(float(box[2]), hi - interval_tol_m) - max(float(box[0]), lo + interval_tol_m)
            if interval_overlap <= 0:
                continue
            touches_wall_line = (
                float(box[1]) <= line + perpendicular_tol_m
                if side == "S"
                else float(box[3]) >= line - perpendicular_tol_m
            )
            if not touches_wall_line:
                continue
            return True
    return False


def wall_anchor_keepout_overlap_v16_15(plan: dict[str, Any], room_id: str, center: tuple[float, float], dims_xyz: tuple[float, float, float], yaw: float, *, clearance: float = 0.018) -> tuple[float, float]:
    box = item_box_for_slot(center, dims_xyz, yaw, clearance=clearance)
    door_overlap = sum(box_overlap_area(box, zone) for zone in door_zones(plan).get(room_id, []))
    open_overlap = sum(box_overlap_area(box, zone) for zone in open_connection_keepout_boxes_v16_15(plan, room_id))
    return door_overlap, open_overlap


def chair_rear_clearance_box(box: list[float], side: str, depth: float = 0.45) -> list[float]:
    if side == "S":
        return [box[0], box[1] - depth, box[2], box[1]]
    if side == "N":
        return [box[0], box[3], box[2], box[3] + depth]
    if side == "W":
        return [box[0] - depth, box[1], box[0], box[3]]
    return [box[2], box[1], box[2] + depth, box[3]]


def desk_front_clearance_box_from_box(box: list[float], side: str, depth: float = MIN_DESK_FRONT_CLEARANCE_M) -> list[float]:
    """2D working zone in front of a wall-backed desk.

    The desk side is the wall behind the desk; the clearance extends inward from
    the desk's user edge. A chair may sit inside this zone, but beds/wardrobes/
    bookcases should not.
    """
    if side == "N":
        return [box[0], box[1] - depth, box[2], box[1]]
    if side == "S":
        return [box[0], box[3], box[2], box[3] + depth]
    if side == "E":
        return [box[0] - depth, box[1], box[0], box[3]]
    return [box[2], box[1], box[2] + depth, box[3]]


def desk_front_clearance_box(center: tuple[float, float], side: str, dims_xyz: tuple[float, float, float], yaw: float, depth: float = MIN_DESK_FRONT_CLEARANCE_M) -> list[float]:
    return desk_front_clearance_box_from_box(item_box_for_slot(center, dims_xyz, yaw, clearance=0.0), side, depth)


def low_window_sides(plan: dict[str, Any], room_id: str, max_sill_m: float = 0.75) -> set[str]:
    out: set[str] = set()
    for w in plan.get("windows", []):
        if str(w.get("room_id")) != room_id:
            continue
        if float(w.get("sill_height_m", 0.0)) <= max_sill_m:
            side = str(w.get("side") or "")
            if side in {"N", "S", "E", "W"}:
                out.add(side)
    return out


def windows_on_side(plan: dict[str, Any], room_id: str, side: str) -> list[tuple[float, float]]:
    out: list[tuple[float, float]] = []
    for win in plan.get("windows", []):
        if str(win.get("room_id")) != room_id or str(win.get("side")) != side:
            continue
        lo, hi = [float(v) for v in win.get("window_interval_m", [0.0, 0.0])]
        if hi > lo:
            out.append((lo, hi))
    return out


def portal_intervals_on_side_v16_21p(plan: dict[str, Any], room: dict[str, Any], room_id: str, side: str) -> list[tuple[float, float]]:
    intervals: list[tuple[float, float]] = []
    for adj in plan.get("topology_adjacencies", []):
        if room_id not in [str(value) for value in adj.get("room_ids", [])]:
            continue
        wall_orientation = str(adj.get("wall_orientation") or "")
        if wall_orientation not in {"H", "V"}:
            continue
        adj_side = side_for_wall(room, wall_orientation, float(adj.get("wall_line_m", 0.0)))
        if adj_side != side:
            continue
        interval = adj.get("open_interval_m") if adj.get("open_connection") else adj.get("door_interval_m")
        if not interval or len(interval) < 2:
            continue
        lo, hi = sorted((float(interval[0]), float(interval[1])))
        if hi > lo:
            intervals.append((lo, hi))
    for door in plan.get("doors", []):
        if room_id not in [str(value) for value in door.get("room_ids", [])]:
            continue
        wall_orientation = str(door.get("wall_orientation") or "")
        if wall_orientation not in {"H", "V"}:
            continue
        door_side = side_for_wall(room, wall_orientation, float(door.get("wall_line_m", 0.0)))
        if door_side != side:
            continue
        interval = door.get("door_interval_m")
        if not interval or len(interval) < 2:
            continue
        lo, hi = sorted((float(interval[0]), float(interval[1])))
        if hi > lo and (lo, hi) not in intervals:
            intervals.append((lo, hi))
    return intervals


def media_wall_anchor_avoiding_windows(plan: dict[str, Any], room: dict[str, Any], room_id: str, side: str, dims_xyz: tuple[float, float, float], inset: float) -> tuple[float, float, float] | None:
    x0, y0, x1, y1 = b(room)
    axis_lo, axis_hi = (x0, x1) if side in {"N", "S"} else (y0, y1)
    yaw = SIDE_YAW.get(side, 0.0)
    world_w, world_d = base.dims_xy({"dimensions_m": list(dims_xyz)}, yaw)
    half_parallel = (float(world_w) if side in {"N", "S"} else float(world_d)) / 2.0
    edge_gap = WALL_FACE_OFFSET_M + 0.02
    usable = [[axis_lo + half_parallel + edge_gap, axis_hi - half_parallel - edge_gap]]
    if usable[0][1] <= usable[0][0]:
        return None
    # TV/media console may sit on a wall that contains windows or a partial open
    # passage, but its footprint must be centered on an uninterrupted solid wall
    # segment.  Openings are expanded using the same 0.10m portal pad as the
    # downstream keepout audit, so the generator and verifier agree.
    blockers = (
        [(lo, hi, 0.18) for lo, hi in windows_on_side(plan, room_id, side)]
        + [(lo, hi, 0.10) for lo, hi in portal_intervals_on_side_v16_21p(plan, room, room_id, side)]
    )
    for wlo, whi, pad in blockers:
        blocker = [wlo - half_parallel - pad, whi + half_parallel + pad]
        nxt: list[list[float]] = []
        for lo, hi in usable:
            if blocker[1] <= lo or blocker[0] >= hi:
                nxt.append([lo, hi])
            else:
                if blocker[0] - lo > 0.005:
                    nxt.append([lo, blocker[0]])
                if hi - blocker[1] > 0.005:
                    nxt.append([blocker[1], hi])
        usable = nxt
    inset = float(inset) + WALL_FACE_OFFSET_M
    if not usable:
        return None
    anchors: list[tuple[bool, bool, float, float, float, tuple[float, float, float]]] = []
    for lo, hi in usable:
        axis_center = (lo + hi) / 2.0
        if side == "N":
            anchor = (axis_center, y1 - inset, 180.0)
        elif side == "S":
            anchor = (axis_center, y0 + inset, 0.0)
        elif side == "E":
            anchor = (x1 - inset, axis_center, 90.0)
        else:
            anchor = (x0 + inset, axis_center, -90.0)
        door_overlap, open_overlap = wall_anchor_keepout_overlap_v16_15(
            plan,
            room_id,
            (float(anchor[0]), float(anchor[1])),
            dims_xyz,
            float(anchor[2]),
            clearance=0.018,
        )
        anchors.append((
            door_overlap > 0.03,
            open_overlap > 0.03,
            round(float(door_overlap), 5),
            round(float(open_overlap), 5),
            -round(float(hi - lo), 5),
            anchor,
        ))
    return min(anchors, key=lambda item: (item[0], item[1], item[2], item[3], item[4]))[5]


def select_living_media_anchor_with_dims_v16_21p(
    plan: dict[str, Any],
    room: dict[str, Any],
    *,
    preferred_media: str | None,
    media_dims: tuple[float, float, float],
    allow_compact: bool = True,
) -> tuple[str, tuple[float, float, float], tuple[float, float, float]]:
    """Choose a media wall anchor that can accept a real TV cabinet.

    v16.14 chose the media side from coarse access/open side labels.  Some RPLAN
    shells mark every living-room side as access, and the preferred side can
    still be covered by a precise door keep-out.  Rank anchors by actual bbox
    overlap with door/open keep-outs so the downstream real-asset placement has
    a viable wall.
    """
    room_id = str(room.get("room_id") or "living")
    living_sides = side_order_for_room(plan, room_id, mode="long_wall")
    living_access = access_sides(plan, room_id, include_open=True)
    solid_sides = [s for s in living_sides if s not in living_access]
    side_order: list[str] = []
    for side in [preferred_media] + solid_sides + living_sides:
        if side in {"N", "S", "E", "W"} and side not in side_order:
            side_order.append(side)
    open_sides = open_connection_sides(plan, room_id)
    full_dims = tuple(float(v) for v in media_dims)
    dim_options = [("full", full_dims)]
    compact_dims = tuple(float(v) for v in COMPACT_MEDIA_CONSOLE_DIMS)
    if allow_compact and compact_dims != full_dims:
        dim_options.append(("compact", compact_dims))
    narrow_dims = tuple(float(v) for v in NARROW_MEDIA_CONSOLE_DIMS)
    if allow_compact and narrow_dims not in [dims for _label, dims in dim_options]:
        dim_options.append(("narrow", narrow_dims))
    candidates: list[tuple[bool, bool, bool, bool, bool, float, float, int, int, str, tuple[float, float, float], tuple[float, float, float], str]] = []
    for idx, side in enumerate(side_order):
        for dim_rank, (dim_label, dims_xyz) in enumerate(dim_options):
            media_wall_inset = wall_back_inset(dims_xyz[1])
            anchor = media_wall_anchor_avoiding_windows(plan, room, room_id, side, dims_xyz, media_wall_inset)
            if anchor is None:
                continue
            media_box = item_box_for_slot((float(anchor[0]), float(anchor[1])), dims_xyz, float(anchor[2]), clearance=0.018)
            window_overlap = box_overlaps_window_on_side(plan, room_id, side, media_box)
            door_overlap, open_overlap = wall_anchor_keepout_overlap_v16_15(
                plan,
                room_id,
                (float(anchor[0]), float(anchor[1])),
                dims_xyz,
                float(anchor[2]),
                clearance=0.018,
            )
            open_side_conflict = side in open_sides and open_overlap > 0.03
            candidates.append((
                window_overlap,
                door_overlap > 0.12,
                open_overlap > 0.03,
                side in open_sides,
                open_side_conflict,
                round(door_overlap, 5),
                round(open_overlap, 5),
                dim_rank,
                idx,
                side,
                anchor,
                dims_xyz,
                dim_label,
            ))
    if candidates:
        _, _, _, _, _, _, _, _, _, side, anchor, dims_xyz, _ = min(
            candidates,
            key=lambda item: (item[0], item[1], item[2], item[3], item[4], item[5], item[6], item[7], item[8]),
        )
        return side, anchor, dims_xyz

    fallback_candidates: list[tuple[bool, bool, bool, bool, float, float, int, str, tuple[float, float, float]]] = []
    media_wall_inset = wall_back_inset(full_dims[1])
    for idx, side in enumerate(side_order):
        anchor = slot_wall_anchor(room, side, media_wall_inset)
        media_box = item_box_for_slot((float(anchor[0]), float(anchor[1])), media_dims, float(anchor[2]), clearance=0.018)
        window_overlap = box_overlaps_window_on_side(plan, room_id, side, media_box)
        door_overlap, open_overlap = wall_anchor_keepout_overlap_v16_15(
            plan,
            room_id,
            (float(anchor[0]), float(anchor[1])),
            media_dims,
            float(anchor[2]),
            clearance=0.018,
        )
        open_side_conflict = side in open_sides and open_overlap > 0.03
        fallback_candidates.append((
            window_overlap,
            open_side_conflict,
            open_overlap > 0.03,
            door_overlap > 0.12,
            round(door_overlap, 5),
            round(open_overlap, 5),
            idx,
            side,
            anchor,
        ))
    if not fallback_candidates:
        open_sides = open_connection_sides(plan, room_id)
        fallback_side = next((side for side in living_sides if side not in open_sides), "S")
        return fallback_side, slot_wall_anchor(room, fallback_side, wall_back_inset(media_dims[1])), full_dims
    _, _, _, _, _, _, _, side, anchor = min(fallback_candidates, key=lambda item: (item[0], item[1], item[2], item[3], item[4], item[5], item[6]))
    return side, anchor, full_dims


def select_living_media_anchor_v16_15(
    plan: dict[str, Any],
    room: dict[str, Any],
    *,
    preferred_media: str | None,
    media_dims: tuple[float, float, float],
) -> tuple[str, tuple[float, float, float]]:
    side, anchor, _dims = select_living_media_anchor_with_dims_v16_21p(
        plan,
        room,
        preferred_media=preferred_media,
        media_dims=media_dims,
        allow_compact=False,
    )
    return side, anchor


def box_overlaps_window_on_side(plan: dict[str, Any], room_id: str, side: str, box: list[float], min_axis_overlap: float = 0.05) -> bool:
    for wlo, whi in windows_on_side(plan, room_id, side):
        if side in {"N", "S"}:
            overlap = max(0.0, min(float(box[2]), whi) - max(float(box[0]), wlo))
        else:
            overlap = max(0.0, min(float(box[3]), whi) - max(float(box[1]), wlo))
        if overlap > min_axis_overlap:
            return True
    return False


def clear_windows_overlapping_wall_item(plan: dict[str, Any], room_id: str, side: str, center: tuple[float, float], dims_xyz: tuple[float, float, float], pad: float = 0.10, *, preserve_room_windows: bool = False) -> int:
    if preserve_room_windows:
        return 0
    if side not in {"N", "S", "E", "W"}:
        return 0
    cx, cy = float(center[0]), float(center[1])
    half_parallel = float(dims_xyz[0]) / 2.0 + pad
    item_lo, item_hi = (cx - half_parallel, cx + half_parallel) if side in {"N", "S"} else (cy - half_parallel, cy + half_parallel)
    kept = []
    removed = 0
    for win in plan.get("windows", []):
        if str(win.get("room_id")) == room_id and str(win.get("side")) == side:
            wlo, whi = [float(v) for v in win.get("window_interval_m", [0.0, 0.0])]
            if max(0.0, min(item_hi, whi) - max(item_lo, wlo)) > 0.05:
                removed += 1
                continue
        kept.append(win)
    if removed:
        plan["windows"] = kept
    return removed


def choose_bed_slot(plan: dict[str, Any], room_id: str, *, primary: bool, preferred_side: str | None = None) -> dict[str, Any]:
    room = base.room_by_id(plan, room_id)
    w, d = dims(room)
    entrances = access_sides(plan, room_id, include_open=True)
    door_entrances = entrance_sides(plan, room_id)
    low_windows = low_window_sides(plan, room_id)
    specs = [FIXED_ASSET_DIMS["master_bed"], FIXED_ASSET_DIMS["master_bed_compact"]] if primary else [FIXED_ASSET_DIMS["guest_bed"], FIXED_ASSET_DIMS["guest_bed_compact"]]

    # V14.1 correction: the brief side is a semantic intent, not just another
    # candidate. If the intended headboard wall contains the room access/opening,
    # move the headboard to the opposite wall instead of drifting to E/W. For
    # typical rectangular bedrooms this keeps the bed parallel to the main room
    # width and prevents sideways beds from blocking circulation.
    desired_side = preferred_side if preferred_side in {"N", "S", "E", "W"} else None
    if desired_side in entrances:
        opposite = OPPOSITE_SIDE.get(desired_side)
        if opposite in {"N", "S", "E", "W"}:
            desired_side = opposite

    # Opening span versus depth decides the natural bed orientation. Bedrooms in
    # RPLAN are often wider than deep; those should prefer N/S headboards even if
    # E/W leaves a little more side clearance.
    natural_axis = ["N", "S"] if w >= d * 0.80 else ["E", "W"]
    secondary_axis = [s for s in ["N", "S", "E", "W"] if s not in natural_axis]
    candidates: list[str] = []
    for side in ([desired_side] if desired_side else []) + natural_axis + secondary_axis:
        if side and side not in candidates:
            candidates.append(side)

    candidates_scored: list[dict[str, Any]] = []
    for spec in specs:
        bed_width, bed_len, bed_h = spec
        for side in candidates:
            parallel = side_parallel_length(room, side)
            perp = side_perpendicular_length(room, side)
            side_clear = (parallel - bed_width) / 2.0
            front_clear = perp - bed_len
            feasible = side_clear >= (0.24 if not primary else MIN_SIDE_CLEARANCE_M) and front_clear >= (0.46 if not primary else MIN_FRONT_CLEARANCE_M)
            ratio_penalty = max(0.0, bed_len / max(0.01, perp) - 0.72) * 30.0 + max(0.0, bed_width / max(0.01, parallel) - 0.70) * 20.0
            orientation_penalty = 0.0 if side in natural_axis else 26.0
            desired_bonus = -24.0 if desired_side and side == desired_side else 0.0
            head_on_access = side in entrances
            access_penalty = 1000.0 if head_on_access else 0.0
            # V14.6: the bed must not face the bedroom entrance. Earlier rules
            # only prevented physical door blocking; Astra correctly flagged that
            # a bed with headboard on the wall opposite the door still reads wrong
            # because its front vector points directly at the doorway.
            foot_faces_door = OPPOSITE_SIDE.get(side) in door_entrances
            foot_penalty = 1250.0 if foot_faces_door else 0.0
            foot_faces_open = OPPOSITE_SIDE.get(side) in (entrances - door_entrances)
            open_foot_penalty = 620.0 if foot_faces_open else 0.0
            low_window = side in low_windows
            window_penalty = 400.0 if low_window else 0.0
            score = ratio_penalty + orientation_penalty + access_penalty + foot_penalty + open_foot_penalty + window_penalty + desired_bonus - side_clear * 0.35 - front_clear * 0.25
            if not feasible:
                score += 80.0
            candidates_scored.append({
                "score": score,
                "side": side,
                "spec": spec,
                "center": side_center_with_offset(room, side, wall_back_inset(bed_len), 0.0),
                "feasible": feasible,
                "head_on_access": head_on_access,
                "foot_faces_door": foot_faces_door,
                "foot_faces_open": foot_faces_open,
                "low_window": low_window,
            })
    assert candidates_scored
    strict = [
        item for item in candidates_scored
        if item["feasible"] and not item["head_on_access"] and not item["foot_faces_door"] and not item["foot_faces_open"] and not item["low_window"]
    ]
    best_item = min(strict or candidates_scored, key=lambda item: float(item["score"]))
    side = str(best_item["side"])
    spec = best_item["spec"]
    center = best_item["center"]
    bed_center = (float(center[0]), float(center[1]), bed_headboard_yaw_for_side_v16_21p(side))
    return {"side": side, "dims": spec, "center": bed_center, "compact": spec != specs[0], "access_sides": sorted(entrances), "preferred_side": preferred_side, "resolved_semantic_side": desired_side}

def choose_wall_slot(plan: dict[str, Any], room_id: str, *, avoid_sides: set[str], long_dim: float, depth: float, height: float, prefer_long_wall: bool = True, offset_sign: float = 1.0, preferred_side: str | None = None) -> dict[str, Any]:
    room = base.room_by_id(plan, room_id)
    w, d = dims(room)
    entrances = access_sides(plan, room_id, include_open=True)
    open_sides = open_connection_sides(plan, room_id)
    long_first = ["N", "S", "E", "W"] if w >= d else ["E", "W", "N", "S"]
    if not prefer_long_wall:
        long_first = ["E", "W", "N", "S"] if w >= d else ["N", "S", "E", "W"]
    if preferred_side in {"N", "S", "E", "W"}:
        long_first = [preferred_side] + [s for s in long_first if s != preferred_side]
    order = [s for s in long_first if s not in avoid_sides and s not in entrances and s not in open_sides]
    order += [s for s in long_first if s not in avoid_sides and s in entrances and s not in open_sides]
    order += [s for s in long_first if s in avoid_sides and s not in open_sides]
    # Only if a pathological room has no solid side at all do we keep a final
    # fallback list. In normal apartments, wall-backed furniture must not use
    # an open balcony/public-passage edge as its "back wall".
    order += [s for s in long_first if s not in order]
    dims_xyz = (long_dim, depth, height)
    for side in order:
        anchor = media_wall_anchor_avoiding_windows(plan, room, room_id, side, dims_xyz, wall_back_inset(depth))
        if anchor is not None:
            return {"side": side, "dims": dims_xyz, "center": wall_contact_center(room, side, anchor, depth), "offset": 0.0, "solid_wall_segment": True}
    non_open_order = [s for s in order if s not in open_sides]
    best = (non_open_order or order)[0]
    parallel = side_parallel_length(room, best)
    max_offset = max(0.0, parallel / 2.0 - long_dim / 2.0 - 0.22)
    offset = offset_sign * min(max_offset, max(0.0, parallel * 0.22))
    center = side_center_with_offset(room, best, wall_back_inset(depth), offset)
    center = wall_contact_center(room, best, center, depth)
    return {"side": best, "dims": dims_xyz, "center": center, "offset": offset, "solid_wall_segment": False}


def choose_compact_wall_slot_strictly_avoiding_sides_v16_21p(
    plan: dict[str, Any],
    room_id: str,
    *,
    avoid_sides: set[str],
    long_dim: float,
    depth: float,
    height: float,
    offset_sign: float = 1.0,
) -> dict[str, Any]:
    rule = choose_wall_slot(
        plan,
        room_id,
        avoid_sides=avoid_sides,
        long_dim=long_dim,
        depth=depth,
        height=height,
        prefer_long_wall=False,
        offset_sign=offset_sign,
        preferred_side=None,
    )
    if str(rule.get("side")) not in avoid_sides:
        return rule
    room = base.room_by_id(plan, room_id)
    order = [side for side in side_order_for_room(plan, room_id) if side not in avoid_sides]
    if not order:
        return rule
    side = order[0]
    parallel = side_parallel_length(room, side)
    max_offset = max(0.0, parallel / 2.0 - long_dim / 2.0 - 0.22)
    offset = offset_sign * min(max_offset, max(0.0, parallel * 0.22))
    center = side_center_with_offset(room, side, wall_back_inset(depth), offset)
    center = wall_contact_center(room, side, center, depth)
    return {
        "side": side,
        "dims": (long_dim, depth, height),
        "center": center,
        "offset": offset,
        "solid_wall_segment": False,
        "strict_avoid_repair_v16_21p": True,
    }


def choose_desk_slot(plan: dict[str, Any], room_id: str, *, avoid_sides: set[str], obstacle_boxes: list[tuple[str, list[float]]], preferred_side: str | None = None) -> dict[str, Any]:
    """Choose a bedroom desk wall and offset with a guaranteed front work zone."""
    room = base.room_by_id(plan, room_id)
    rb = b(room)
    w, d = dims(room)
    entrances = access_sides(plan, room_id, include_open=True)
    long_dim, depth, height = FIXED_ASSET_DIMS["bedroom_desk"]
    side_order = ["E", "W", "N", "S"] if w >= d else ["N", "S", "E", "W"]
    if preferred_side in {"N", "S", "E", "W"}:
        side_order = [preferred_side] + [s for s in side_order if s != preferred_side]
    side_order = [s for s in side_order if s not in avoid_sides and s not in entrances] + [s for s in side_order if s not in avoid_sides and s in entrances] + [s for s in side_order if s in avoid_sides]
    door_clearance_zones = door_zones(plan).get(room_id, [])

    candidates: list[tuple[float, str, tuple[float, float, float], tuple[float, float, float], float, list[float]]] = []
    for side in side_order:
        parallel = side_parallel_length(room, side)
        max_offset = max(0.0, parallel / 2.0 - long_dim / 2.0 - 0.24)
        offsets = [0.0]
        if max_offset > 0.05:
            offsets = [max_offset, -max_offset, max_offset * 0.55, -max_offset * 0.55, 0.0]
        for offset in offsets:
            center = side_center_with_offset(room, side, wall_back_inset(depth), offset)
            yaw = center[2]
            dims_xyz = (long_dim, depth, height)
            box = item_box_for_slot((center[0], center[1]), dims_xyz, yaw, clearance=0.015)
            clear = desk_front_clearance_box((center[0], center[1]), side, dims_xyz, yaw)
            outside = max(0.0, rb[0] - clear[0]) + max(0.0, rb[1] - clear[1]) + max(0.0, clear[2] - rb[2]) + max(0.0, clear[3] - rb[3])
            overlap_penalty = 0.0
            desk_overlap_penalty = 0.0
            for label, ob in obstacle_boxes:
                overlap_penalty += box_overlap_area(clear, ob) * (180.0 if label == "bed" else 120.0)
                desk_overlap_penalty += box_overlap_area(box, ob) * 260.0
            door_penalty = 0.0
            for zone in door_clearance_zones:
                door_penalty += box_overlap_area(box, zone) * 520.0
                door_penalty += box_overlap_area(clear, zone) * 220.0
            access_penalty = 90.0 if side in entrances else 0.0
            avoid_penalty = 45.0 if side in avoid_sides else 0.0
            # Prefer the side/offset with a clear work zone, then nudge toward a corner.
            score = outside * 260.0 + overlap_penalty + desk_overlap_penalty + door_penalty + access_penalty + avoid_penalty - abs(offset) * 0.35
            candidates.append((score, side, (long_dim, depth, height), center, offset, clear))
    candidates.sort(key=lambda item: item[0])
    score, side, dims_xyz, center, offset, clear = candidates[0]
    return {
        "side": side,
        "dims": dims_xyz,
        "center": center,
        "offset": offset,
        "front_clearance_box_xy_m": [round(v, 3) for v in clear],
        "front_clearance_required_m": MIN_DESK_FRONT_CLEARANCE_M,
        "clearance_score": round(score, 3),
    }


def choose_compact_guest_desk_slot(plan: dict[str, Any], room_id: str, *, avoid_sides: set[str], obstacle_boxes: list[tuple[str, list[float]]], preferred_side: str | None = None) -> dict[str, Any]:
    room = base.room_by_id(plan, room_id)
    rb = b(room)
    w, d = dims(room)
    entrances = access_sides(plan, room_id, include_open=True)
    long_dim, depth, height = COMPACT_GUEST_DESK_DIMS
    side_order = ["E", "W", "N", "S"] if w >= d else ["N", "S", "E", "W"]
    if preferred_side in {"N", "S", "E", "W"}:
        side_order = [preferred_side] + [s for s in side_order if s != preferred_side]
    side_order = [s for s in side_order if s not in avoid_sides and s not in entrances] + [s for s in side_order if s not in avoid_sides and s in entrances] + [s for s in side_order if s in avoid_sides]
    door_clearance_zones = door_zones(plan).get(room_id, [])

    candidates: list[tuple[float, str, tuple[float, float, float], tuple[float, float, float], float, list[float]]] = []
    for side in side_order:
        parallel = side_parallel_length(room, side)
        max_offset = max(0.0, parallel / 2.0 - long_dim / 2.0 - 0.20)
        offsets = [0.0]
        if max_offset > 0.05:
            offsets = [max_offset, -max_offset, max_offset * 0.55, -max_offset * 0.55, 0.0]
        for offset in offsets:
            center = side_center_with_offset(room, side, wall_back_inset(depth), offset)
            yaw = center[2]
            dims_xyz = (long_dim, depth, height)
            box = item_box_for_slot((center[0], center[1]), dims_xyz, yaw, clearance=0.01)
            clear = desk_front_clearance_box((center[0], center[1]), side, dims_xyz, yaw)
            outside = max(0.0, rb[0] - clear[0]) + max(0.0, rb[1] - clear[1]) + max(0.0, clear[2] - rb[2]) + max(0.0, clear[3] - rb[3])
            overlap_penalty = 0.0
            desk_overlap_penalty = 0.0
            for label, ob in obstacle_boxes:
                overlap_penalty += box_overlap_area(clear, ob) * (180.0 if label == "bed" else 120.0)
                desk_overlap_penalty += box_overlap_area(box, ob) * 280.0
            door_penalty = 0.0
            for zone in door_clearance_zones:
                door_penalty += box_overlap_area(box, zone) * 540.0
                door_penalty += box_overlap_area(clear, zone) * 220.0
            access_penalty = 110.0 if side in entrances else 0.0
            avoid_penalty = 80.0 if side in avoid_sides else 0.0
            score = outside * 280.0 + overlap_penalty + desk_overlap_penalty + door_penalty + access_penalty + avoid_penalty - abs(offset) * 0.30
            candidates.append((score, side, dims_xyz, center, offset, clear))
    candidates.sort(key=lambda item: item[0])
    score, side, dims_xyz, center, offset, clear = candidates[0]
    return {
        "side": side,
        "dims": dims_xyz,
        "center": center,
        "offset": offset,
        "front_clearance_box_xy_m": [round(v, 3) for v in clear],
        "front_clearance_required_m": MIN_DESK_FRONT_CLEARANCE_M,
        "clearance_score": round(score, 3),
    }


def _desk_rule_front_overlap(rule: dict[str, Any], obstacle_boxes: list[tuple[str, list[float]]]) -> float:
    clear = rule.get("front_clearance_box_xy_m") or []
    if len(clear) < 4:
        return 999.0
    return sum(box_overlap_area(clear, box) for _, box in obstacle_boxes)


def desk_front_clearance_blocked_by_obstacles_v16_21p(
    desk_box: list[float],
    side: str,
    obstacle_boxes: list[tuple[str, list[float]]],
    *,
    min_overlap_m2: float = 0.025,
) -> tuple[bool, float, str | None]:
    if side not in {"N", "S", "E", "W"}:
        return True, 999.0, "invalid_side"
    clear = desk_front_clearance_box_from_box(desk_box, side)
    worst_overlap = 0.0
    worst_label: str | None = None
    for label, box in obstacle_boxes:
        overlap = box_overlap_area(clear, box)
        if overlap > worst_overlap:
            worst_overlap = overlap
            worst_label = label
    return worst_overlap > float(min_overlap_m2), round(float(worst_overlap), 5), worst_label


def select_guest_desk_rule_after_actual_bed_v16_16(
    plan: dict[str, Any],
    room_id: str,
    *,
    bed_side: str,
    actual_bed_box: list[float],
    preferred_side: str | None = None,
) -> dict[str, Any]:
    obstacle_boxes = [("bed", actual_bed_box)]
    full_rule = choose_desk_slot(
        plan,
        room_id,
        avoid_sides={bed_side},
        obstacle_boxes=obstacle_boxes,
        preferred_side=preferred_side,
    )
    full_rule["procedural_kind"] = "bedroom_desk"
    full_overlap = _desk_rule_front_overlap(full_rule, obstacle_boxes)
    if full_overlap <= 0.03:
        return full_rule
    compact_rule = choose_compact_guest_desk_slot(
        plan,
        room_id,
        avoid_sides={bed_side},
        obstacle_boxes=obstacle_boxes,
        preferred_side=preferred_side,
    )
    compact_rule["procedural_kind"] = "bedroom_desk_compact"
    compact_overlap = _desk_rule_front_overlap(compact_rule, obstacle_boxes)
    if compact_overlap + 1e-6 < full_overlap:
        compact_rule["clearance_repair_v16_16"] = {
            "reason": "actual_bed_bbox_blocks_full_guest_desk_front_clearance",
            "full_rule_overlap_area_m2": round(float(full_overlap), 5),
            "compact_rule_overlap_area_m2": round(float(compact_overlap), 5),
        }
        return compact_rule
    return full_rule


def compact_dining_tableware_plan(seat_count: int) -> list[dict[str, Any]]:
    plate_dims = (0.14, 0.14, 0.025)
    cup_dims = (0.065, 0.065, 0.105)
    if seat_count >= 4:
        plate_offsets = [(-0.16, -0.09), (0.16, -0.09), (-0.16, 0.09), (0.16, 0.09)]
    else:
        plate_offsets = [(-0.12, 0.0), (0.12, 0.0)]
    plan: list[dict[str, Any]] = []
    for idx, off in enumerate(plate_offsets, start=1):
        cup_off = (off[0] * 0.72, off[1] + (0.045 if off[1] <= 0 else -0.045))
        plan.append({"role": "cup", "kind": "dining_plate", "suffix": f"plate_{idx}", "local_offset": off, "dims": plate_dims})
        plan.append({"role": "cup", "kind": "table_cup", "suffix": f"cup_{idx}", "local_offset": cup_off, "dims": cup_dims})
    return plan


def fridge_clearance_box(room: dict[str, Any], center: tuple[float, float], side: str, dims_xyz: tuple[float, float, float], clearance_depth: float = FRIDGE_FRONT_CLEARANCE_M) -> list[float]:
    width, depth, _ = dims_xyz
    cx, cy = center
    if side == "N":
        return [cx - width / 2.0, cy - depth / 2.0 - clearance_depth, cx + width / 2.0, cy - depth / 2.0]
    if side == "S":
        return [cx - width / 2.0, cy + depth / 2.0, cx + width / 2.0, cy + depth / 2.0 + clearance_depth]
    if side == "E":
        return [cx - depth / 2.0 - clearance_depth, cy - width / 2.0, cx - depth / 2.0, cy + width / 2.0]
    return [cx + depth / 2.0, cy - width / 2.0, cx + depth / 2.0 + clearance_depth, cy + width / 2.0]


def box_inside_room(room: dict[str, Any], box: list[float], tol: float = 0.02) -> bool:
    x0, y0, x1, y1 = b(room)
    return box[0] >= x0 - tol and box[1] >= y0 - tol and box[2] <= x1 + tol and box[3] <= y1 + tol


def _bbox_from_polygon(points: list[list[float]]) -> list[float]:
    xs = [float(p[0]) for p in points]
    ys = [float(p[1]) for p in points]
    return [min(xs), min(ys), max(xs), max(ys)]


def bath_door_keepout_boxes(plan: dict[str, Any], room_id: str = "bath") -> list[list[float]]:
    """Return precise swing keep-outs for bathroom doors.

    The old shower selector used the broad `door_zones` buffer and then
    excluded every side containing a door.  That made a compact shower fall
    back to an arbitrary corner, while its layout slot still claimed another
    wall.  Fixture selection only needs the actual opening/swing keep-out, so
    keep the side available outside that local segment.
    """
    out: list[list[float]] = []
    for door in plan.get("doors", []):
        if room_id not in door.get("room_ids", []):
            continue
        out.append(_bbox_from_polygon(door_keep_out_for_room(plan, door, room_id, depth=0.88)))
    return out


def side_from_yaw_v16_22(yaw: float) -> str:
    best_side = "S"
    best_delta = 999.0
    for side, side_yaw in SIDE_YAW.items():
        delta = yaw_abs_diff_v16_22(float(yaw), float(side_yaw))
        if delta < best_delta:
            best_side = side
            best_delta = delta
    return best_side


def bath_fixture_offsets_v16_22(
    room: dict[str, Any],
    side: str,
    dims_xyz: tuple[float, float, float],
    yaw: float,
) -> list[float]:
    item = {"dimensions_m": list(dims_xyz)}
    width_xy, depth_xy = base.dims_xy(item, yaw)
    parallel_footprint = width_xy if side in {"N", "S"} else depth_xy
    half_span = max(0.0, side_parallel_length(room, side) / 2.0 - parallel_footprint / 2.0 - 0.10)
    raw_offsets = [0.0, -half_span, half_span, -half_span * 0.55, half_span * 0.55, -0.35, 0.35, -0.20, 0.20]
    out: list[float] = []
    for offset in raw_offsets:
        rounded = round(float(offset), 4)
        if rounded not in out:
            out.append(rounded)
    return out


def bath_fixture_clearance_ok_v16_22(
    room: dict[str, Any],
    fixture_box: list[float],
    side: str,
    *,
    obstacle_boxes: list[list[float]],
    door_boxes: list[list[float]],
) -> bool:
    clear = fixture_front_clearance_box_v16_22(fixture_box, side)
    if clear is None or not box_inside_room(room, clear, tol=0.02):
        return False
    if any(box_overlap_area(clear, door_box) > BATH_FRONT_CLEARANCE_OVERLAP_TOL_M2_V16_22 for door_box in door_boxes):
        return False
    if any(box_overlap_area(clear, obstacle) > BATH_FRONT_CLEARANCE_OVERLAP_TOL_M2_V16_22 for obstacle in obstacle_boxes):
        return False
    return True


def bath_wall_flush_candidate_clearance_ok_v16_22(
    plan: dict[str, Any],
    room_id: str,
    role: str,
    side: str,
    fixture_box: list[float],
    *,
    obstacle_boxes: list[list[float]] | None = None,
) -> bool:
    if room_id != "bath" or role not in {"toilet", "sink", "shower", "bathtub"}:
        return True
    room = base.room_by_id(plan, room_id)
    return bath_fixture_clearance_ok_v16_22(
        room,
        fixture_box,
        side,
        obstacle_boxes=obstacle_boxes or [],
        door_boxes=bath_door_keepout_boxes(plan, room_id),
    )


def bath_ordered_sides_v16_22(
    plan: dict[str, Any],
    room_id: str,
    *,
    preferred_side: str | None = None,
    avoid_sides: set[str] | None = None,
) -> list[str]:
    sides = side_order_for_room(plan, room_id)
    access = access_sides(plan, room_id, include_open=True)
    if preferred_side in {"N", "S", "E", "W"}:
        sides = [preferred_side] + [side for side in sides if side != preferred_side]
    avoid = avoid_sides or set()
    ordered = [side for side in sides if side not in access and side not in avoid]
    ordered += [side for side in sides if side not in access and side in avoid]
    ordered += [side for side in sides if side in access and side not in avoid]
    ordered += [side for side in sides if side in access and side in avoid]
    out: list[str] = []
    for side in ordered:
        if side in {"N", "S", "E", "W"} and side not in out:
            out.append(side)
    return out


def choose_bath_toilet_sink_slots_v16_22(
    plan: dict[str, Any],
    room: dict[str, Any],
    *,
    preferred_toilet: str | None = None,
    preferred_sink: str | None = None,
) -> dict[str, dict[str, Any]]:
    room_id = str(room.get("room_id", "bath"))
    door_boxes = bath_door_keepout_boxes(plan, room_id)
    access = access_sides(plan, room_id, include_open=True)
    toilet_dims = FIXED_ASSET_DIMS["toilet"]
    sink_dims = FIXED_ASSET_DIMS["bath_sink"]
    toilet_sides = bath_ordered_sides_v16_22(plan, room_id, preferred_side=preferred_toilet)
    best: tuple[float, dict[str, dict[str, Any]]] | None = None
    for toilet_side_index, toilet_side in enumerate(toilet_sides):
        tx0, ty0, tyaw = side_center_with_offset(room, toilet_side, wall_back_inset(toilet_dims[1]), 0.0)
        for toilet_offset in bath_fixture_offsets_v16_22(room, toilet_side, toilet_dims, tyaw):
            tx, ty, tyaw = side_center_with_offset(room, toilet_side, wall_back_inset(toilet_dims[1]), toilet_offset)
            toilet_box = item_box_for_slot((tx, ty), toilet_dims, tyaw, clearance=0.018)
            if not box_inside_room(room, toilet_box, tol=0.012):
                continue
            if any(box_overlap_area(toilet_box, door_box) > 0.008 for door_box in door_boxes):
                continue
            if not bath_fixture_clearance_ok_v16_22(room, toilet_box, toilet_side, obstacle_boxes=[], door_boxes=door_boxes):
                continue
            sink_sides = bath_ordered_sides_v16_22(
                plan,
                room_id,
                preferred_side=preferred_sink,
                avoid_sides={toilet_side},
            )
            for sink_side_index, sink_side in enumerate(sink_sides):
                _sx0, _sy0, syaw = side_center_with_offset(room, sink_side, wall_back_inset(sink_dims[1]), 0.0)
                for sink_offset in bath_fixture_offsets_v16_22(room, sink_side, sink_dims, syaw):
                    sx, sy, syaw = side_center_with_offset(room, sink_side, wall_back_inset(sink_dims[1]), sink_offset)
                    sink_box = item_box_for_slot((sx, sy), sink_dims, syaw, clearance=0.018)
                    if not box_inside_room(room, sink_box, tol=0.012):
                        continue
                    if any(box_overlap_area(sink_box, door_box) > 0.008 for door_box in door_boxes):
                        continue
                    if box_overlap_area(sink_box, toilet_box) > 0.008:
                        continue
                    if not bath_fixture_clearance_ok_v16_22(room, sink_box, sink_side, obstacle_boxes=[toilet_box], door_boxes=door_boxes):
                        continue
                    toilet_clear = fixture_front_clearance_box_v16_22(toilet_box, toilet_side)
                    if toilet_clear and box_overlap_area(toilet_clear, sink_box) > BATH_FRONT_CLEARANCE_OVERLAP_TOL_M2_V16_22:
                        continue
                    score = (
                        toilet_side_index * 2.0
                        + sink_side_index * 2.0
                        + abs(float(toilet_offset)) * 0.25
                        + abs(float(sink_offset)) * 0.25
                        + (6.0 if toilet_side in access else 0.0)
                        + (6.0 if sink_side in access else 0.0)
                        + (2.0 if toilet_side == sink_side else 0.0)
                    )
                    candidate = {
                        "toilet": {
                            "side": toilet_side,
                            "center": (tx, ty),
                            "yaw": tyaw,
                        },
                        "sink": {
                            "side": sink_side,
                            "center": (sx, sy),
                            "yaw": syaw,
                        },
                    }
                    if best is None or score < best[0]:
                        best = (score, candidate)
    if best is not None:
        return best[1]

    sides = side_order_for_room(plan, room_id)
    non_access = [side for side in sides if side not in access] or sides
    toilet_side = preferred_toilet if preferred_toilet in non_access else non_access[0]
    sink_side = preferred_sink if preferred_sink in non_access and preferred_sink != toilet_side else next(
        (side for side in non_access if side != toilet_side),
        OPPOSITE_SIDE.get(toilet_side, "N"),
    )
    tx, ty, tyaw = side_center_with_offset(room, toilet_side, wall_back_inset(toilet_dims[1]), 0.0)
    sx, sy, syaw = side_center_with_offset(room, sink_side, wall_back_inset(sink_dims[1]), 0.0)
    return {
        "toilet": {"side": toilet_side, "center": (tx, ty), "yaw": tyaw},
        "sink": {"side": sink_side, "center": (sx, sy), "yaw": syaw},
    }


def bath_fixture_candidate_poses_v16_22(
    plan: dict[str, Any],
    room: dict[str, Any],
    role: str,
    dims_xyz: tuple[float, float, float],
    *,
    preferred_side: str | None = None,
    relation: str | None = None,
) -> list[dict[str, Any]]:
    room_id = str(room.get("room_id", "bath"))
    door_boxes = bath_door_keepout_boxes(plan, room_id)
    access = access_sides(plan, room_id, include_open=True)
    sides = bath_ordered_sides_v16_22(plan, room_id, preferred_side=preferred_side)
    out: list[dict[str, Any]] = []
    for side_index, side in enumerate(sides):
        _cx, _cy, yaw0 = side_center_with_offset(room, side, wall_back_inset(dims_xyz[1]), 0.0)
        for offset in bath_fixture_offsets_v16_22(room, side, dims_xyz, yaw0):
            cx, cy, yaw = side_center_with_offset(room, side, wall_back_inset(dims_xyz[1]), offset)
            box = item_box_for_slot((cx, cy), dims_xyz, yaw, clearance=0.012)
            if not box_inside_room(room, box, tol=0.012):
                continue
            if any(box_overlap_area(box, door_box) > 0.008 for door_box in door_boxes):
                continue
            out.append({
                "role": role,
                "side": side,
                "center": (cx, cy),
                "yaw": yaw,
                "dims": dims_xyz,
                "box": box,
                "relation": relation,
                "score_bias": side_index * 1.5 + abs(float(offset)) * 0.12 + (4.0 if side in access else 0.0),
            })
    return out


def choose_compact_bath_fixture_bundle_v16_22(
    plan: dict[str, Any],
    room: dict[str, Any],
    *,
    preferred_toilet: str | None = None,
    preferred_sink: str | None = None,
    preferred_wet: str | None = None,
) -> dict[str, dict[str, Any]] | None:
    """Jointly choose toilet, vanity, and compact shower for very small baths."""
    room_id = str(room.get("room_id", "bath"))
    door_boxes = bath_door_keepout_boxes(plan, room_id)
    toilet_candidates = bath_fixture_candidate_poses_v16_22(
        plan,
        room,
        "toilet",
        FIXED_ASSET_DIMS["toilet"],
        preferred_side=preferred_toilet,
    )
    sink_candidates = bath_fixture_candidate_poses_v16_22(
        plan,
        room,
        "sink",
        FIXED_ASSET_DIMS["bath_sink"],
        preferred_side=preferred_sink,
    )
    shower_candidates: list[dict[str, Any]] = []
    for dim_index, (sx_dim, sy_dim, sz_dim, relation) in enumerate([
        (0.74, 0.74, 1.85, "compact_corner_shower_bundle_fit_v16_22"),
        (0.62, 0.62, 1.85, "ultra_compact_corner_shower_bundle_fit_v16_22"),
        (0.54, 0.54, 1.85, "micro_wet_corner_shower_bundle_fit_v16_22"),
    ]):
        for candidate in bath_fixture_candidate_poses_v16_22(
            plan,
            room,
            "shower",
            (sx_dim, sy_dim, sz_dim),
            preferred_side=preferred_wet,
            relation=relation,
        ):
            candidate["score_bias"] = float(candidate.get("score_bias", 0.0)) + dim_index * 6.0
            shower_candidates.append(candidate)

    best: tuple[float, dict[str, dict[str, Any]]] | None = None
    for toilet in toilet_candidates:
        if not bath_fixture_clearance_ok_v16_22(
            room,
            toilet["box"],
            str(toilet["side"]),
            obstacle_boxes=[],
            door_boxes=door_boxes,
        ):
            continue
        for sink in sink_candidates:
            if box_overlap_area(toilet["box"], sink["box"]) > 0.008:
                continue
            if not bath_fixture_clearance_ok_v16_22(
                room,
                sink["box"],
                str(sink["side"]),
                obstacle_boxes=[toilet["box"]],
                door_boxes=door_boxes,
            ):
                continue
            toilet_clear = fixture_front_clearance_box_v16_22(toilet["box"], str(toilet["side"]))
            if toilet_clear and box_overlap_area(toilet_clear, sink["box"]) > BATH_FRONT_CLEARANCE_OVERLAP_TOL_M2_V16_22:
                continue
            for shower in shower_candidates:
                if box_overlap_area(toilet["box"], shower["box"]) > 0.008 or box_overlap_area(sink["box"], shower["box"]) > 0.008:
                    continue
                if not bath_fixture_clearance_ok_v16_22(
                    room,
                    shower["box"],
                    str(shower["side"]),
                    obstacle_boxes=[toilet["box"], sink["box"]],
                    door_boxes=door_boxes,
                ):
                    continue
                sink_clear = fixture_front_clearance_box_v16_22(sink["box"], str(sink["side"]))
                if sink_clear and box_overlap_area(sink_clear, shower["box"]) > BATH_FRONT_CLEARANCE_OVERLAP_TOL_M2_V16_22:
                    continue
                if toilet_clear and box_overlap_area(toilet_clear, shower["box"]) > BATH_FRONT_CLEARANCE_OVERLAP_TOL_M2_V16_22:
                    continue
                shower_clear = fixture_front_clearance_box_v16_22(shower["box"], str(shower["side"]))
                if shower_clear and (
                    box_overlap_area(shower_clear, toilet["box"]) > BATH_FRONT_CLEARANCE_OVERLAP_TOL_M2_V16_22
                    or box_overlap_area(shower_clear, sink["box"]) > BATH_FRONT_CLEARANCE_OVERLAP_TOL_M2_V16_22
                ):
                    continue
                score = (
                    float(toilet.get("score_bias", 0.0))
                    + float(sink.get("score_bias", 0.0))
                    + float(shower.get("score_bias", 0.0))
                    + (0.0 if str(toilet["side"]) != str(sink["side"]) else 1.5)
                    + (0.0 if str(shower["side"]) not in {str(toilet["side"]), str(sink["side"])} else 0.5)
                )
                candidate = {
                    "toilet": toilet,
                    "sink": sink,
                    "wet": shower,
                }
                if best is None or score < best[0]:
                    best = (score, candidate)
    if best is None:
        return None
    return best[1]


def choose_bath_shower_slot_v16_1(
    plan: dict[str, Any],
    room: dict[str, Any],
    *,
    toilet_center: tuple[float, float],
    toilet_yaw: float,
    toilet_side: str | None = None,
    sink_center: tuple[float, float],
    sink_yaw: float,
    sink_side: str | None = None,
    preferred_side: str | None = None,
) -> dict[str, Any] | None:
    """Choose a compact shower slot from real footprint constraints.

    The candidate is evaluated against the room boundary, exact door swing
    keep-outs, and the already selected toilet/vanity boxes.  This means the
    slot metadata and the eventual procedural entity share one center, yaw,
    footprint, and wall anchor.
    """
    toilet_side = toilet_side if toilet_side in {"N", "S", "E", "W"} else side_from_yaw_v16_22(toilet_yaw)
    sink_side = sink_side if sink_side in {"N", "S", "E", "W"} else side_from_yaw_v16_22(sink_yaw)
    toilet_box = item_box_for_slot(toilet_center, FIXED_ASSET_DIMS["toilet"], toilet_yaw, clearance=0.015)
    sink_box = item_box_for_slot(sink_center, FIXED_ASSET_DIMS["bath_sink"], sink_yaw, clearance=0.015)
    toilet_clear = fixture_front_clearance_box_v16_22(toilet_box, toilet_side)
    sink_clear = fixture_front_clearance_box_v16_22(sink_box, sink_side)
    fixture_clearances = [clear for clear in [toilet_clear, sink_clear] if clear is not None]
    door_boxes = bath_door_keepout_boxes(plan, str(room.get("room_id", "bath")))
    access = access_sides(plan, str(room.get("room_id", "bath")), include_open=True)
    base_order = ["S", "E", "W", "N"]
    if preferred_side in {"N", "S", "E", "W"}:
        base_order = [preferred_side] + [s for s in base_order if s != preferred_side]
    # Solid sides are preferred, but a door wall is still legal away from the
    # opening.  A small penalty keeps the result stable across equivalent fits.
    base_order = [s for s in base_order if s not in access] + [s for s in base_order if s in access]
    candidates: list[tuple[float, dict[str, Any]]] = []
    shower_dim_options = [
        (0.74, 0.74, 1.85, "compact_corner_shower_fit_v16_1"),
        (0.62, 0.62, 1.85, "ultra_compact_corner_shower_fit_v16_22"),
        (0.54, 0.54, 1.85, "micro_wet_corner_shower_fit_v16_22"),
    ]
    for dim_index, (sx_dim, sy_dim, sz_dim, relation) in enumerate(shower_dim_options):
        shower_dims = (sx_dim, sy_dim, sz_dim)
        for side_index, side in enumerate(base_order):
            parallel = side_parallel_length(room, side)
            half_span = max(0.0, parallel / 2.0 - shower_dims[0] / 2.0 - 0.08)
            offsets = [0.0, -half_span, half_span, -half_span * 0.55, half_span * 0.55]
            seen_offsets: set[float] = set()
            for offset in offsets:
                offset = round(float(offset), 4)
                if offset in seen_offsets:
                    continue
                seen_offsets.add(offset)
                cx, cy, yaw = side_center_with_offset(room, side, wall_back_inset(shower_dims[1]), offset)
                box = item_box_for_slot((cx, cy), shower_dims, yaw, clearance=0.012)
                if not box_inside_room(room, box, tol=0.012):
                    continue
                if any(box_overlap_area(box, dz) > 0.008 for dz in door_boxes):
                    continue
                if box_overlap_area(box, toilet_box) > 0.008 or box_overlap_area(box, sink_box) > 0.008:
                    continue
                if any(box_overlap_area(box, clear) > BATH_FRONT_CLEARANCE_OVERLAP_TOL_M2_V16_22 for clear in fixture_clearances):
                    continue
                if not bath_fixture_clearance_ok_v16_22(room, box, side, obstacle_boxes=[toilet_box, sink_box], door_boxes=door_boxes):
                    continue
                score = (
                    shower_dims[0] * shower_dims[1] * 100.0
                    - dim_index * 8.0
                    - side_index * 1.5
                    - (0.65 if side in access else 0.0)
                    - abs(offset) * 0.04
                )
                candidates.append((score, {
                    "side": side,
                    "center": (cx, cy),
                    "yaw": yaw,
                    "dims": shower_dims,
                    "relation": relation,
                }))
    if not candidates:
        return None
    candidates.sort(key=lambda item: item[0], reverse=True)
    return candidates[0][1]


def choose_bath_bathtub_slot_v16_21(
    plan: dict[str, Any],
    room: dict[str, Any],
    *,
    toilet_center: tuple[float, float],
    toilet_yaw: float,
    toilet_side: str | None = None,
    sink_center: tuple[float, float],
    sink_yaw: float,
    sink_side: str | None = None,
    preferred_side: str | None = None,
) -> dict[str, Any] | None:
    bathtub_dims = FIXED_ASSET_DIMS["bathtub"]
    toilet_side = toilet_side if toilet_side in {"N", "S", "E", "W"} else side_from_yaw_v16_22(toilet_yaw)
    sink_side = sink_side if sink_side in {"N", "S", "E", "W"} else side_from_yaw_v16_22(sink_yaw)
    toilet_box = item_box_for_slot(toilet_center, FIXED_ASSET_DIMS["toilet"], toilet_yaw, clearance=0.018)
    sink_box = item_box_for_slot(sink_center, FIXED_ASSET_DIMS["bath_sink"], sink_yaw, clearance=0.018)
    toilet_clear = fixture_front_clearance_box_v16_22(toilet_box, toilet_side)
    sink_clear = fixture_front_clearance_box_v16_22(sink_box, sink_side)
    fixture_clearances = [clear for clear in [toilet_clear, sink_clear] if clear is not None]
    door_boxes = bath_door_keepout_boxes(plan, str(room.get("room_id", "bath")))
    access = access_sides(plan, str(room.get("room_id", "bath")), include_open=True)
    base_order = ["N", "S", "E", "W"] if side_parallel_length(room, "N") >= side_parallel_length(room, "E") else ["E", "W", "N", "S"]
    if preferred_side in {"N", "S", "E", "W"}:
        base_order = [preferred_side] + [s for s in base_order if s != preferred_side]
    base_order = [s for s in base_order if s not in access] + [s for s in base_order if s in access]
    candidates: list[tuple[float, dict[str, Any]]] = []
    for side_index, side in enumerate(base_order):
        parallel = side_parallel_length(room, side)
        half_span = max(0.0, parallel / 2.0 - bathtub_dims[0] / 2.0 - 0.08)
        offsets = [0.0, -half_span, half_span, -half_span * 0.55, half_span * 0.55]
        seen_offsets: set[float] = set()
        for offset in offsets:
            offset = round(float(offset), 4)
            if offset in seen_offsets:
                continue
            seen_offsets.add(offset)
            cx, cy, yaw = side_center_with_offset(room, side, wall_back_inset(bathtub_dims[1]), offset)
            box = item_box_for_slot((cx, cy), bathtub_dims, yaw, clearance=0.018)
            if not box_inside_room(room, box, tol=0.012):
                continue
            if any(box_overlap_area(box, dz) > 0.008 for dz in door_boxes):
                continue
            if box_overlap_area(box, toilet_box) > 0.008 or box_overlap_area(box, sink_box) > 0.008:
                continue
            if any(box_overlap_area(box, clear) > BATH_FRONT_CLEARANCE_OVERLAP_TOL_M2_V16_22 for clear in fixture_clearances):
                continue
            if not bath_fixture_clearance_ok_v16_22(room, box, side, obstacle_boxes=[toilet_box, sink_box], door_boxes=door_boxes):
                continue
            score = (
                bathtub_dims[0] * bathtub_dims[1] * 100.0
                - side_index * 1.5
                - (0.65 if side in access else 0.0)
                - abs(offset) * 0.04
            )
            candidates.append((score, {
                "side": side,
                "center": (cx, cy),
                "yaw": yaw,
                "dims": bathtub_dims,
                "relation": "bathtub_fit_v16_21_avoids_toilet_sink_door",
            }))
    if not candidates:
        return None
    candidates.sort(key=lambda item: item[0], reverse=True)
    return candidates[0][1]


def choose_fridge_slot(
    plan: dict[str, Any],
    room: dict[str, Any],
    *,
    counter_side: str,
    counter_center: tuple[float, float],
    counter_dims: tuple[float, float, float],
    counter_yaw: float,
    fridge_dims: tuple[float, float, float],
    fridge_order: list[str],
    entrances: set[str],
) -> dict[str, Any]:
    """Pick a refrigerator wall slot with a usable door-swing/front-clearance zone.

    Earlier batches chose the fridge side first and only audited clearance later.
    That let a visually plausible fridge land where its door opened into the
    counter or wall.  This helper scores concrete side/offset candidates using
    the same clearance box as the audit, so bad slots are rejected before 3D.
    """
    counter_box = item_box_for_slot(counter_center, counter_dims, counter_yaw, clearance=0.025)
    ordered = [s for s in fridge_order if s != counter_side and s not in entrances]
    ordered += [s for s in fridge_order if s != counter_side and s in entrances]
    ordered += [s for s in fridge_order if s == counter_side]
    seen: set[str] = set()
    sides = []
    for side in ordered:
        if side in {"N", "S", "E", "W"} and side not in seen:
            sides.append(side)
            seen.add(side)
    best: tuple[float, dict[str, Any]] | None = None
    for side in sides:
        parallel = side_parallel_length(room, side)
        max_offset = max(0.0, parallel / 2.0 - fridge_dims[0] / 2.0 - 0.18)
        offsets = [
            -max_offset,
            max_offset,
            -max_offset * 0.55,
            max_offset * 0.55,
            0.0,
        ]
        # Keep deterministic order while avoiding duplicate zero offsets.
        unique_offsets = []
        for off in offsets:
            roff = round(float(off), 3)
            if roff not in unique_offsets:
                unique_offsets.append(roff)
        for off in unique_offsets:
            fx, fy, fyaw = side_center_with_offset(room, side, wall_back_inset(fridge_dims[1]), off)
            center = (fx, fy)
            fridge_box = item_box_for_slot(center, fridge_dims, fyaw, clearance=0.025)
            clear = fridge_clearance_box(room, center, side, fridge_dims)
            clearance_overlap = box_overlap_area(clear, counter_box)
            box_penalty = 0.0 if box_inside_room(room, fridge_box) else 100.0
            clearance_room_penalty = 0.0 if box_inside_room(room, clear) else 80.0
            overlap_penalty = clearance_overlap * 120.0
            access_penalty = 20.0 if side in entrances else 0.0
            same_side_penalty = 10.0 if side == counter_side else 0.0
            score = box_penalty + clearance_room_penalty + overlap_penalty + access_penalty + same_side_penalty
            candidate = {
                "side": side,
                "center": center,
                "yaw": fyaw,
                "clearance_box_xy_m": clear,
                "score": round(score, 4),
                "counter_clearance_overlap_m2": round(clearance_overlap, 4),
            }
            if best is None or score < best[0]:
                best = (score, candidate)
    if best is not None:
        return best[1]
    fx, fy, fyaw = side_center_with_offset(room, OPPOSITE_SIDE.get(counter_side, "E"), wall_back_inset(fridge_dims[1]), 0.0)
    return {
        "side": OPPOSITE_SIDE.get(counter_side, "E"),
        "center": (fx, fy),
        "yaw": fyaw,
        "clearance_box_xy_m": fridge_clearance_box(room, (fx, fy), OPPOSITE_SIDE.get(counter_side, "E"), fridge_dims),
        "score": 999.0,
        "counter_clearance_overlap_m2": 999.0,
    }



def fallback_astra_style_layout_brief(plan: dict[str, Any], *, reason: str = "deterministic_fallback") -> dict[str, Any]:
    """A small, explicit layout brief distilled from the Astra reference model.

    The brief is not a renderer. It only supplies room-level semantic preferences
    that the deterministic compiler must still verify against RPLAN geometry.
    """
    return {
        "source": "astra_reference_distilled_v14",
        "status": reason,
        "rooms": {
            "master": {
                "bed_headboard_side": "N",
                "wardrobe_side": "W",
                "principles": ["headboard on quiet solid wall", "two-side circulation where possible", "storage on a separate wall"]
            },
            "guest": {
                "bed_headboard_side": "N",
                "wardrobe_side": "E",
                "desk_side": "S",
                "bookcase_side": "S",
                "principles": ["single bed does not face door directly", "desk and bookcase form one study corner"]
            },
            "kitchen": {
                "counter_side": "N",
                "fridge_side": "W",
                "principles": ["Chinese kitchen work run: wash, prep, cook", "fridge door opens toward clear aisle"]
            },
            "bath": {
                "toilet_side": "W",
                "sink_side": "E",
                "wet_side": "S",
                "principles": ["no bathtub unless room fits", "wet fixture stays away from the door side", "fixtures keep front operation clearance"]
            },
            "living": {
                "media_side": "N",
                "sofa_side": "S",
                "principles": ["TV/media console must use a solid wall, never a balcony/open-passage edge", "sofa faces TV", "coffee table centered between", "plants and lamps stay in corners"]
            }
        }
    }


def call_astra_layout_brief(plan: dict[str, Any]) -> dict[str, Any]:
    if os.environ.get("RHG_USE_ASTRA_LAYOUT_BRIEF", "0") != "1":
        return fallback_astra_style_layout_brief(plan, reason="api_disabled")
    api_key = os.environ.get("OPENAI_API_KEY")
    base_url = os.environ.get("OPENAI_BASE_URL") or os.environ.get("OPENAI_API_BASE")
    if not api_key or not base_url:
        return fallback_astra_style_layout_brief(plan, reason="missing_api_env")
    model = os.environ.get("RHG_ASTRA_MODEL", "gpt-6-astra")
    rooms = []
    for room in plan.get("rooms", []):
        x0, y0, x1, y1 = b(room)
        rooms.append({
            "room_id": room.get("room_id"),
            "room_type": room.get("room_type"),
            "bounds_m": [round(x0, 3), round(y0, 3), round(x1, 3), round(y1, 3)],
            "size_m": [round(x1 - x0, 3), round(y1 - y0, 3)],
            "access_sides": sorted(access_sides(plan, room.get("room_id", ""), include_open=True)) if room.get("room_id") else [],
        })
    prompt = {
        "task": "Return a JSON layout brief for a realistic Chinese apartment. Choose wall sides only from N/S/E/W. Do not place beds sideways across the room. Keep wardrobes against walls with usable front clearance. Kitchen must support wash-prep-cook and fridge access. Bathroom must avoid bathtub unless it truly fits.",
        "rooms": rooms,
        "required_schema": {
            "rooms": {
                "master": {"bed_headboard_side": "N|S|E|W", "wardrobe_side": "N|S|E|W"},
                "guest": {"bed_headboard_side": "N|S|E|W", "wardrobe_side": "N|S|E|W", "desk_side": "N|S|E|W", "bookcase_side": "N|S|E|W"},
                "kitchen": {"counter_side": "N|S|E|W", "fridge_side": "N|S|E|W"},
                "bath": {"toilet_side": "N|S|E|W", "sink_side": "N|S|E|W", "wet_side": "N|S|E|W"},
                "living": {"media_side": "N|S|E|W", "sofa_side": "N|S|E|W"}
            }
        }
    }
    body = json.dumps({
        "model": model,
        "messages": [
            {"role": "system", "content": "You are Astra acting as a residential interior layout director. Output only valid JSON."},
            {"role": "user", "content": json.dumps(prompt, ensure_ascii=False)},
        ],
        "temperature": 0.1,
        "response_format": {"type": "json_object"},
    }).encode("utf-8")
    cached = read_astra_cache("layout_brief", body)
    if cached is not None:
        return cached
    req = urllib.request.Request(
        base_url.rstrip("/") + "/chat/completions",
        data=body,
        headers={"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=float(os.environ.get("RHG_ASTRA_TIMEOUT_S", "18"))) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        content = data["choices"][0]["message"]["content"]
        brief = json.loads(content)
        if not isinstance(brief, dict):
            raise ValueError("Astra brief is not an object")
        brief.setdefault("source", "gpt6_astra_layout_brief_v14")
        brief.setdefault("status", "api_ok")
        brief["model"] = model
        write_astra_cache("layout_brief", body, brief)
        return brief
    except Exception as exc:
        brief = fallback_astra_style_layout_brief(plan, reason="api_failed")
        brief["api_error"] = f"{type(exc).__name__}: {exc}"
        brief["model"] = model
        return brief


def brief_room(contract: dict[str, Any], room_id: str) -> dict[str, Any]:
    brief = contract.get("astra_layout_brief") or {}
    rooms = brief.get("rooms") if isinstance(brief, dict) else {}
    item = rooms.get(room_id) if isinstance(rooms, dict) else None
    return item if isinstance(item, dict) else {}


def brief_side(contract: dict[str, Any], room_id: str, key: str) -> str | None:
    val = brief_room(contract, room_id).get(key)
    return val if val in {"N", "S", "E", "W"} else None

def build_window_contract_v14(plan: dict[str, Any]) -> list[dict[str, Any]]:
    return [
        {
            "window_id": win.get("window_id"),
            "room_id": win.get("room_id"),
            "room_type": win.get("room_type"),
            "opening_segment_xy_m": opening_segment_for_window(win),
            "clear_width_m": round(float(win.get("window_width_m", 0.0)), 3),
            "sill_height_m": win.get("sill_height_m", WINDOW_SILL_HEIGHT_M),
            "head_height_m": win.get("head_height_m", WINDOW_HEAD_HEIGHT_M),
            "side": win.get("side"),
            "source": win.get("source", "v14_4_exterior_window"),
            **({"glazing": win["glazing"]} if win.get("glazing") else {}),
        }
        for win in plan.get("windows", [])
    ]


def build_metric_layout_contract_v14(plan: dict[str, Any]) -> dict[str, Any]:
    rooms = [
        {
            "room_id": room["room_id"],
            "room_type": room["room_type"],
            "floor_polygon_xy_m": room_polygon_from_bounds(room),
            "bounds_m": [round(float(v), 3) for v in room["bounds_m"]],
        }
        for room in plan.get("rooms", [])
    ]
    windows = build_window_contract_v14(plan)
    portals: list[dict[str, Any]] = []
    for adj in plan.get("topology_adjacencies", []):
        if adj.get("open_connection"):
            interval = adj.get("open_interval_m") or adj.get("overlap_interval_m")
            lo, hi = [float(v) for v in interval]
            line = float(adj["wall_line_m"])
            olo, ohi = lo, hi
            seg = [[round(line, 3), round(olo, 3)], [round(line, 3), round(ohi, 3)]] if adj["wall_orientation"] == "V" else [[round(olo, 3), round(line, 3)], [round(ohi, 3), round(line, 3)]]
            portals.append({
                "portal_id": "open__" + "__".join(adj["room_ids"]),
                "kind": "open_passage",
                "room_ids": adj["room_ids"],
                "opening_segment_xy_m": seg,
                "clear_width_m": round(max(0.0, ohi - olo), 3),
                "opening_height_m": round(float(adj.get("opening_height_m", DOOR_HEIGHT_M)), 3),
                "head_height_m": round(float(adj.get("head_height_m", DOOR_HEIGHT_M)), 3),
                "sill_height_m": 0.0,
                "wall_above_opening_required": True,
                "connection_kind": adj.get("connection_kind", "open_public_connection"),
                "balcony_side_clearance_m": adj.get("balcony_side_clearance_m"),
                "source": "rplan_adjacency_open_public_connection_v14",
            })
    for door in plan.get("doors", []):
        room_ids = list(door.get("room_ids", []))
        # Swing toward private/service room when possible; otherwise the second room.
        swing_room_id = room_ids[0]
        for rid in room_ids:
            rt = room_type(plan, rid)
            if rt in PRIVATE_TYPES or rt in SERVICE_TYPES:
                swing_room_id = rid
                break
        portals.append({
            "portal_id": door["door_id"],
            "kind": "door",
            "room_ids": room_ids,
            "opening_segment_xy_m": opening_segment_for_door(door),
            "clear_width_m": round(float(door.get("door_width_m") or DOOR_WIDTH_M), 3),
            "opening_height_m": round(float(door.get("opening_height_m") or door.get("door_height_m") or DOOR_HEIGHT_M), 3),
            "head_height_m": round(float(door.get("head_height_m") or door.get("door_height_m") or DOOR_HEIGHT_M), 3),
            "sill_height_m": 0.0,
            "wall_above_opening_required": True,
            "wall_thickness_m": 0.20,
            "hinge_side": "left",
            "swing_room_id": swing_room_id,
            "swing_keep_out_polygon_xy_m": door_keep_out_for_room(plan, door, swing_room_id),
            "door_leaf_pose": door_leaf_pose(plan, door, swing_room_id),
            "source": "rplan_shared_wall_selected_access_door_v14",
        })
    return {
        "schema": "robohousegen.metric_layout_contract.v14",
        "source": "RPLAN floorplan seed promoted to RoboHouseGen-style metric contract",
        "wall_thickness_m": 0.20,
        "route_width_m": 1.20,
        "rooms": rooms,
        "portals": portals,
        "windows": windows,
        "door_policy": "one main access door for private/service rooms; open public connections stay as open passages; door swing keep-out generated before furniture placement",
        "astra_layout_brief": call_astra_layout_brief(plan),
    }


def make_slot(slot_id: str, room_id: str, role: str, center: tuple[float, float], yaw: float, *, group: str, wall_anchor: str | None = None, face_target_slot_id: str | None = None, relation: str | None = None, dimensions_hint_m: tuple[float, float, float] | None = None, pool_key: str | None = None, procedural_kind: str | None = None) -> dict[str, Any]:
    out = {
        "slot_id": slot_id,
        "room_id": room_id,
        "role": role,
        "center_xy_m": [round(float(center[0]), 3), round(float(center[1]), 3)],
        "yaw_deg": round(float(yaw), 3),
        "semantic_group": group,
        "layout_authority": "metric_layout_contract_v14",
    }
    if wall_anchor:
        out["wall_anchor"] = wall_anchor
    if face_target_slot_id:
        out["face_target_slot_id"] = face_target_slot_id
    if relation:
        out["relation"] = relation
    if dimensions_hint_m:
        out["dimensions_hint_m"] = [round(float(v), 3) for v in dimensions_hint_m]
    if pool_key:
        out["pool_key"] = pool_key
    if procedural_kind:
        out["procedural_kind"] = procedural_kind
    return annotate_functional_slot_proposal(out, source="metric_layout_contract_v14")


def generate_furniture_layout_slots_v14(plan: dict[str, Any], contract: dict[str, Any], *, bed_slots: list[dict[str, Any]] | None = None) -> list[dict[str, Any]]:
    slots: list[dict[str, Any]] = []
    reserved_beds = {slot['room_id']:slot for slot in (bed_slots or []) if slot.get('role') == 'bed'}
    # Kitchen: fixed Chinese-kitchen functional run. Counter, sink and cooktop are one wall run;
    # refrigerator is fixed-size and placed on a wall with an explicit front clearance box.
    if any(r.get("room_id") == "kitchen" for r in plan.get("rooms", [])):
        room = base.room_by_id(plan, "kitchen")
        x0, y0, x1, y1 = b(room)
        w, d = dims(room)
        entrances = access_sides(plan, "kitchen", include_open=True)
        side_order = ["N", "S", "E", "W"] if w >= d else ["E", "W", "N", "S"]
        preferred_counter_side = brief_side(contract, "kitchen", "counter_side")
        if preferred_counter_side in {"N", "S", "E", "W"}:
            side_order = [preferred_counter_side] + [s for s in side_order if s != preferred_counter_side]
        side_order = [s for s in side_order if s not in entrances] + [s for s in side_order if s in entrances]
        counter_side = side_order[0]
        parallel_len = side_parallel_length(room, counter_side)
        counter_len = max(1.70, min(parallel_len - 0.28, FIXED_ASSET_DIMS["kitchen_counter"][0]))
        counter_depth = FIXED_ASSET_DIMS["kitchen_counter"][1]
        kx, ky, kyaw = side_center_with_offset(room, counter_side, wall_back_inset(counter_depth), 0.0)
        counter_dims = dims_for_side(counter_len, counter_depth, 0.88, counter_side)
        upper_dims = dims_for_side(max(1.20, counter_len * 0.82), FIXED_ASSET_DIMS["kitchen_upper_cabinet"][1], FIXED_ASSET_DIMS["kitchen_upper_cabinet"][2], counter_side)
        # Sink and cooktop are separated along the counter so the kitchen supports wash -> prep -> stir-fry.
        offset = min(counter_len * 0.24, max(0.48, (counter_len - 1.04) / 2.0))
        if counter_side in {"N", "S"}:
            sink_center = (kx - offset, ky)
            cook_center = (kx + offset, ky)
        else:
            sink_center = (kx, ky - offset)
            cook_center = (kx, ky + offset)
        fridge_dims = FIXED_ASSET_DIMS["refrigerator"]
        fridge_order = ["E", "W", "N", "S"]
        preferred_fridge_side = brief_side(contract, "kitchen", "fridge_side")
        if preferred_fridge_side in {"N", "S", "E", "W"}:
            fridge_order = [preferred_fridge_side] + [s for s in fridge_order if s != preferred_fridge_side]
        fridge_rule = choose_fridge_slot(
            plan,
            room,
            counter_side=counter_side,
            counter_center=(kx, ky),
            counter_dims=counter_dims,
            counter_yaw=kyaw,
            fridge_dims=fridge_dims,
            fridge_order=fridge_order,
            entrances=entrances,
        )
        fridge_side = fridge_rule["side"]
        fx, fy = fridge_rule["center"]
        fyaw = fridge_rule["yaw"]
        fclear = fridge_rule["clearance_box_xy_m"]
        slots += [
            make_slot("kitchen_counter", "kitchen", "cabinet", (kx, ky), kyaw, group="kitchen_chinese_work_run", wall_anchor=counter_side, dimensions_hint_m=counter_dims, procedural_kind="kitchen_counter", relation="fixed_counter_run_for_sink_prep_wok"),
            make_slot("kitchen_upper_cabinet", "kitchen", "cabinet", (kx, ky), kyaw, group="kitchen_chinese_work_run", wall_anchor=counter_side, dimensions_hint_m=upper_dims, procedural_kind="kitchen_upper_cabinet", relation="wall_mounted_upper_cabinets_above_counter_run"),
            make_slot("kitchen_sink", "kitchen", "sink", sink_center, kyaw, group="kitchen_chinese_work_run", wall_anchor=counter_side, face_target_slot_id="kitchen_counter", dimensions_hint_m=FIXED_ASSET_DIMS["kitchen_sink"], procedural_kind="kitchen_sink", relation="wash_zone_on_counter"),
            make_slot("kitchen_cooktop", "kitchen", "oven", cook_center, kyaw, group="kitchen_chinese_work_run", wall_anchor=counter_side, face_target_slot_id="kitchen_counter", dimensions_hint_m=FIXED_ASSET_DIMS["cooktop"], procedural_kind="cooktop", relation="stir_fry_cooktop_on_counter"),
            make_slot("kitchen_range_hood", "kitchen", "range_hood", cook_center, kyaw, group="kitchen_chinese_work_run", wall_anchor=counter_side, face_target_slot_id="kitchen_cooktop", dimensions_hint_m=FIXED_ASSET_DIMS["range_hood"], procedural_kind="range_hood", relation="wall_mounted_extractor_above_wok_cooktop"),
            make_slot("kitchen_refrigerator", "kitchen", "refrigerator", (fx, fy), fyaw, group="kitchen_chinese_work_run", wall_anchor=fridge_side, dimensions_hint_m=fridge_dims, procedural_kind="refrigerator", relation="front_clearance_m=0.78"),
        ]
        slots[-1]["front_clearance_box_xy_m"] = [round(v, 3) for v in fclear]
    # Dining.
    if any(r.get("room_id") == "dining" for r in plan.get("rooms", [])):
        dc = c(base.room_by_id(plan, "dining"))
        slots.append(make_slot("dining_table", "dining", "dining_table", dc, 0.0, group="dining_group", dimensions_hint_m=(1.20, 0.80, 0.74)))
    # Bathroom fixtures: bathtub is allowed only when the room actually fits it
    # and the active asset trace can provide a real bathtub; otherwise use shower.
    if any(r.get("room_id") == "bath" for r in plan.get("rooms", [])):
        room = base.room_by_id(plan, "bath")
        sides = side_order_for_room(plan, "bath")
        preferred_toilet = brief_side(contract, "bath", "toilet_side")
        preferred_sink = brief_side(contract, "bath", "sink_side")
        preferred_wet = brief_side(contract, "bath", "wet_side")
        compact_bundle = None
        if not bath_allows_bathtub(room):
            compact_bundle = choose_compact_bath_fixture_bundle_v16_22(
                plan,
                room,
                preferred_toilet=preferred_toilet,
                preferred_sink=preferred_sink,
                preferred_wet=preferred_wet,
            )
        bath_pair = compact_bundle or choose_bath_toilet_sink_slots_v16_22(
            plan,
            room,
            preferred_toilet=preferred_toilet,
            preferred_sink=preferred_sink,
        )
        toilet_rule = bath_pair["toilet"]
        sink_rule = bath_pair["sink"]
        toilet_side = str(toilet_rule["side"])
        sink_side = str(sink_rule["side"])
        tx, ty = tuple(float(v) for v in toilet_rule["center"])
        sx, sy = tuple(float(v) for v in sink_rule["center"])
        tyaw = float(toilet_rule["yaw"])
        syaw = float(sink_rule["yaw"])
        slots.append(make_slot("bath_toilet", "bath", "toilet", (tx, ty), tyaw, group="bathroom_wall_fixtures", wall_anchor=toilet_side, dimensions_hint_m=FIXED_ASSET_DIMS["toilet"], procedural_kind="toilet"))
        slots.append(make_slot("bath_sink", "bath", "sink", (sx, sy), syaw, group="bathroom_wall_fixtures", wall_anchor=sink_side, dimensions_hint_m=FIXED_ASSET_DIMS["bath_sink"], procedural_kind="bath_sink"))
        bathtub_rule = None
        if compact_bundle:
            wet_rule = compact_bundle["wet"]
            wx, wy = tuple(float(v) for v in wet_rule["center"])
            wyaw = float(wet_rule["yaw"])
            wet_side = str(wet_rule["side"])
            shower_dims = tuple(float(v) for v in wet_rule["dims"])
            shower_relation = str(wet_rule.get("relation") or "compact_bath_fixture_bundle_fit_v16_22")
            slots.append(make_slot("bath_shower", "bath", "shower", (wx, wy), wyaw, group="bathroom_wall_fixtures", wall_anchor=wet_side, dimensions_hint_m=shower_dims, procedural_kind="shower_stall", relation=shower_relation))
        elif bath_should_use_bathtub_v16_27(room):
            bathtub_rule = choose_bath_bathtub_slot_v16_21(
                plan,
                room,
                toilet_center=(tx, ty),
                toilet_yaw=tyaw,
                toilet_side=toilet_side,
                sink_center=(sx, sy),
                sink_yaw=syaw,
                sink_side=sink_side,
                preferred_side=preferred_wet,
            )
        if compact_bundle:
            pass
        elif bathtub_rule:
            wx, wy = bathtub_rule["center"]
            wet_side = str(bathtub_rule["side"])
            wyaw = float(bathtub_rule["yaw"])
            bathtub_dims = tuple(float(v) for v in bathtub_rule["dims"])
            slots.append(make_slot("bath_bathtub", "bath", "bathtub", (wx, wy), wyaw, group="bathroom_wall_fixtures", wall_anchor=wet_side, dimensions_hint_m=bathtub_dims, procedural_kind="bathtub", relation=str(bathtub_rule["relation"])))
        else:
            shower_rule = choose_bath_shower_slot_v16_1(
                plan,
                room,
                toilet_center=(tx, ty),
                toilet_yaw=tyaw,
                toilet_side=toilet_side,
                sink_center=(sx, sy),
                sink_yaw=syaw,
                sink_side=sink_side,
                preferred_side=preferred_wet,
            )
            if shower_rule:
                wx, wy = shower_rule["center"]
                wyaw = float(shower_rule["yaw"])
                wet_side = str(shower_rule["side"])
                shower_dims = tuple(float(v) for v in shower_rule["dims"])
                shower_relation = str(shower_rule["relation"])
            else:
                # Keep a deterministic, auditable fallback if an unusually
                # small/custom shell has no valid compact-shower candidate.
                wet_side = next((s for s in sides if s not in {toilet_side, sink_side}), sides[-1])
                wx, wy, wyaw = side_center_with_offset(room, wet_side, wall_back_inset(0.74), 0.0)
                shower_dims = (0.74, 0.74, 1.85)
                shower_relation = "compact_corner_shower_fallback_no_fit"
            slots.append(make_slot("bath_shower", "bath", "shower", (wx, wy), wyaw, group="bathroom_wall_fixtures", wall_anchor=wet_side, dimensions_hint_m=shower_dims, procedural_kind="shower_stall", relation=shower_relation))
        slots.append(make_slot("bath_mirror", "bath", "mirror", (sx, sy), syaw, group="bathroom_wall_fixtures", wall_anchor=sink_side, dimensions_hint_m=(0.42, 0.04, 0.72), procedural_kind="mirror"))
    # Bedrooms: fixed dimension-rule layout. Bed side is selected from room opening/span; storage/desk/bookcase are wall-bound.
    for room_id, primary in [("master", True), ("guest", False)]:
        if not any(r.get("room_id") == room_id for r in plan.get("rooms", [])):
            continue
        bedroom_brief = brief_room(contract, room_id)
        reserved_bed = reserved_beds.get(room_id)
        if reserved_bed is None:
            bed_rule = choose_bed_slot(plan, room_id, primary=primary, preferred_side=bedroom_brief.get("bed_headboard_side"))
        else:
            bed_rule = {'side':reserved_bed['wall_anchor'],
                        'center':(*reserved_bed['center_xy_m'],reserved_bed['yaw_deg']),
                        'dims':reserved_bed['dimensions_hint_m'],
                        'compact':'compact' in str(reserved_bed.get('procedural_kind','')),
                        'access_sides':reserved_bed['access_sides']}
        bed_side = bed_rule["side"]
        bx, by, byaw = bed_rule["center"]
        bed_kind = "master_bed" if primary and not bed_rule["compact"] else "master_bed_compact" if primary else "guest_bed" if not bed_rule["compact"] else "guest_bed_compact"
        slots.append(copy.deepcopy(reserved_bed) if reserved_bed is not None else make_slot(f"{room_id}_bed", room_id, "bed", (bx, by), byaw, group=f"{room_id}_sleep_group", wall_anchor=bed_side, relation="headboard_against_wall_not_access_side", dimensions_hint_m=bed_rule["dims"], procedural_kind=bed_kind))
        slots[-1]["access_sides"] = bed_rule["access_sides"]
        foot_side = OPPOSITE_SIDE.get(bed_side)
        if primary:
            wardrobe_dims = FIXED_ASSET_DIMS["master_wardrobe"]
            wardrobe_avoid = {bed_side}
            if foot_side:
                wardrobe_avoid.add(foot_side)
            wardrobe_rule = choose_wall_slot(plan, room_id, avoid_sides=wardrobe_avoid, long_dim=wardrobe_dims[0], depth=wardrobe_dims[1], height=wardrobe_dims[2], prefer_long_wall=True, offset_sign=1.0, preferred_side=bedroom_brief.get("wardrobe_side"))
            wx, wy, wyaw = wardrobe_rule["center"]
            slots.append(make_slot(f"{room_id}_wardrobe", room_id, "wardrobe", (wx, wy), wyaw, group=f"{room_id}_storage", wall_anchor=wardrobe_rule["side"], relation="master_wardrobe_back_against_wall", dimensions_hint_m=wardrobe_rule["dims"], procedural_kind="wardrobe"))
            if foot_side in {"N", "S", "E", "W"}:
                open_sides = open_connection_sides(plan, room_id)
                foot_side_is_open = foot_side in open_sides
                vanity_dims = FIXED_ASSET_DIMS["vanity_table"]
                vanity_avoid = {bed_side}
                if foot_side_is_open:
                    vanity_avoid |= open_sides
                vanity_rule = choose_wall_slot(
                    plan,
                    room_id,
                    avoid_sides=vanity_avoid,
                    long_dim=vanity_dims[0],
                    depth=vanity_dims[1],
                    height=vanity_dims[2],
                    prefer_long_wall=False,
                    offset_sign=-1.0,
                    preferred_side=None if foot_side_is_open else foot_side,
                )
                vanity_side = str(vanity_rule["side"])
                vx, vy, vyaw = vanity_rule["center"]
                vanity_relation = "vanity_table_on_solid_wall_near_bed_foot_open_side" if foot_side_is_open else "vanity_table_at_bed_foot_wall"
                slots.append(make_slot(f"{room_id}_vanity", room_id, "desk", (vx, vy), vyaw, group=f"{room_id}_bed_foot_group", wall_anchor=vanity_side, relation=vanity_relation, dimensions_hint_m=vanity_rule["dims"], procedural_kind="vanity_table"))
                tv_dims = (1.12, 0.08, 0.64)
                tv_side = vanity_side if foot_side_is_open else foot_side
                tv_anchor = media_wall_anchor_avoiding_windows(plan, base.room_by_id(plan, room_id), room_id, tv_side, tv_dims, wall_back_inset(tv_dims[1]))
                if tv_anchor is None:
                    tv_anchor = side_center_with_offset(base.room_by_id(plan, room_id), tv_side, wall_back_inset(tv_dims[1]), 0.0)
                tx, ty, tyaw = tv_anchor
                tv_relation = "wall_mounted_tv_on_solid_wall_near_bed_foot_open_side" if foot_side_is_open else "wall_mounted_tv_at_bed_foot"
                slots.append(make_slot(f"{room_id}_television", room_id, "television", (tx, ty), tyaw, group=f"{room_id}_bed_foot_group", wall_anchor=tv_side, face_target_slot_id=f"{room_id}_bed", relation=tv_relation, dimensions_hint_m=tv_dims, procedural_kind="television"))
            # Nightstands are only placed if there is side clearance; this avoids blocking a small master room.
        else:
            bed_box = item_box_for_slot((bx, by), bed_rule["dims"], byaw, clearance=0.05)
            preferred_desk_side = bedroom_brief.get("desk_side") or foot_side
            desk_rule = select_guest_desk_rule_after_actual_bed_v16_16(plan, room_id, bed_side=bed_side, actual_bed_box=bed_box, preferred_side=preferred_desk_side)
            dx, dy, dyaw = desk_rule["center"]
            slots.append(make_slot(f"{room_id}_desk", room_id, "desk", (dx, dy), dyaw, group=f"{room_id}_work_corner", wall_anchor=desk_rule["side"], relation=f"desk_back_against_wall_front_clearance_m={MIN_DESK_FRONT_CLEARANCE_M:.2f}", dimensions_hint_m=desk_rule["dims"], procedural_kind="bedroom_desk"))
            slots[-1]["front_clearance_box_xy_m"] = desk_rule["front_clearance_box_xy_m"]
            slots[-1]["front_clearance_required_m"] = round(float(desk_rule["front_clearance_required_m"]), 3)
            slots[-1]["clearance_score"] = desk_rule["clearance_score"]
            desk_front = OPPOSITE_SIDE.get(str(desk_rule["side"]))
            if desk_front:
                ivx, ivy = inward_vector_for_side(str(desk_rule["side"]))
                chair_center = (dx + ivx * 0.64, dy + ivy * 0.64)
                slots.append(make_slot(f"{room_id}_desk_chair", room_id, "dining_chair", chair_center, CHAIR_SIDE_YAW.get(desk_front, 0.0), group=f"{room_id}_work_corner", face_target_slot_id=f"{room_id}_desk", relation="desk_chair_faces_secondary_bedroom_desk", dimensions_hint_m=COMPACT_DESK_CHAIR_DIMS, procedural_kind="desk_chair"))
            # Bookcase stays wall-backed and away from the bed/desk working face.
            book_rule = choose_wall_slot(plan, room_id, avoid_sides={bed_side, desk_rule["side"]}, long_dim=FIXED_ASSET_DIMS["bookcase"][0], depth=FIXED_ASSET_DIMS["bookcase"][1], height=FIXED_ASSET_DIMS["bookcase"][2], prefer_long_wall=False, offset_sign=1.0, preferred_side=bedroom_brief.get("bookcase_side"))
            qx, qy, qyaw = book_rule["center"]
            slots.append(make_slot(f"{room_id}_bookcase", room_id, "cabinet", (qx, qy), qyaw, group=f"{room_id}_work_corner", wall_anchor=book_rule["side"], relation="bookcase_back_against_wall", dimensions_hint_m=book_rule["dims"], procedural_kind="bookcase"))
            wardrobe_dims = FIXED_ASSET_DIMS["guest_wardrobe"]
            wardrobe_rule = choose_wall_slot(plan, room_id, avoid_sides={bed_side, desk_rule["side"], book_rule["side"]}, long_dim=wardrobe_dims[0], depth=wardrobe_dims[1], height=wardrobe_dims[2], prefer_long_wall=True, offset_sign=-1.0, preferred_side=bedroom_brief.get("wardrobe_side"))
            gwx, gwy, gwyaw = wardrobe_rule["center"]
            slots.append(make_slot(f"{room_id}_wardrobe", room_id, "wardrobe", (gwx, gwy), gwyaw, group=f"{room_id}_storage", wall_anchor=wardrobe_rule["side"], relation="secondary_bedroom_wardrobe_back_against_wall", dimensions_hint_m=wardrobe_rule["dims"], procedural_kind="wardrobe"))
    # Living: media wall and sofa face each other. The TV/media console must be
    # backed by a solid wall; open passages and balcony edges are circulation,
    # not TV background walls. Astra/VLM can propose sides, but the metric rule
    # layer is allowed to reject an access/open side.
    if any(r.get("room_id") == "living" for r in plan.get("rooms", [])):
        room = base.room_by_id(plan, "living")
        living_access = access_sides(plan, "living", include_open=True)
        media_dims = FIXED_ASSET_DIMS["media_console"]
        preferred_media = brief_side(contract, "living", "media_side")
        media_side, media_anchor, media_dims = select_living_media_anchor_with_dims_v16_21p(
            plan,
            room,
            preferred_media=preferred_media,
            media_dims=media_dims,
        )
        preferred_sofa = brief_side(contract, "living", "sofa_side")
        opposite_media = OPPOSITE_SIDE.get(media_side)
        # V15.3: the sofa side is derived from the TV/media wall, not from a loose
        # style preference.  This guarantees the sofa local front vector points at
        # the media console even in open-plan living/dining rooms.
        if opposite_media in {"N", "S", "E", "W"}:
            sofa_side = opposite_media
        else:
            sofa_candidates = [s for s in [preferred_sofa, "S", "W", "E", "N"] if s in {"N", "S", "E", "W"} and s != media_side]
            non_access_sofa = [s for s in sofa_candidates if s not in living_access]
            sofa_side = (non_access_sofa or sofa_candidates)[0]
        mx, my, myaw = media_anchor
        clear_windows_overlapping_wall_item(plan, "living", media_side, (mx, my), media_dims, preserve_room_windows=True)
        sx, sy, syaw = slot_wall_anchor(room, sofa_side, 0.78)
        lx, ly = c(room)
        # If the sofa side must be an access side, pull it slightly toward the room
        # center and let the geometry audit catch any residual door conflict.
        if sofa_side in living_access:
            vx, vy = inward_vector_for_side(sofa_side)
            sx += vx * 0.55
            sy += vy * 0.55
        coffee_center = ((mx + sx) / 2.0, (my + sy) / 2.0)
        media_door_overlap, media_open_overlap = wall_anchor_keepout_overlap_v16_15(
            plan,
            "living",
            (float(mx), float(my)),
            media_dims,
            float(myaw),
            clearance=0.018,
        )
        media_anchor_method = (
            "open_side_keepout_ranked_fallback"
            if media_side in open_connection_sides(plan, "living") and media_open_overlap > 0.03
            else "solid_or_door_clear_keepout_ranked"
        )
        media_slot = make_slot("living_media_console", "living", "cabinet", (mx, my), myaw, group="living_media_group", wall_anchor=media_side, dimensions_hint_m=media_dims, procedural_kind="media_console", relation="media_console_on_solid_wall_not_open_passage")
        media_slot["media_anchor_selection_v16_15"] = {
            "method": media_anchor_method,
            "door_overlap_area_m2": round(float(media_door_overlap), 5),
            "open_overlap_area_m2": round(float(media_open_overlap), 5),
            "side": media_side,
            "selected_dimensions_m": [round(float(v), 3) for v in media_dims],
        }
        slots += [
            media_slot,
            make_slot("living_television", "living", "television", (mx, my), myaw, group="living_media_group", wall_anchor=media_side, face_target_slot_id="living_sofa", dimensions_hint_m=(1.20, 0.08, 0.68), procedural_kind="television", relation="tv_panel_centered_on_media_console"),
            make_slot("living_sofa", "living", "sofa", (sx, sy), syaw, group="living_media_group", wall_anchor=sofa_side, face_target_slot_id="living_media_console", dimensions_hint_m=(1.9, 0.82, 0.86), relation="sofa_faces_solid_wall_media_console"),
            make_slot("living_coffee_table", "living", "coffee_table", coffee_center, 0.0, group="living_media_group", dimensions_hint_m=(0.85, 0.52, 0.42), relation="coffee_table_between_sofa_and_media"),
            make_slot("living_rug", "living", "rug", coffee_center, 0.0, group="living_media_group", dimensions_hint_m=(2.2, 1.45, 0.03), relation="rug_under_sofa_coffee_table_group"),
        ]
    # Balcony plant, kept corner-bound.
    if any(r.get("room_id") == "balcony" for r in plan.get("rooms", [])):
        room = base.room_by_id(plan, "balcony")
        x0, y0, x1, y1 = b(room)
        slots.append(make_slot("balcony_plant", "balcony", "plant", (x1 - 0.42, y1 - 0.42), 0.0, group="balcony_corner_decor", dimensions_hint_m=(0.42, 0.42, 0.95)))
    return slots


GARDEN_LOSS_WEIGHTS = {"L_glo": 2.0, "L_pos": 0.5, "L_dis": 1.8, "L_ali": 0.5, "L_rot": 0.5}
RESIDENTIAL_CONSTRAINT_FIRST_LOSS_WEIGHTS = {"L_glo": 2.2, "L_pos": 1.2, "L_dis": 2.0, "L_ali": 0.8, "L_rot": 1.3}
RESIDENTIAL_CONSTRAINT_FIRST_CATEGORIES = ["Global", "Position", "Distance", "Alignment", "Rotation"]
WALL_BACKED_ROLES_FOR_OPT = {"bed", "wardrobe", "cabinet", "desk", "sink", "refrigerator", "toilet", "shower", "bathtub", "sofa"}
CENTER_ROLES_FOR_OPT = {"dining_table", "coffee_table", "rug"}


def manifest_rooms_by_id(manifest: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {str(room.get("room_id")): room for room in manifest.get("floor_plan", {}).get("rooms", [])}


def entity_center_xy(entity: dict[str, Any]) -> tuple[float, float] | None:
    center = entity.get("center_xy_m")
    if not center or len(center) < 2:
        return None
    return float(center[0]), float(center[1])


def room_center_xy(room: dict[str, Any]) -> tuple[float, float]:
    x0, y0, x1, y1 = [float(v) for v in room.get("bounds_m", [0.0, 0.0, 0.0, 0.0])]
    return (x0 + x1) / 2.0, (y0 + y1) / 2.0


def room_diag_m(room: dict[str, Any]) -> float:
    x0, y0, x1, y1 = [float(v) for v in room.get("bounds_m", [0.0, 0.0, 0.0, 0.0])]
    return max(0.01, ((x1 - x0) ** 2 + (y1 - y0) ** 2) ** 0.5)


def distance_xy(a: tuple[float, float], bb: tuple[float, float]) -> float:
    return ((a[0] - bb[0]) ** 2 + (a[1] - bb[1]) ** 2) ** 0.5


def coffee_table_relation_ok_v16_21(
    sofa_center: tuple[float, float],
    media_center: tuple[float, float],
    coffee_center: tuple[float, float],
) -> bool:
    sx, sy = float(sofa_center[0]), float(sofa_center[1])
    mx, my = float(media_center[0]), float(media_center[1])
    cx, cy = float(coffee_center[0]), float(coffee_center[1])
    mid = ((sx + mx) / 2.0, (sy + my) / 2.0)
    if distance_xy((cx, cy), mid) <= 0.70:
        return True
    vx, vy = mx - sx, my - sy
    axis_len = math.hypot(vx, vy)
    if axis_len < 0.75:
        return False
    ux, uy = vx / axis_len, vy / axis_len
    wx, wy = cx - sx, cy - sy
    projection = wx * ux + wy * uy
    lateral = abs(wx * uy - wy * ux)
    sofa_distance = math.hypot(wx, wy)
    return (
        0.55 <= projection <= min(1.70, axis_len - 0.35)
        and lateral <= 0.72
        and 0.45 <= sofa_distance <= 1.85
    )


def coffee_table_gap_candidate_centers_v16_58(
    sofa: dict[str, Any] | None,
    media: dict[str, Any] | None,
    fallback_center: tuple[float, float],
) -> list[tuple[float, float]]:
    centers: list[tuple[float, float]] = [
        (round(float(fallback_center[0]), 3), round(float(fallback_center[1]), 3))
    ]
    if not sofa or not media:
        return centers
    sofa_box = sofa.get("box")
    media_box = media.get("box")
    if not isinstance(sofa_box, (list, tuple)) or not isinstance(media_box, (list, tuple)):
        return centers
    if len(sofa_box) < 4 or len(media_box) < 4:
        return centers
    try:
        sx0, sy0, sx1, sy1 = [float(v) for v in sofa_box[:4]]
        mx0, my0, mx1, my1 = [float(v) for v in media_box[:4]]
    except (TypeError, ValueError):
        return centers
    sofa_center = ((sx0 + sx1) / 2.0, (sy0 + sy1) / 2.0)
    media_center = ((mx0 + mx1) / 2.0, (my0 + my1) / 2.0)
    horizontal = abs(media_center[0] - sofa_center[0]) >= abs(media_center[1] - sofa_center[1])
    additions: list[tuple[float, float]] = []
    if horizontal:
        left_box, right_box = ((sx0, sx1), (mx0, mx1)) if sofa_center[0] <= media_center[0] else ((mx0, mx1), (sx0, sx1))
        gap_lo, gap_hi = left_box[1], right_box[0]
        if gap_hi > gap_lo:
            x = (gap_lo + gap_hi) / 2.0
            y = (sofa_center[1] + media_center[1]) / 2.0
            additions.extend([(x, y), (x, y - 0.18), (x, y + 0.18), (x - 0.10, y), (x + 0.10, y)])
    else:
        low_box, high_box = ((sy0, sy1), (my0, my1)) if sofa_center[1] <= media_center[1] else ((my0, my1), (sy0, sy1))
        gap_lo, gap_hi = low_box[1], high_box[0]
        if gap_hi > gap_lo:
            x = (sofa_center[0] + media_center[0]) / 2.0
            y = (gap_lo + gap_hi) / 2.0
            additions.extend([(x, y), (x - 0.18, y), (x + 0.18, y), (x, y - 0.10), (x, y + 0.10)])
    seen = set(centers)
    for center in additions:
        rounded = (round(float(center[0]), 3), round(float(center[1]), 3))
        if rounded not in seen:
            seen.add(rounded)
            centers.append(rounded)
    return centers


def public_group_slot_center_limit_v16_21(
    *,
    role: str,
    slot_id: str,
    layout_relation: str,
    wall_flush_projected: bool = False,
) -> float:
    if role == "sofa" and slot_id == "living_sofa" and "sofa_faces" in layout_relation:
        return 3.20
    if role == "coffee_table" and slot_id == "living_coffee_table" and "coffee_table_between" in layout_relation:
        return 3.20
    if wall_flush_projected and role in WALL_ANCHORED_ROLES:
        return 2.20 if role == "cabinet" else 1.80
    return 0.72


def nearest_room_edge_distance(room: dict[str, Any], center: tuple[float, float]) -> float:
    x0, y0, x1, y1 = [float(v) for v in room.get("bounds_m", [0.0, 0.0, 0.0, 0.0])]
    return min(abs(center[0] - x0), abs(center[0] - x1), abs(center[1] - y0), abs(center[1] - y1))


def side_distance(room: dict[str, Any], center: tuple[float, float], side: str) -> float:
    x0, y0, x1, y1 = [float(v) for v in room.get("bounds_m", [0.0, 0.0, 0.0, 0.0])]
    return {"N": abs(y1 - center[1]), "S": abs(center[1] - y0), "E": abs(x1 - center[0]), "W": abs(center[0] - x0)}.get(side, nearest_room_edge_distance(room, center))


def entity_front_vector(entity: dict[str, Any]) -> tuple[float, float]:
    recorded = entity.get("world_front_vector_xy")
    if isinstance(recorded, (list, tuple)) and len(recorded) >= 2:
        fx, fy = float(recorded[0]), float(recorded[1])
        length = (fx * fx + fy * fy) ** 0.5
        if length > 1e-6:
            return fx / length, fy / length
    yaw = math.radians(float(entity.get("yaw_deg", 0.0)))
    return math.sin(yaw), math.cos(yaw)


def face_target_loss(entity: dict[str, Any], target: dict[str, Any]) -> float:
    source_center = entity_center_xy(entity)
    target_center = entity_center_xy(target)
    if source_center is None or target_center is None:
        return 0.0
    target_vec = (target_center[0] - source_center[0], target_center[1] - source_center[1])
    length = max(1e-6, (target_vec[0] ** 2 + target_vec[1] ** 2) ** 0.5)
    target_vec = (target_vec[0] / length, target_vec[1] / length)
    front = entity_front_vector(entity)
    dot = max(-1.0, min(1.0, front[0] * target_vec[0] + front[1] * target_vec[1]))
    return (1.0 - dot) / 2.0


def entities_by_room_role(manifest: dict[str, Any]) -> dict[tuple[str, str], list[dict[str, Any]]]:
    out: dict[tuple[str, str], list[dict[str, Any]]] = defaultdict(list)
    for ent in manifest.get("entities", []):
        out[(str(ent.get("room_id", "")), str(ent.get("role", "")))].append(ent)
    return out


def compute_garden_constraint_report(manifest: dict[str, Any]) -> dict[str, Any]:
    """Score a generated apartment layout with GardenDesigner-style constraints.

    The score is an ablation-time evaluator. Hard pass/fail still comes from the
    existing geometry and semantic audits; this report lets us compare candidate
    layouts using explicit global, position, distance, alignment, and rotation
    terms inspired by GardenDesigner.
    """
    rooms = manifest_rooms_by_id(manifest)
    by_room_role = entities_by_room_role(manifest)
    slots = {str(slot.get("slot_id")): slot for slot in manifest.get("furniture_layout_slots", [])}
    slot_entities = {str(ent.get("layout_slot_id")): ent for ent in manifest.get("entities", []) if ent.get("layout_slot_id")}
    totals = {"L_glo": 0.0, "L_pos": 0.0, "L_dis": 0.0, "L_ali": 0.0, "L_rot": 0.0}
    issues: list[dict[str, Any]] = []
    relation_checks: list[dict[str, Any]] = []
    orientation_checks: list[dict[str, Any]] = []

    def add_relation_check(name: str, passed: bool, loss: float, entities: list[str | None]) -> None:
        relation_checks.append({
            "name": name,
            "passed": bool(passed),
            "loss": round(float(loss), 5),
            "entities": [entity for entity in entities if entity],
        })

    def add_orientation_check(name: str, loss: float, entities: list[str | None], threshold: float = 0.35) -> None:
        orientation_checks.append({
            "name": name,
            "passed": float(loss) <= threshold,
            "loss": round(float(loss), 5),
            "threshold": threshold,
            "entities": [entity for entity in entities if entity],
        })

    for ent in manifest.get("entities", []):
        room = rooms.get(str(ent.get("room_id", "")))
        center = entity_center_xy(ent)
        role = str(ent.get("role", ""))
        if room is None or center is None:
            continue
        diag = room_diag_m(room)
        edge_dist = nearest_room_edge_distance(room, center)
        if role in WALL_BACKED_ROLES_FOR_OPT or ent.get("wall_anchor"):
            side = str(ent.get("wall_anchor") or ent.get("placement_side") or "")
            backed_dist = side_distance(room, center, side) if side in {"N", "S", "E", "W"} else edge_dist
            loss = max(0.0, (backed_dist - 0.55) / max(0.55, diag))
            totals["L_glo"] += loss
            totals["L_pos"] += loss * 0.75
            if loss > 0.01 and len(issues) < 32:
                issues.append({"kind": "backed_up_edge_loss", "entity_id": ent.get("entity_id"), "role": role, "loss": round(loss, 4)})
        if role in CENTER_ROLES_FOR_OPT:
            rc = room_center_xy(room)
            loss = max(0.0, distance_xy(center, rc) / diag - 0.28)
            totals["L_glo"] += loss

    def role_one(room_id: str, role: str) -> dict[str, Any] | None:
        return next(iter(by_room_role.get((room_id, role), [])), None)

    for room_id in sorted({rid for rid, _ in by_room_role.keys()}):
        sofa = role_one(room_id, "sofa")
        media = next((ent for ent in by_room_role.get((room_id, "cabinet"), []) if "media" in str(ent.get("layout_slot_id", "")) or "media" in str(ent.get("entity_id", ""))), None)
        television = role_one(room_id, "television")
        target_media = media or television
        if sofa and target_media:
            sofa_center = entity_center_xy(sofa)
            media_center = entity_center_xy(target_media)
            if sofa_center and media_center:
                dist = distance_xy(sofa_center, media_center)
                dist_loss = max(0.0, 1.15 - dist) + max(0.0, dist - 4.10) * 0.35
                sofa_rot_loss = face_target_loss(sofa, target_media)
                media_rot_loss = face_target_loss(target_media, sofa)
                totals["L_dis"] += dist_loss
                totals["L_rot"] += sofa_rot_loss
                totals["L_rot"] += media_rot_loss * 0.5
                add_relation_check("living_sofa_media_distance", dist_loss <= 0.01, dist_loss, [sofa.get("entity_id"), target_media.get("entity_id")])
                add_orientation_check("living_sofa_faces_media", sofa_rot_loss, [sofa.get("entity_id"), target_media.get("entity_id")])
                add_orientation_check("living_media_faces_sofa", media_rot_loss, [target_media.get("entity_id"), sofa.get("entity_id")], threshold=0.45)
        table = role_one(room_id, "dining_table")
        if table:
            table_center = entity_center_xy(table)
            for chair in by_room_role.get((room_id, "dining_chair"), []):
                chair_center = entity_center_xy(chair)
                if not table_center or not chair_center:
                    continue
                dist = distance_xy(chair_center, table_center)
                dist_loss = max(0.0, 0.45 - dist) + max(0.0, dist - 1.45)
                rot_loss = face_target_loss(chair, table)
                totals["L_dis"] += dist_loss
                totals["L_ali"] += max(0.0, min(abs(chair_center[0] - table_center[0]), abs(chair_center[1] - table_center[1])) - 0.75) * 0.25
                totals["L_rot"] += rot_loss * 0.8
                add_relation_check("dining_chair_table_distance", dist_loss <= 0.01, dist_loss, [chair.get("entity_id"), table.get("entity_id")])
                add_orientation_check("dining_chair_faces_table", rot_loss, [chair.get("entity_id"), table.get("entity_id")], threshold=0.45)
        bed = role_one(room_id, "bed")
        if bed:
            bed_center = entity_center_xy(bed)
            for side_table in by_room_role.get((room_id, "side_table"), []):
                side_center = entity_center_xy(side_table)
                if bed_center and side_center:
                    dist = distance_xy(side_center, bed_center)
                    dist_loss = max(0.0, 0.30 - dist) + max(0.0, dist - 1.65) * 0.5
                    align_loss = max(0.0, abs(side_center[1] - bed_center[1]) - 1.35) * 0.2
                    totals["L_dis"] += dist_loss
                    totals["L_ali"] += align_loss
                    add_relation_check("bed_side_table_distance", dist_loss <= 0.01 and align_loss <= 0.01, dist_loss + align_loss, [bed.get("entity_id"), side_table.get("entity_id")])
        desk = role_one(room_id, "desk")
        if desk:
            desk_center = entity_center_xy(desk)
            for chair in by_room_role.get((room_id, "dining_chair"), []):
                if chair.get("procedural_kind") != "desk_chair":
                    continue
                chair_center = entity_center_xy(chair)
                if desk_center and chair_center:
                    dist_loss = max(0.0, distance_xy(chair_center, desk_center) - 1.20)
                    rot_loss = face_target_loss(chair, desk)
                    totals["L_dis"] += dist_loss
                    totals["L_rot"] += rot_loss
                    add_relation_check("desk_chair_distance", dist_loss <= 0.01, dist_loss, [desk.get("entity_id"), chair.get("entity_id")])
                    add_orientation_check("desk_chair_faces_desk", rot_loss, [chair.get("entity_id"), desk.get("entity_id")], threshold=0.45)

    for ent in manifest.get("entities", []):
        target_slot_id = ent.get("face_target_slot_id")
        if not target_slot_id:
            continue
        role = str(ent.get("role", ""))
        if ent.get("wall_anchor") and role not in SINGLE_LAYOUT_YAW_MUTABLE_ROLES:
            continue
        target = slot_entities.get(str(target_slot_id))
        if target:
            rot_loss = face_target_loss(ent, target)
            totals["L_rot"] += rot_loss
            add_orientation_check("slot_face_target", rot_loss, [ent.get("entity_id"), target.get("entity_id")], threshold=0.45)
        elif str(target_slot_id) in slots:
            slot = slots[str(target_slot_id)]
            synthetic_target = {"center_xy_m": slot.get("center_xy_m", [0.0, 0.0])}
            rot_loss = face_target_loss(ent, synthetic_target)
            totals["L_rot"] += rot_loss
            add_orientation_check("slot_face_target", rot_loss, [ent.get("entity_id"), str(target_slot_id)], threshold=0.45)

    def rate(checks: list[dict[str, Any]]) -> float:
        if not checks:
            return 1.0
        return round(sum(1 for check in checks if check.get("passed")) / len(checks), 5)

    orientation_loss_total = round(sum(float(check.get("loss", 0.0)) for check in orientation_checks), 5)
    orientation_loss_avg = round(orientation_loss_total / max(1, len(orientation_checks)), 5)
    orientation_failure_rate = round(1.0 - rate(orientation_checks), 5)
    orientation_score_penalty = round(orientation_loss_avg * 0.35 + orientation_failure_rate * 0.75, 5)

    quality_metrics = {
        "relation_check_count": len(relation_checks),
        "relation_passed_count": sum(1 for check in relation_checks if check.get("passed")),
        "relation_pass_rate": rate(relation_checks),
        "orientation_check_count": len(orientation_checks),
        "orientation_passed_count": sum(1 for check in orientation_checks if check.get("passed")),
        "orientation_pass_rate": rate(orientation_checks),
        "orientation_loss_total": orientation_loss_total,
        "orientation_loss_avg": orientation_loss_avg,
        "orientation_score_penalty": orientation_score_penalty,
        "relation_failed_samples": [check for check in relation_checks if not check.get("passed")][:12],
        "orientation_failed_samples": [check for check in orientation_checks if not check.get("passed")][:12],
    }

    rounded_totals = {name: round(value, 5) for name, value in totals.items()}
    weighted_total = round(sum(totals[name] * GARDEN_LOSS_WEIGHTS[name] for name in totals), 5)
    return {
        "schema": "robohousegen.gardendesigner_constraint_report.v16_4",
        "scene_id": manifest.get("scene_id"),
        "weights": dict(GARDEN_LOSS_WEIGHTS),
        "component_totals": rounded_totals,
        "weighted_total": weighted_total,
        "quality_metrics": quality_metrics,
        "issue_samples": issues,
    }


def expand_box_xy(box: list[float], margin: float) -> list[float]:
    return [float(box[0]) - margin, float(box[1]) - margin, float(box[2]) + margin, float(box[3]) + margin]


def ray_intersects_box_xy(origin: tuple[float, float], direction: tuple[float, float], box: list[float], *, max_distance: float = 8.0) -> bool:
    dx, dy = direction
    ox, oy = origin
    if abs(dx) < 1e-8 and abs(dy) < 1e-8:
        return False
    t_min = 0.0
    t_max = max_distance
    for o, d, lo, hi in [(ox, dx, float(box[0]), float(box[2])), (oy, dy, float(box[1]), float(box[3]))]:
        if abs(d) < 1e-8:
            if o < lo or o > hi:
                return False
            continue
        t1 = (lo - o) / d
        t2 = (hi - o) / d
        t_near = min(t1, t2)
        t_far = max(t1, t2)
        t_min = max(t_min, t_near)
        t_max = min(t_max, t_far)
        if t_min > t_max:
            return False
    return t_max >= 0.0 and t_min <= max_distance


def front_ray_hits_entity_bbox(source: dict[str, Any], target: dict[str, Any], *, margin: float = 0.12) -> bool:
    source_center = entity_center_xy(source)
    target_box = indoor_optimizer_entity_box(target)
    if source_center is None or target_box is None:
        return False
    return ray_intersects_box_xy(source_center, entity_front_vector(source), expand_box_xy(target_box, margin))


def residential_position_loss(manifest: dict[str, Any]) -> tuple[float, list[dict[str, Any]]]:
    rooms = manifest_rooms_by_id(manifest)
    slots = {str(slot.get("slot_id")): slot for slot in manifest.get("furniture_layout_slots", [])}
    loss_total = 0.0
    issues: list[dict[str, Any]] = []
    for ent in manifest.get("entities", []):
        room = rooms.get(str(ent.get("room_id", "")))
        center = entity_center_xy(ent)
        if room is None or center is None:
            continue
        diag = room_diag_m(room)
        side = str(ent.get("wall_anchor") or ent.get("placement_side") or "")
        if side in {"N", "S", "E", "W"}:
            side_loss = max(0.0, (side_distance(room, center, side) - 0.55) / diag)
            loss_total += side_loss
            if side_loss > 0.01 and len(issues) < 12:
                issues.append({"kind": "position_side_sector_loss", "entity_id": ent.get("entity_id"), "side": side, "loss": round(side_loss, 5)})
        slot = slots.get(str(ent.get("layout_slot_id") or ""))
        if slot and slot.get("center_xy_m"):
            slot_center = (float(slot["center_xy_m"][0]), float(slot["center_xy_m"][1]))
            slot_loss = max(0.0, distance_xy(center, slot_center) / diag - 0.08) * 0.35
            loss_total += slot_loss
            if slot_loss > 0.01 and len(issues) < 12:
                issues.append({"kind": "position_slot_offset_loss", "entity_id": ent.get("entity_id"), "slot_id": slot.get("slot_id"), "loss": round(slot_loss, 5)})
    return loss_total, issues


def residential_bbox_rotation_loss(manifest: dict[str, Any]) -> tuple[float, list[dict[str, Any]]]:
    slot_entities = {str(ent.get("layout_slot_id")): ent for ent in manifest.get("entities", []) if ent.get("layout_slot_id")}
    loss_total = 0.0
    issues: list[dict[str, Any]] = []
    for ent in manifest.get("entities", []):
        target_slot_id = ent.get("face_target_slot_id")
        if not target_slot_id:
            continue
        target = slot_entities.get(str(target_slot_id))
        if not target:
            continue
        if front_ray_hits_entity_bbox(ent, target):
            continue
        loss = face_target_loss(ent, target) * 0.65
        loss_total += loss
        if loss > 0.01 and len(issues) < 12:
            issues.append({
                "kind": "rotation_front_ray_misses_target_bbox",
                "entity_id": ent.get("entity_id"),
                "target_entity_id": target.get("entity_id"),
                "loss": round(loss, 5),
            })
    return loss_total, issues


def compute_residential_constraint_first_loss_report(manifest: dict[str, Any]) -> dict[str, Any]:
    base_report = compute_garden_constraint_report(manifest)
    totals = {name: float(value) for name, value in (base_report.get("component_totals") or {}).items()}
    position_extra, position_issues = residential_position_loss(manifest)
    rotation_extra, rotation_issues = residential_bbox_rotation_loss(manifest)
    totals["L_pos"] = totals.get("L_pos", 0.0) + position_extra
    totals["L_rot"] = totals.get("L_rot", 0.0) + rotation_extra
    rounded_totals = {name: round(totals.get(name, 0.0), 5) for name in RESIDENTIAL_CONSTRAINT_FIRST_LOSS_WEIGHTS}
    weighted_total = round(sum(rounded_totals[name] * RESIDENTIAL_CONSTRAINT_FIRST_LOSS_WEIGHTS[name] for name in RESIDENTIAL_CONSTRAINT_FIRST_LOSS_WEIGHTS), 5)
    return {
        "schema": "robohousegen.constraint_first_residential_loss.v16_10",
        "scene_id": manifest.get("scene_id"),
        "method_stage": "room_function_group_constraint_instantiation",
        "constraint_scope": "room_function_group",
        "room_type_policy": "program_prior_not_spatial_partition",
        "semantic_categories": list(RESIDENTIAL_CONSTRAINT_FIRST_CATEGORIES),
        "weights": dict(RESIDENTIAL_CONSTRAINT_FIRST_LOSS_WEIGHTS),
        "component_totals": rounded_totals,
        "weighted_total": weighted_total,
        "logic_encoding": {
            "Global": "object-center distance to functional slot proposal or wall boundary",
            "Position": "azimuth/side-sector and slot-offset deviation from intended direction",
            "Distance": "near/far threshold penalties between related residential objects",
            "Alignment": "axis or edge coordinate differences between related furniture",
            "Rotation": "front-view ray intersection with target bounding box, with angular miss fallback",
        },
        "base_gardendesigner_report": base_report,
        "additional_issue_samples": position_issues + rotation_issues,
    }


PUBLIC_GROUP_LOSS_WEIGHTS_V16_13 = {
    "living_sofa_media": 2.4,
    "living_coffee_table": 1.5,
    "public_transition": 2.0,
    "kitchen_workflow": 2.4,
    "bedroom_storage": 1.2,
}
PUBLIC_GROUP_ISSUE_HARDNESS_V16_13 = {
    "living_sofa_media_distance": "living_sofa_media",
    "living_media_portal_keepout_overlap": "living_sofa_media",
    "living_missing_media_anchor": "living_sofa_media",
    "living_missing_sofa_or_media_anchor": "living_sofa_media",
    "living_coffee_table_reach": "living_coffee_table",
    "living_coffee_media_relation": "living_coffee_table",
    "public_transition_clearance": "public_transition",
    "kitchen_missing_counter": "kitchen_workflow",
    "kitchen_missing_sink": "kitchen_workflow",
    "kitchen_missing_cooktop": "kitchen_workflow",
    "kitchen_missing_refrigerator": "kitchen_workflow",
    "kitchen_support_relation": "kitchen_workflow",
    "kitchen_work_triangle": "kitchen_workflow",
    "kitchen_refrigerator_clearance": "kitchen_workflow",
    "kitchen_counter_run_too_short": "kitchen_workflow",
    "kitchen_sink_cooktop_wall_mismatch": "kitchen_workflow",
    "kitchen_sink_cooktop_work_run_spacing_bad": "kitchen_workflow",
    "kitchen_hood_cooktop_wall_mismatch": "kitchen_workflow",
    "kitchen_hood_cooktop_axis_misaligned": "kitchen_workflow",
    "living_missing_tv_panel": "living_sofa_media",
    "living_tv_missing_media_slot_binding": "living_sofa_media",
    "living_tv_media_wall_mismatch": "living_sofa_media",
    "living_tv_media_axis_misaligned": "living_sofa_media",
    "living_tv_media_yaw_misaligned": "living_sofa_media",
    "bath_fixture_front_clearance_outside_room": "public_transition",
    "bath_fixture_front_clearance_blocked": "public_transition",
    "bedroom_storage_overlap": "bedroom_storage",
}
PUBLIC_GROUP_DECOR_ROLES_V16_13 = {"rug", "book", "cup", "vase", "lamp", "plant", "mirror"}


def _v16_13_entity_matches(
    entity: dict[str, Any],
    roles: set[str],
    *,
    slot_tokens: tuple[str, ...] = (),
    procedural_tokens: tuple[str, ...] = (),
) -> bool:
    role = str(entity.get("role", "")).lower()
    if role in roles:
        return True
    text = " ".join(
        str(entity.get(key, "")).lower()
        for key in ("entity_id", "layout_slot_id", "procedural_kind", "replaces_procedural_kind")
    )
    return any(token in text for token in slot_tokens + procedural_tokens)


def _v16_13_find_entity(
    entities: list[dict[str, Any]],
    roles: set[str],
    *,
    slot_tokens: tuple[str, ...] = (),
    procedural_tokens: tuple[str, ...] = (),
) -> dict[str, Any] | None:
    return next(
        (
            entity
            for entity in entities
            if _v16_13_entity_matches(
                entity,
                roles,
                slot_tokens=slot_tokens,
                procedural_tokens=procedural_tokens,
            )
        ),
        None,
    )


def metric_portal_keepout_boxes_v16_16(manifest: dict[str, Any], room_id: str, *, depth: float = 0.62, pad: float = 0.10) -> list[list[float]]:
    rooms = manifest_rooms_by_id(manifest)
    room = rooms.get(room_id)
    if not room:
        return []
    out: list[list[float]] = []
    for portal in (manifest.get("metric_layout_contract") or {}).get("portals", []):
        if str(portal.get("kind")) not in {"open_passage", "open_connection"}:
            continue
        if room_id not in [str(value) for value in portal.get("room_ids", [])]:
            continue
        segment = portal.get("opening_segment_xy_m") or []
        if len(segment) < 2:
            continue
        x0, y0 = float(segment[0][0]), float(segment[0][1])
        x1, y1 = float(segment[1][0]), float(segment[1][1])
        if abs(x0 - x1) < abs(y0 - y1):
            line = (x0 + x1) / 2.0
            lo, hi = sorted((y0, y1))
            side = side_for_wall(room, "V", line)
            if side == "W":
                bx0, bx1 = line, line + depth
            else:
                bx0, bx1 = line - depth, line
            by0, by1 = lo - pad, hi + pad
        else:
            line = (y0 + y1) / 2.0
            lo, hi = sorted((x0, x1))
            side = side_for_wall(room, "H", line)
            if side == "S":
                by0, by1 = line, line + depth
            else:
                by0, by1 = line - depth, line
            bx0, bx1 = lo - pad, hi + pad
        out.append([bx0, by0, bx1, by1])
    return out


def entity_metric_portal_overlap_v16_16(manifest: dict[str, Any], entity: dict[str, Any], *, clearance: float = 0.018) -> tuple[float, list[dict[str, Any]]]:
    center = entity_center_xy(entity)
    dims_xyz = entity.get("dimensions_m") or []
    if center is None or len(dims_xyz) < 2:
        return 0.0, []
    item = {
        "dimensions_m": [
            float(dims_xyz[0]),
            float(dims_xyz[1]),
            float(dims_xyz[2]) if len(dims_xyz) > 2 else 0.5,
        ]
    }
    box = base.box_from(center, item, float(entity.get("yaw_deg", 0.0)), clearance=clearance)
    overlaps: list[dict[str, Any]] = []
    total = 0.0
    for zone in metric_portal_keepout_boxes_v16_16(manifest, str(entity.get("room_id", ""))):
        area = box_overlap_area(box, zone)
        if area > 0.0:
            total += area
            overlaps.append({
                "zone": [round(float(value), 4) for value in zone],
                "overlap_area_m2": round(float(area), 5),
            })
    return total, overlaps


def _v16_13_room_entities(manifest: dict[str, Any], room_id: str) -> list[dict[str, Any]]:
    return [
        entity
        for entity in manifest.get("entities", [])
        if str(entity.get("room_id", "")) == str(room_id)
    ]


def _v16_13_clamped_score(loss: float, scale: float = 1.0) -> float:
    return round(max(0.0, min(1.0, 1.0 - float(loss) / max(1e-6, scale))), 5)


def _v16_13_issue(
    issue_ids: list[str],
    issues: list[dict[str, Any]],
    issue_id: str,
    *,
    severity: str = "warning",
    **details: Any,
) -> None:
    if issue_id not in issue_ids:
        issue_ids.append(issue_id)
    issues.append({
        "issue_id": issue_id,
        "severity": severity,
        **details,
    })


def compute_public_function_group_report_v16_13(manifest: dict[str, Any]) -> dict[str, Any]:
    """Evaluate the public functional groups that must be jointly optimized.

    This is deliberately narrower than a whole-home joint search. It treats the
    living-room media group, the public transition area, and the kitchen work
    triangle as coupled units while leaving private-room placement roomwise.
    """
    rooms = manifest_rooms_by_id(manifest)
    issue_ids: list[str] = []
    hard_failures: list[str] = []
    issues: list[dict[str, Any]] = []
    component_losses = {name: 0.0 for name in PUBLIC_GROUP_LOSS_WEIGHTS_V16_13}
    component_scores = {name: 1.0 for name in PUBLIC_GROUP_LOSS_WEIGHTS_V16_13}

    living_room_id = next(
        (
            str(room.get("room_id"))
            for room in manifest.get("floor_plan", {}).get("rooms", [])
            if str(room.get("room_type", "")).lower() in {"living", "living_room"}
            or str(room.get("room_id", "")).lower() == "living"
        ),
        "living",
    )
    living_entities = _v16_13_room_entities(manifest, living_room_id)
    sofa = _v16_13_find_entity(living_entities, {"sofa", "couch"})
    media = _v16_13_find_entity(
        living_entities,
        {"television", "media_cabinet", "media_console"},
        slot_tokens=("media", "television"),
        procedural_tokens=("media_console",),
    )
    if sofa and media:
        sofa_center = entity_center_xy(sofa)
        media_center = entity_center_xy(media)
        if sofa_center and media_center:
            sofa_media_distance = distance_xy(sofa_center, media_center)
            distance_loss = max(0.0, 1.8 - sofa_media_distance) + max(0.0, sofa_media_distance - 3.8) * 1.5
            component_losses["living_sofa_media"] = round(distance_loss, 5)
            component_scores["living_sofa_media"] = _v16_13_clamped_score(distance_loss, 1.5)
            if sofa_media_distance < 1.0 or sofa_media_distance > 4.0:
                _v16_13_issue(
                    issue_ids,
                    issues,
                    "living_sofa_media_distance",
                    severity="blocking",
                    sofa_entity_id=sofa.get("entity_id"),
                    media_entity_id=media.get("entity_id"),
                    center_distance_m=round(sofa_media_distance, 4),
                    desired_range_m=[1.8, 3.8],
                )
                hard_failures.append("living_sofa_media_distance")
    else:
        component_losses["living_sofa_media"] = 1.8
        missing = []
        if not sofa:
            missing.append("sofa")
        if not media:
            missing.append("media_anchor")
        issue_id = "living_missing_media_anchor" if sofa and not media else "living_missing_sofa_or_media_anchor"
        _v16_13_issue(
            issue_ids,
            issues,
            issue_id,
            severity="blocking",
            reason="missing_" + "_and_".join(missing),
        )
        hard_failures.append(issue_id)

    if media:
        portal_overlap, portal_overlap_samples = entity_metric_portal_overlap_v16_16(manifest, media)
        if portal_overlap > 0.03:
            portal_loss = min(1.8, portal_overlap * 4.0)
            component_losses["living_sofa_media"] = round(component_losses["living_sofa_media"] + portal_loss, 5)
            component_scores["living_sofa_media"] = _v16_13_clamped_score(component_losses["living_sofa_media"], 1.5)
            _v16_13_issue(
                issue_ids,
                issues,
                "living_media_portal_keepout_overlap",
                severity="blocking",
                media_entity_id=media.get("entity_id"),
                room_id=media.get("room_id"),
                overlap_area_m2=round(float(portal_overlap), 5),
                overlap_samples=portal_overlap_samples[:4],
            )
            hard_failures.append("living_media_portal_keepout_overlap")

    coffee = _v16_13_find_entity(living_entities, {"coffee_table", "center_table"})
    if sofa and coffee:
        sofa_center = entity_center_xy(sofa)
        coffee_center = entity_center_xy(coffee)
        if sofa_center and coffee_center:
            coffee_sofa_distance = distance_xy(sofa_center, coffee_center)
            reach_loss = max(0.0, 0.6 - coffee_sofa_distance) + max(0.0, coffee_sofa_distance - 1.6)
            component_losses["living_coffee_table"] = round(reach_loss, 5)
            component_scores["living_coffee_table"] = _v16_13_clamped_score(reach_loss, 1.25)
            if coffee_sofa_distance < 0.3 or coffee_sofa_distance > 2.4:
                _v16_13_issue(
                    issue_ids,
                    issues,
                    "living_coffee_table_reach",
                    severity="blocking",
                    sofa_entity_id=sofa.get("entity_id"),
                    coffee_table_entity_id=coffee.get("entity_id"),
                    center_distance_m=round(coffee_sofa_distance, 4),
                    desired_range_m=[0.6, 1.6],
                )
                hard_failures.append("living_coffee_table_reach")
            if media:
                media_center = entity_center_xy(media)
                if media_center:
                    coffee_media_distance = distance_xy(coffee_center, media_center)
                    if coffee_media_distance > 3.6:
                        _v16_13_issue(
                            issue_ids,
                            issues,
                            "living_coffee_media_relation",
                            severity="warning",
                            coffee_table_entity_id=coffee.get("entity_id"),
                            media_entity_id=media.get("entity_id"),
                            center_distance_m=round(coffee_media_distance, 4),
                        )
    elif sofa:
        _v16_13_issue(
            issue_ids,
            issues,
            "living_coffee_table_reach",
            severity="blocking",
            reason="missing_coffee_table",
        )
        hard_failures.append("living_coffee_table_reach")

    public_room_ids = {
        str(room.get("room_id"))
        for room in manifest.get("floor_plan", {}).get("rooms", [])
        if str(room.get("room_type", "")).lower() in {"living", "living_room", "dining", "dining_room", "kitchen"}
        or str(room.get("room_id", "")).lower() in {"living", "dining", "kitchen"}
    }
    for room_id, zones in door_zones(manifest.get("floor_plan", {})).items():
        if room_id not in public_room_ids:
            continue
        for entity in _v16_13_room_entities(manifest, room_id):
            role = str(entity.get("role", ""))
            if role in PUBLIC_GROUP_DECOR_ROLES_V16_13 or entity.get("supported_by_entity_id"):
                continue
            box = indoor_optimizer_entity_box(entity)
            if box is None:
                continue
            overlap = max(
                (box_overlap_area(box, zone) for zone in zones),
                default=0.0,
            )
            if overlap > 0.045:
                _v16_13_issue(
                    issue_ids,
                    issues,
                    "public_transition_clearance",
                    severity="blocking",
                    room_id=room_id,
                    entity_id=entity.get("entity_id"),
                    overlap_area_m2=round(overlap, 4),
                )
                hard_failures.append("public_transition_clearance")
                break

    kitchen_entities = _v16_13_room_entities(manifest, "kitchen")
    counter = _v16_13_find_entity(
        kitchen_entities,
        {"counter", "cabinet"},
        slot_tokens=("kitchen_counter",),
        procedural_tokens=("kitchen_counter",),
    )
    sink = _v16_13_find_entity(
        kitchen_entities,
        {"sink"},
        slot_tokens=("kitchen_sink",),
        procedural_tokens=("kitchen_sink",),
    )
    cooktop = _v16_13_find_entity(
        kitchen_entities,
        {"oven", "cooktop"},
        slot_tokens=("kitchen_cooktop", "cooktop"),
        procedural_tokens=("cooktop",),
    )
    refrigerator = _v16_13_find_entity(
        kitchen_entities,
        {"refrigerator", "fridge"},
        slot_tokens=("kitchen_refrigerator",),
        procedural_tokens=("refrigerator",),
    )
    kitchen_missing = [
        ("counter", counter, "kitchen_missing_counter"),
        ("sink", sink, "kitchen_missing_sink"),
        ("cooktop", cooktop, "kitchen_missing_cooktop"),
        ("refrigerator", refrigerator, "kitchen_missing_refrigerator"),
    ]
    kitchen_missing_count = 0
    for name, entity, issue_id in kitchen_missing:
        if entity is None:
            kitchen_missing_count += 1
            _v16_13_issue(issue_ids, issues, issue_id, severity="blocking", component=name)
            hard_failures.append(issue_id)
    if kitchen_missing_count:
        component_losses["kitchen_workflow"] += kitchen_missing_count * 1.0
    if counter and sink and cooktop:
        counter_id = str(counter.get("entity_id", ""))
        unsupported = [
            entity
            for entity in (sink, cooktop)
            if str(entity.get("supported_by_entity_id", "")) != counter_id
        ]
        if unsupported:
            component_losses["kitchen_workflow"] += 0.9
            _v16_13_issue(
                issue_ids,
                issues,
                "kitchen_support_relation",
                severity="blocking",
                counter_entity_id=counter_id,
                unsupported_entity_ids=[entity.get("entity_id") for entity in unsupported],
            )
            hard_failures.append("kitchen_support_relation")
        sink_center = entity_center_xy(sink)
        cooktop_center = entity_center_xy(cooktop)
        if sink_center and cooktop_center:
            work_distance = distance_xy(sink_center, cooktop_center)
            work_loss = max(0.0, 0.45 - work_distance) + max(0.0, work_distance - 1.8)
            component_losses["kitchen_workflow"] += work_loss
            if work_distance < 0.30 or work_distance > 2.2:
                _v16_13_issue(
                    issue_ids,
                    issues,
                    "kitchen_work_triangle",
                    severity="blocking",
                    sink_entity_id=sink.get("entity_id"),
                    cooktop_entity_id=cooktop.get("entity_id"),
                    center_distance_m=round(work_distance, 4),
                    desired_range_m=[0.45, 1.8],
                )
                hard_failures.append("kitchen_work_triangle")
    if refrigerator:
        fridge_room = rooms.get(str(refrigerator.get("room_id", "kitchen")))
        fridge_center = entity_center_xy(refrigerator)
        fridge_dims = tuple(float(value) for value in (refrigerator.get("dimensions_m") or [0.64, 0.68, 1.78])[:3])
        fridge_side = str(refrigerator.get("wall_anchor") or refrigerator.get("placement_side") or "")
        if fridge_room and fridge_center and fridge_side in {"N", "S", "E", "W"}:
            clearance_box = fridge_clearance_box(fridge_room, fridge_center, fridge_side, fridge_dims)
            if not box_inside_room(fridge_room, clearance_box, tol=0.02):
                component_losses["kitchen_workflow"] += 0.8
                _v16_13_issue(
                    issue_ids,
                    issues,
                    "kitchen_refrigerator_clearance",
                    severity="blocking",
                    refrigerator_entity_id=refrigerator.get("entity_id"),
                    clearance_box=[round(value, 4) for value in clearance_box],
                )
                hard_failures.append("kitchen_refrigerator_clearance")

    for warning in functional_room_bundle_warnings_v16_22(manifest):
        issue_id = str(warning.get("kind", "functional_room_bundle_warning"))
        group_name = PUBLIC_GROUP_ISSUE_HARDNESS_V16_13.get(issue_id, "public_transition")
        component_losses[group_name] = round(float(component_losses.get(group_name, 0.0)) + 0.8, 5)
        details = {key: value for key, value in warning.items() if key != "kind"}
        _v16_13_issue(
            issue_ids,
            issues,
            issue_id,
            severity="blocking",
            **details,
        )
        hard_failures.append(issue_id)

    master_entities = _v16_13_room_entities(manifest, "master")
    bed = _v16_13_find_entity(master_entities, {"bed"}, slot_tokens=("bed",))
    wardrobe = _v16_13_find_entity(master_entities, {"wardrobe", "closet", "armoire"})
    if bed and wardrobe:
        bed_box = indoor_optimizer_entity_box(bed)
        wardrobe_box = indoor_optimizer_entity_box(wardrobe)
        if bed_box and wardrobe_box and box_overlap_area(bed_box, wardrobe_box) > 0.025:
            component_losses["bedroom_storage"] += 1.0
            _v16_13_issue(
                issue_ids,
                issues,
                "bedroom_storage_overlap",
                severity="blocking",
                bed_entity_id=bed.get("entity_id"),
                wardrobe_entity_id=wardrobe.get("entity_id"),
            )
            hard_failures.append("bedroom_storage_overlap")

    component_losses = {
        key: round(float(value), 5)
        for key, value in component_losses.items()
    }
    component_scores.update({
        key: _v16_13_clamped_score(
            component_losses[key],
            1.5 if key in {"living_sofa_media", "kitchen_workflow"} else 1.0,
        )
        for key in component_scores
    })
    weighted_total = round(
        sum(
            component_losses[key] * PUBLIC_GROUP_LOSS_WEIGHTS_V16_13[key]
            for key in PUBLIC_GROUP_LOSS_WEIGHTS_V16_13
        ),
        5,
    )
    return {
        "schema": "robohousegen.public_function_group.v16_13",
        "scene_id": manifest.get("scene_id"),
        "method": "public_function_group_joint_local_evaluation",
        "groups": [
            "living_sofa_media",
            "living_coffee_table",
            "public_transition",
            "kitchen_workflow",
            "bedroom_storage",
        ],
        "weights": dict(PUBLIC_GROUP_LOSS_WEIGHTS_V16_13),
        "component_totals": component_losses,
        "component_scores": component_scores,
        "weighted_total": weighted_total,
        "issue_ids": issue_ids,
        "issues": issues[:32],
        "hard_failures": sorted(set(hard_failures)),
        "passed": not hard_failures,
    }


def compute_asset_posterior_validation_v16_13(manifest: dict[str, Any]) -> dict[str, Any]:
    """Validate the final bound asset bbox after layout has been instantiated."""
    rooms = manifest_rooms_by_id(manifest)
    issue_ids: list[str] = []
    hard_failures: list[str] = []
    issues: list[dict[str, Any]] = []
    total_loss = 0.0
    for entity in manifest.get("entities", []):
        room = rooms.get(str(entity.get("room_id", "")))
        box = indoor_optimizer_entity_box(entity)
        if room is None or box is None:
            continue
        if not box_inside_room(room, box, tol=0.035):
            total_loss += 1.0
            if "asset_bbox_outside_room" not in issue_ids:
                issue_ids.append("asset_bbox_outside_room")
            hard_failures.append("asset_bbox_outside_room")
            issues.append({
                "issue_id": "asset_bbox_outside_room",
                "entity_id": entity.get("entity_id"),
                "role": entity.get("role"),
                "room_id": entity.get("room_id"),
                "box_xy_m": [round(value, 4) for value in box],
            })
        side = str(entity.get("wall_anchor") or entity.get("placement_side") or "")
        role = str(entity.get("role", ""))
        if side in {"N", "S", "E", "W"} and role in {"bed", "wardrobe", "cabinet", "refrigerator", "sofa"}:
            x0, y0, x1, y1 = b(room)
            wall_gap = {
                "N": abs(y1 - box[3]),
                "S": abs(box[1] - y0),
                "E": abs(x1 - box[2]),
                "W": abs(box[0] - x0),
            }[side]
            if wall_gap > 0.85:
                total_loss += min(1.0, (wall_gap - 0.85) / 0.85)
                if "asset_wall_anchor_posterior_mismatch" not in issue_ids:
                    issue_ids.append("asset_wall_anchor_posterior_mismatch")
                issues.append({
                    "issue_id": "asset_wall_anchor_posterior_mismatch",
                    "entity_id": entity.get("entity_id"),
                    "role": role,
                    "wall_anchor": side,
                    "bbox_wall_gap_m": round(wall_gap, 4),
                })
        supported_by = entity.get("supported_by_entity_id")
        if supported_by and not any(
            str(parent.get("entity_id")) == str(supported_by)
            for parent in manifest.get("entities", [])
        ):
            total_loss += 0.8
            if "asset_support_relation_missing" not in issue_ids:
                issue_ids.append("asset_support_relation_missing")
            hard_failures.append("asset_support_relation_missing")
            issues.append({
                "issue_id": "asset_support_relation_missing",
                "entity_id": entity.get("entity_id"),
                "supported_by_entity_id": supported_by,
            })
    for entity in manifest.get("entities", []):
        if str(entity.get("role", "")) in {"wardrobe", "closet", "armoire"}:
            dims_xyz = entity.get("dimensions_m") or []
            if len(dims_xyz) >= 3 and float(dims_xyz[2]) < 1.55:
                total_loss += 0.5
                if "asset_wardrobe_height_invalid" not in issue_ids:
                    issue_ids.append("asset_wardrobe_height_invalid")
                hard_failures.append("asset_wardrobe_height_invalid")
                issues.append({
                    "issue_id": "asset_wardrobe_height_invalid",
                    "entity_id": entity.get("entity_id"),
                    "height_m": float(dims_xyz[2]),
                })
    return {
        "schema": "robohousegen.asset_posterior_validation.v16_13",
        "scene_id": manifest.get("scene_id"),
        "method": "real_asset_bbox_and_relation_posterior_validation",
        "weighted_total": round(total_loss, 5),
        "issue_ids": issue_ids,
        "issues": issues[:48],
        "hard_failures": sorted(set(hard_failures)),
        "passed": not hard_failures and "asset_bbox_outside_room" not in issue_ids,
    }


def entity_is_procedural_or_placeholder_v16_15(entity: dict[str, Any]) -> bool:
    asset_id = str(entity.get("asset_id") or "").lower()
    source = str(entity.get("source") or "").lower()
    suffix = str(entity.get("suffix") or "").lower()
    if entity.get("procedural_kind"):
        return True
    if asset_id.startswith("procedural:") or asset_id.startswith("procedural_fallback:"):
        return True
    if suffix in {".procedural", ".astra_generated"}:
        return True
    if "procedural" in source or "astraassetgapworkflow" in source.replace(" ", ""):
        return True
    return False


def active_wet_fixture_roles_v16_21(manifest: dict[str, Any]) -> set[str]:
    roles: set[str] = set()
    for slot in manifest.get("furniture_layout_slots", []) or []:
        if not isinstance(slot, dict):
            continue
        role = str(slot.get("role") or "").lower()
        slot_id = str(slot.get("slot_id") or "").lower()
        if role in {"bathtub", "shower"}:
            roles.add(role)
        if "bathtub" in slot_id:
            roles.add("bathtub")
        if "shower" in slot_id:
            roles.add("shower")
    if roles:
        return roles
    for entity in manifest.get("entities", []) or []:
        if not isinstance(entity, dict):
            continue
        role = str(entity.get("role") or "").lower()
        if role in {"bathtub", "shower"}:
            roles.add(role)
    return roles


def compute_real_asset_coverage_v16_15(manifest: dict[str, Any]) -> dict[str, Any]:
    requirements = manifest.get("real_asset_coverage_requirements_v16_15") or {}
    if requirements.get("required_roles"):
        required_role_set = {str(role) for role in requirements.get("required_roles") or []}
    else:
        required_role_set = set(CRITICAL_REAL_ASSET_ROLES_V16_15)
        active_wet_roles = active_wet_fixture_roles_v16_21(manifest)
        if "bathtub" not in active_wet_roles:
            required_role_set.discard("bathtub")
        if "bathtub" in active_wet_roles and "shower" not in active_wet_roles:
            required_role_set.discard("shower")
    required_role_set -= OPTIONAL_REAL_ASSET_ROLES_V16_82
    required_roles = sorted(required_role_set)
    by_role: defaultdict[str, list[dict[str, Any]]] = defaultdict(list)
    procedural_counts: defaultdict[str, int] = defaultdict(int)
    real_counts: defaultdict[str, int] = defaultdict(int)
    placeholder_examples: list[dict[str, Any]] = []
    visible_procedural_counts: defaultdict[str, int] = defaultdict(int)
    optional_visible_procedural_counts: defaultdict[str, int] = defaultdict(int)
    visible_procedural_all_counts: defaultdict[str, int] = defaultdict(int)
    visible_procedural_examples: list[dict[str, Any]] = []
    optional_visible_procedural_examples: list[dict[str, Any]] = []
    for entity in manifest.get("entities", []) or []:
        if not isinstance(entity, dict):
            continue
        role = str(entity.get("role") or "")
        if not role:
            continue
        if (
            role == "dining_chair"
            and not dining_chair_is_dining_context_v16_21(entity)
            and str(entity.get("procedural_kind") or "") == "desk_chair"
        ):
            continue
        by_role[role].append(entity)
        if entity_is_procedural_or_placeholder_v16_15(entity):
            procedural_counts[role] += 1
            visible_procedural_all_counts[role] += 1
            example = {
                "entity_id": entity.get("entity_id"),
                "role": role,
                "room_id": entity.get("room_id"),
                "asset_id": entity.get("asset_id"),
                "procedural_kind": entity.get("procedural_kind"),
                "source": entity.get("source"),
                "suffix": entity.get("suffix"),
            }
            if role in OPTIONAL_REAL_ASSET_ROLES_V16_82:
                optional_visible_procedural_counts[role] += 1
                if len(optional_visible_procedural_examples) < 48:
                    optional_visible_procedural_examples.append(example)
            else:
                visible_procedural_counts[role] += 1
                if len(visible_procedural_examples) < 48:
                    visible_procedural_examples.append(example)
            if role in required_roles and len(placeholder_examples) < 24:
                placeholder_examples.append({
                    "entity_id": entity.get("entity_id"),
                    "role": role,
                    "room_id": entity.get("room_id"),
                    "asset_id": entity.get("asset_id"),
                    "procedural_kind": entity.get("procedural_kind"),
                    "source": entity.get("source"),
                    "suffix": entity.get("suffix"),
                })
        else:
            real_counts[role] += 1
    missing = [role for role in required_roles if not by_role.get(role)]
    procedural_required = {
        role: count
        for role, count in sorted(procedural_counts.items())
        if role in required_roles and count > 0
    }
    hard_failures: list[str] = []
    if STRICT_REAL_ASSET_COVERAGE_ENABLED and procedural_required:
        hard_failures.append("critical_role_procedural_asset")
    if STRICT_REAL_ASSET_COVERAGE_ENABLED and missing:
        hard_failures.append("critical_role_missing")
    visible_procedural_total = sum(int(count) for count in visible_procedural_counts.values())
    if STRICT_REAL_ASSET_COVERAGE_ENABLED and visible_procedural_total > 0 and not ALLOW_VISIBLE_PROCEDURAL_FINAL_PREVIEW:
        hard_failures.append("visible_procedural_asset")
    visible_procedural_all_total = sum(int(count) for count in visible_procedural_all_counts.values())
    optional_visible_procedural_total = sum(int(count) for count in optional_visible_procedural_counts.values())
    placed_required_total = sum(len(by_role.get(role, [])) for role in required_roles)
    real_required_total = sum(int(real_counts.get(role, 0)) for role in required_roles)
    return {
        "schema": "robohousegen.real_asset_coverage.v16_15",
        "scene_id": manifest.get("scene_id"),
        "enabled": STRICT_REAL_ASSET_COVERAGE_ENABLED,
        "required_roles": required_roles,
        "optional_roles": sorted(OPTIONAL_REAL_ASSET_ROLES_V16_82),
        "real_critical_role_counts": {role: int(real_counts.get(role, 0)) for role in required_roles if real_counts.get(role, 0)},
        "procedural_critical_role_counts": dict(procedural_required),
        "visible_procedural_role_counts": {role: int(count) for role, count in sorted(visible_procedural_counts.items()) if count > 0},
        "visible_procedural_total": int(visible_procedural_total),
        "visible_procedural_examples": visible_procedural_examples,
        "optional_visible_procedural_role_counts": {role: int(count) for role, count in sorted(optional_visible_procedural_counts.items()) if count > 0},
        "optional_visible_procedural_total": int(optional_visible_procedural_total),
        "optional_visible_procedural_examples": optional_visible_procedural_examples,
        "visible_procedural_all_role_counts": {role: int(count) for role, count in sorted(visible_procedural_all_counts.items()) if count > 0},
        "visible_procedural_all_total": int(visible_procedural_all_total),
        "visible_procedural_block_enabled": STRICT_REAL_ASSET_COVERAGE_ENABLED and not ALLOW_VISIBLE_PROCEDURAL_FINAL_PREVIEW,
        "missing_critical_roles": missing,
        "placeholder_examples": placeholder_examples,
        "placed_required_total": placed_required_total,
        "real_required_total": real_required_total,
        "real_required_ratio": round(real_required_total / max(1, placed_required_total), 5),
        "hard_failures": hard_failures,
        "passed": not hard_failures,
    }


def compute_unified_layout_quality_v16_13(manifest: dict[str, Any]) -> dict[str, Any]:
    """Make the generation authority explicit across old and new evaluators."""
    public_report = manifest.get("public_function_group_v16_13")
    if not isinstance(public_report, dict):
        public_report = compute_public_function_group_report_v16_13(manifest)
    posterior_report = manifest.get("asset_posterior_validation_v16_13")
    if not isinstance(posterior_report, dict):
        posterior_report = compute_asset_posterior_validation_v16_13(manifest)
    constraint_report = manifest.get("constraint_first_layout_v16_10") or {}
    constraint_loss = (constraint_report.get("loss_report") or {}).get("weighted_total")
    if constraint_loss is None:
        constraint_loss = compute_residential_constraint_first_loss_report(manifest).get("weighted_total", 0.0)
    house_report = manifest.get("house_consistency_v16_11") or {}
    house_score = float(house_report.get("overall_score", 10.0) or 10.0)
    layout_validation = manifest.get("layout_validation") or {}
    component_totals = {
        "public_function_group": float(public_report.get("weighted_total", 0.0) or 0.0),
        "asset_posterior_validation": float(posterior_report.get("weighted_total", 0.0) or 0.0),
        "constraint_first": float(constraint_loss or 0.0),
        "house_consistency": round(max(0.0, 10.0 - house_score) / 10.0, 5),
        "layout_validation": 0.0 if layout_validation.get("passed", True) else 1.0,
    }
    weights = {
        "public_function_group": 0.38,
        "asset_posterior_validation": 0.22,
        "constraint_first": 0.20,
        "house_consistency": 0.10,
        "layout_validation": 0.10,
    }
    weighted_total = round(
        sum(component_totals[key] * weights[key] for key in weights),
        5,
    )
    hard_failures: list[str] = []
    if not public_report.get("passed", False):
        hard_failures.append("public_function_group")
    if not posterior_report.get("passed", False):
        hard_failures.append("asset_posterior_validation")
    if not layout_validation.get("passed", True):
        hard_failures.append("layout_validation")
    if house_report and not house_report.get("passed", False):
        hard_failures.append("house_consistency")
    return {
        "schema": "robohousegen.unified_layout_quality.v16_13",
        "scene_id": manifest.get("scene_id"),
        "authority": "constraint_first_plus_public_function_group_plus_real_asset_posterior",
        "weights": weights,
        "component_totals": {
            key: round(value, 5)
            for key, value in component_totals.items()
        },
        "weighted_total": weighted_total,
        "hard_failures": sorted(set(hard_failures)),
        "passed": not hard_failures,
        "repair_priority": [
            "public_function_group",
            "asset_posterior_validation",
            "constraint_first",
            "house_consistency",
            "layout_validation",
        ],
    }


def _v16_13_builder_snapshot(builder: Any) -> dict[str, Any]:
    return {
        "scene_id": f"fullhome_asset_v16_{getattr(builder, 'scene_index', 0):03d}",
        "floor_plan": copy.deepcopy(builder.plan),
        "entities": copy.deepcopy(builder.entities),
        "furniture_layout_slots": copy.deepcopy(builder.furniture_layout_slots),
    }


def _v16_13_builder_records(builder: Any) -> list[dict[str, Any]]:
    return [
        record
        for records in getattr(builder, "occupied", {}).values()
        for record in records
        if isinstance(record, dict) and record.get("item")
    ]


def _v16_13_capture_poses(builder: Any) -> dict[str, dict[str, Any]]:
    poses: dict[str, dict[str, Any]] = {}
    for record in _v16_13_builder_records(builder):
        item = record["item"]
        entity_id = str(record.get("entity_id"))
        poses[entity_id] = {
            "center_xy_m": list(item.get("center_xy_m") or [0.0, 0.0]),
            "yaw_deg": float(item.get("yaw_deg", 0.0)),
            "box": list(record.get("box") or []),
            "world_front_vector_xy": list(item.get("world_front_vector_xy") or []),
        }
    return poses


def _v16_13_restore_poses(builder: Any, poses: dict[str, dict[str, Any]]) -> None:
    for record in _v16_13_builder_records(builder):
        entity_id = str(record.get("entity_id"))
        pose = poses.get(entity_id)
        if not pose:
            continue
        item = record["item"]
        item["center_xy_m"] = list(pose["center_xy_m"])
        item["yaw_deg"] = pose["yaw_deg"]
        if pose["world_front_vector_xy"]:
            item["world_front_vector_xy"] = list(pose["world_front_vector_xy"])
        record["box"] = list(pose["box"])


def _v16_13_move_record_with_dependents(
    builder: Any,
    record: dict[str, Any],
    center: tuple[float, float],
    yaw: float | None = None,
) -> list[str]:
    item = record["item"]
    old_center = entity_center_xy(item) or center
    dx = float(center[0]) - old_center[0]
    dy = float(center[1]) - old_center[1]
    item["center_xy_m"] = [round(float(center[0]), 4), round(float(center[1]), 4)]
    if yaw is not None:
        item["yaw_deg"] = round(normalize_yaw_deg(float(yaw)), 4)
    item["world_front_vector_xy"] = [
        round(value, 4)
        for value in world_front_vector_for_asset(item, float(item.get("yaw_deg", 0.0)))
    ]
    record["box"] = base.box_from(
        (float(center[0]), float(center[1])),
        item,
        float(item.get("yaw_deg", 0.0)),
        clearance=0.0,
    )
    moved = [str(record.get("entity_id"))]
    for child in _v16_13_builder_records(builder):
        if str(child["item"].get("supported_by_entity_id", "")) != str(record.get("entity_id")):
            continue
        child_center = entity_center_xy(child["item"])
        if child_center is None:
            continue
        moved.extend(
            _v16_13_move_record_with_dependents(
                builder,
                child,
                (child_center[0] + dx, child_center[1] + dy),
            )
        )
    return moved


def _v16_13_public_group_score(builder: Any) -> dict[str, Any]:
    return compute_public_function_group_report_v16_13(_v16_13_builder_snapshot(builder))


def _v16_13_public_objective(report: dict[str, Any]) -> float:
    return float(report.get("weighted_total", 0.0) or 0.0) + 1000.0 * len(report.get("hard_failures") or [])


def _v16_13_slot_adherence_is_safe(builder: Any, record: dict[str, Any]) -> bool:
    slot_id = str(record["item"].get("layout_slot_id") or "")
    slot_by_id = getattr(builder, "slot_by_id", {}) or {}
    if not slot_id or slot_id not in slot_by_id:
        return True
    slot = slot_by_id[slot_id]
    slot_center = slot.get("center_xy_m") or [0.0, 0.0]
    entity_center = record["item"].get("center_xy_m") or [0.0, 0.0]
    dist = (
        (float(slot_center[0]) - float(entity_center[0])) ** 2
        + (float(slot_center[1]) - float(entity_center[1])) ** 2
    ) ** 0.5
    yaw = float(record["item"].get("contract_yaw_deg", record["item"].get("yaw_deg", 0.0)))
    slot_yaw = float(slot.get("yaw_deg", yaw))
    yaw_diff = abs(((yaw - slot_yaw + 180.0) % 360.0) - 180.0)
    role = str(record.get("role", record["item"].get("role", "")))
    wall_flush_projected = bool(record["item"].get("wall_flush_projection"))
    layout_relation = str(record["item"].get("layout_relation") or "")
    center_limit = public_group_slot_center_limit_v16_21(
        role=role,
        slot_id=slot_id,
        layout_relation=layout_relation,
        wall_flush_projected=wall_flush_projected,
    )
    if dist > center_limit:
        return False
    return not (role in WALL_ANCHORED_ROLES and yaw_diff > 35.0)


def _v16_13_candidate_is_safe(builder: Any, record: dict[str, Any]) -> bool:
    room_id = str(record["item"].get("room_id", ""))
    room = base.room_by_id(builder.plan, room_id)
    box = list(record.get("box") or [])
    if not box or not box_inside_room(room, box, tol=0.035):
        return False
    if not _v16_13_slot_adherence_is_safe(builder, record):
        return False
    role = str(record.get("role", record["item"].get("role", "")))
    return bool(
        builder.collision_free_excluding_v16_11(
            room_id,
            box,
            role,
            str(record.get("entity_id")),
        )
    )


def _v16_13_supported_candidate_is_safe(builder: Any, record: dict[str, Any], support: dict[str, Any]) -> bool:
    room_id = str(record["item"].get("room_id", ""))
    room = base.room_by_id(builder.plan, room_id)
    box = list(record.get("box") or [])
    support_box = list(support.get("box") or [])
    if not box or not support_box or not box_inside_room(room, box, tol=0.035):
        return False
    if not _v16_13_slot_adherence_is_safe(builder, record):
        return False
    if base.box_area(base.intersection(box, support_box)) / max(1e-6, base.box_area(box)) < 0.35:
        return False
    entity_id = str(record.get("entity_id"))
    support_id = str(support.get("entity_id"))
    for other in _v16_13_builder_records(builder):
        if str(other.get("entity_id")) in {entity_id, support_id}:
            continue
        if str(other["item"].get("room_id", "")) != room_id:
            continue
        if other.get("role") in FLOOR_DECOR_ROLES or other.get("role") in {"book", "cup", "vase", "lamp"}:
            continue
        if str(other["item"].get("supported_by_entity_id", "")) == support_id:
            other_box = other.get("box") or []
            if other_box and base.overlap_ratio(box, other_box) > 0.08 and base.box_area(base.intersection(box, other_box)) > 0.025:
                return False
    return True


def _v16_13_record_for_role(builder: Any, room_id: str, roles: set[str], tokens: tuple[str, ...] = ()) -> dict[str, Any] | None:
    records = [
        record
        for record in _v16_13_builder_records(builder)
        if str(record["item"].get("room_id", "")) == room_id
    ]
    return next(
        (
            record
            for record in records
            if _v16_13_entity_matches(record["item"], roles, slot_tokens=tokens)
        ),
        None,
    )


def optimize_public_function_groups_v16_13(builder: Any) -> dict[str, Any]:
    """Run bounded joint local search for public functional groups."""
    before_report = _v16_13_public_group_score(builder)
    if not PUBLIC_GROUP_OPT_ENABLED:
        return {
            "schema": "robohousegen.public_group_optimization.v16_13",
            "enabled": False,
            "method": "disabled",
            "before_report": before_report,
            "after_report": before_report,
            "changed_entities": [],
            "passes": 0,
        }

    changed_entities: list[str] = []
    candidate_count = 0
    passes = 0
    for pass_index in range(PUBLIC_GROUP_OPT_MAX_PASSES):
        passes = pass_index + 1
        current_report = _v16_13_public_group_score(builder)
        current_total = _v16_13_public_objective(current_report)
        living_room_id = "living"
        sofa_record = _v16_13_record_for_role(builder, living_room_id, {"sofa", "couch"})
        media_record = _v16_13_record_for_role(builder, living_room_id, {"television", "media_cabinet", "media_console"}, ("media", "television"))
        coffee_record = _v16_13_record_for_role(builder, living_room_id, {"coffee_table", "center_table"})
        if sofa_record and media_record:
            sofa_center = entity_center_xy(sofa_record["item"])
            media_center = entity_center_xy(media_record["item"])
            if sofa_center and media_center:
                vx = media_center[0] - sofa_center[0]
                vy = media_center[1] - sofa_center[1]
                length = max(1e-6, (vx * vx + vy * vy) ** 0.5)
                ux, uy = vx / length, vy / length
                px, py = -uy, ux
                candidates: list[tuple[float, float]] = [sofa_center]
                for desired_distance in (2.4, 2.8, 3.2, 3.6):
                    candidates.extend([
                        (
                            media_center[0] - ux * desired_distance + px * offset,
                            media_center[1] - uy * desired_distance + py * offset,
                        )
                        for offset in (0.0, -PUBLIC_GROUP_OPT_STEP_M, PUBLIC_GROUP_OPT_STEP_M)
                    ])
                best_pose: tuple[tuple[float, float], tuple[float, float] | None] | None = None
                best_total = current_total
                for candidate in candidates:
                    candidate_count += 1
                    poses = _v16_13_capture_poses(builder)
                    _v16_13_move_record_with_dependents(builder, sofa_record, candidate)
                    coffee_candidate = None
                    if coffee_record:
                        coffee_candidate = (
                            float(candidate[0]) + ux * 1.0,
                            float(candidate[1]) + uy * 1.0,
                        )
                        _v16_13_move_record_with_dependents(builder, coffee_record, coffee_candidate)
                    if not _v16_13_candidate_is_safe(builder, sofa_record) or (
                        coffee_record is not None and not _v16_13_candidate_is_safe(builder, coffee_record)
                    ):
                        _v16_13_restore_poses(builder, poses)
                        continue
                    report = _v16_13_public_group_score(builder)
                    score = _v16_13_public_objective(report)
                    if score + 1e-5 < best_total:
                        best_total = score
                        best_pose = (candidate, coffee_candidate)
                    _v16_13_restore_poses(builder, poses)
                if best_pose is not None:
                    sofa_pose, coffee_pose = best_pose
                    moved = _v16_13_move_record_with_dependents(builder, sofa_record, sofa_pose)
                    if coffee_record is not None and coffee_pose is not None:
                        moved.extend(_v16_13_move_record_with_dependents(builder, coffee_record, coffee_pose))
                    sofa_record["item"].pop("wall_anchor", None)
                    sofa_record["item"].pop("placement_side", None)
                    changed_entities.extend(moved)

        current_report = _v16_13_public_group_score(builder)
        current_total = _v16_13_public_objective(current_report)
        sofa_record = _v16_13_record_for_role(builder, living_room_id, {"sofa", "couch"})
        media_record = _v16_13_record_for_role(builder, living_room_id, {"television", "media_cabinet", "media_console"}, ("media", "television"))
        coffee_record = _v16_13_record_for_role(builder, living_room_id, {"coffee_table", "center_table"})
        if sofa_record and media_record and coffee_record:
            sofa_center = entity_center_xy(sofa_record["item"])
            media_center = entity_center_xy(media_record["item"])
            if sofa_center and media_center:
                vx = media_center[0] - sofa_center[0]
                vy = media_center[1] - sofa_center[1]
                length = max(1e-6, (vx * vx + vy * vy) ** 0.5)
                ux, uy = vx / length, vy / length
                candidates = [
                    (sofa_center[0] + ux * distance, sofa_center[1] + uy * distance)
                    for distance in (0.75, 1.0, 1.25)
                ]
                candidates.append(((sofa_center[0] + media_center[0]) / 2.0, (sofa_center[1] + media_center[1]) / 2.0))
                best_pose = None
                best_total = current_total
                for candidate in candidates:
                    candidate_count += 1
                    poses = _v16_13_capture_poses(builder)
                    _v16_13_move_record_with_dependents(builder, coffee_record, candidate)
                    if not _v16_13_candidate_is_safe(builder, coffee_record):
                        _v16_13_restore_poses(builder, poses)
                        continue
                    report = _v16_13_public_group_score(builder)
                    score = _v16_13_public_objective(report)
                    if score + 1e-5 < best_total:
                        best_total = score
                        best_pose = candidate
                    _v16_13_restore_poses(builder, poses)
                if best_pose is not None:
                    moved = _v16_13_move_record_with_dependents(builder, coffee_record, best_pose)
                    changed_entities.extend(moved)

        current_report = _v16_13_public_group_score(builder)
        current_total = _v16_13_public_objective(current_report)
        counter_record = _v16_13_record_for_role(builder, "kitchen", {"cabinet", "counter"}, ("kitchen_counter",))
        sink_record = _v16_13_record_for_role(builder, "kitchen", {"sink"}, ("kitchen_sink",))
        cooktop_record = _v16_13_record_for_role(builder, "kitchen", {"oven", "cooktop"}, ("kitchen_cooktop", "cooktop"))
        if counter_record and sink_record and cooktop_record:
            counter_box = list(counter_record.get("box") or [])
            sink_center = entity_center_xy(sink_record["item"])
            cooktop_center = entity_center_xy(cooktop_record["item"])
            if counter_box and sink_center and cooktop_center:
                axis = (1.0, 0.0) if (counter_box[2] - counter_box[0]) >= (counter_box[3] - counter_box[1]) else (0.0, 1.0)
                kitchen_candidates: list[tuple[dict[str, Any], tuple[float, float]]] = []
                for anchor_record, other_record in ((sink_record, cooktop_record), (cooktop_record, sink_record)):
                    anchor_center = entity_center_xy(anchor_record["item"])
                    if anchor_center is None:
                        continue
                    for distance in (0.6, 0.9, 1.2, 1.5):
                        for sign in (-1.0, 1.0):
                            kitchen_candidates.append((
                                other_record,
                                (
                                    anchor_center[0] + axis[0] * distance * sign,
                                    anchor_center[1] + axis[1] * distance * sign,
                                ),
                            ))
                best_kitchen_pose: tuple[dict[str, Any], tuple[float, float]] | None = None
                best_kitchen_total = current_total
                for candidate_record, candidate_center in kitchen_candidates:
                    candidate_count += 1
                    poses = _v16_13_capture_poses(builder)
                    _v16_13_move_record_with_dependents(builder, candidate_record, candidate_center)
                    if not _v16_13_supported_candidate_is_safe(builder, candidate_record, counter_record):
                        _v16_13_restore_poses(builder, poses)
                        continue
                    report = _v16_13_public_group_score(builder)
                    score = _v16_13_public_objective(report)
                    if score + 1e-5 < best_kitchen_total:
                        best_kitchen_total = score
                        best_kitchen_pose = (candidate_record, candidate_center)
                    _v16_13_restore_poses(builder, poses)
                if best_kitchen_pose is not None:
                    candidate_record, candidate_center = best_kitchen_pose
                    moved = _v16_13_move_record_with_dependents(builder, candidate_record, candidate_center)
                    changed_entities.extend(moved)

        after_pass = _v16_13_public_group_score(builder)
        if _v16_13_public_objective(after_pass) + 1e-5 >= current_total:
            break

    after_report = _v16_13_public_group_score(builder)
    return {
        "schema": "robohousegen.public_group_optimization.v16_13",
        "enabled": True,
        "method": "bounded_joint_local_search_public_function_groups",
        "max_passes": PUBLIC_GROUP_OPT_MAX_PASSES,
        "passes": passes,
        "step_m": PUBLIC_GROUP_OPT_STEP_M,
        "candidate_count": candidate_count,
        "before_report": before_report,
        "after_report": after_report,
        "changed_entities": sorted(set(changed_entities)),
        "improved": float(after_report.get("weighted_total", 0.0)) < float(before_report.get("weighted_total", 0.0)),
    }


def entity_box_from_candidate(item: dict[str, Any], center: tuple[float, float], yaw: float) -> list[float]:
    return base.box_from(center, item, yaw, clearance=0.0)


def candidate_pose_hard_penalty(room: dict[str, Any], item: dict[str, Any], role: str, center: tuple[float, float], yaw: float, placed_entities: list[dict[str, Any]]) -> tuple[float, list[dict[str, Any]]]:
    box = entity_box_from_candidate(item, center, yaw)
    issues: list[dict[str, Any]] = []
    penalty = 0.0
    if not box_inside_room(room, box, tol=0.02):
        penalty += 10000.0
        issues.append({"kind": "candidate_outside_room", "role": role, "box_xy_m": [round(v, 4) for v in box]})
    if role not in FLOOR_DECOR_ROLES and role not in {"book", "cup", "vase", "lamp"}:
        for other in placed_entities:
            if str(other.get("room_id", "")) != str(room.get("room_id", "")):
                continue
            other_role = str(other.get("role", ""))
            if other_role in FLOOR_DECOR_ROLES or other_role in {"book", "cup", "vase", "lamp"}:
                continue
            other_box = indoor_optimizer_entity_box(other)
            if other_box is None:
                continue
            ia = box_overlap_area(box, other_box)
            if ia <= 0.025:
                continue
            ratio = ia / max(1e-6, min(base.box_area(box), base.box_area(other_box)))
            if ratio > 0.08:
                penalty += 10000.0
                issues.append({"kind": "candidate_overlap", "role": role, "other_entity_id": other.get("entity_id"), "overlap_ratio": round(ratio, 5)})
                break
    return penalty, issues


def candidate_pose_manifest(
    *,
    role: str,
    room: dict[str, Any],
    item: dict[str, Any],
    slot: dict[str, Any] | None,
    placed_entities: list[dict[str, Any]],
    center: tuple[float, float],
    yaw: float,
) -> dict[str, Any]:
    slot_id = str((slot or {}).get("slot_id") or f"candidate_{role}")
    entity = copy.deepcopy(item)
    entity.update({
        "entity_id": f"candidate::{slot_id}",
        "role": role,
        "room_id": str(room.get("room_id", "")),
        "center_xy_m": [round(float(center[0]), 4), round(float(center[1]), 4)],
        "yaw_deg": round(normalize_yaw_deg(float(yaw)), 4),
        "layout_slot_id": slot_id,
    })
    for key in ["wall_anchor", "placement_side", "face_target_slot_id", "layout_relation"]:
        if slot and slot.get(key) is not None:
            entity[key] = slot.get(key)
    if "world_front_vector_xy" in entity or not entity.get("procedural_kind"):
        entity["world_front_vector_xy"] = [round(v, 4) for v in world_front_vector_for_asset(entity, float(entity["yaw_deg"]))]
    slots = [copy.deepcopy(slot)] if slot else []
    return {
        "scene_id": "constraint_first_candidate",
        "floor_plan": {"rooms": [copy.deepcopy(room)], "doors": [], "topology_adjacencies": []},
        "entities": copy.deepcopy(placed_entities) + [entity],
        "furniture_layout_slots": slots,
        "room_completeness": {"passed": True},
        "layout_validation": {"passed": True},
        "structured_contract_validation_v16": {"passed": True},
    }


def score_constraint_first_pose(
    *,
    role: str,
    room: dict[str, Any],
    item: dict[str, Any],
    slot: dict[str, Any] | None,
    placed_entities: list[dict[str, Any]],
    center: tuple[float, float],
    yaw: float,
) -> dict[str, Any]:
    manifest = candidate_pose_manifest(role=role, room=room, item=item, slot=slot, placed_entities=placed_entities, center=center, yaw=yaw)
    report = compute_residential_constraint_first_loss_report(manifest)
    hard_penalty, hard_issues = candidate_pose_hard_penalty(room, item, role, center, yaw, placed_entities)
    report["hard_validation_penalty"] = hard_penalty
    report["hard_issue_samples"] = hard_issues
    report["selection_weighted_total"] = round(float(report["weighted_total"]) + hard_penalty, 5)
    return report


def select_constraint_first_pose(
    *,
    role: str,
    room: dict[str, Any],
    item: dict[str, Any],
    slot: dict[str, Any] | None,
    placed_entities: list[dict[str, Any]],
    candidate_poses: list[dict[str, Any]],
) -> dict[str, Any]:
    scored: list[dict[str, Any]] = []
    for pose in candidate_poses:
        center_values = pose.get("center_xy_m") or pose.get("center") or [0.0, 0.0]
        center = (float(center_values[0]), float(center_values[1]))
        yaw = float(pose.get("yaw_deg", pose.get("yaw", 0.0)))
        score = score_constraint_first_pose(role=role, room=room, item=item, slot=slot, placed_entities=placed_entities, center=center, yaw=yaw)
        scored.append({
            "center_xy_m": [round(center[0], 4), round(center[1], 4)],
            "yaw_deg": round(normalize_yaw_deg(yaw), 4),
            "score": score,
        })
    if not scored:
        raise ValueError("select_constraint_first_pose requires at least one candidate pose")
    scored.sort(key=lambda entry: float(entry["score"]["selection_weighted_total"]))
    selected = copy.deepcopy(scored[0])
    selected["rejected_candidates"] = copy.deepcopy(scored[1:])
    selected["method_stage"] = "search_and_optimization"
    return selected


def candidate_weighted_total(manifest: dict[str, Any]) -> float:
    opt = manifest.get("garden_constraint_optimization_v16_4") or {}
    selected = opt.get("selected_score") or {}
    if "selection_weighted_total" in selected:
        return float(selected.get("selection_weighted_total", 0.0))
    if "weighted_total" in selected:
        return float(selected.get("weighted_total", 0.0))
    report = compute_garden_constraint_report(manifest)
    return float(report.get("weighted_total", 0.0))


def choose_lowest_loss_manifest(candidates: list[dict[str, Any]]) -> dict[str, Any]:
    if not candidates:
        raise ValueError("choose_lowest_loss_manifest requires at least one candidate")
    return copy.deepcopy(min(candidates, key=candidate_weighted_total))


ANCHOR_PRIORITY_BY_ROLE = {
    "cabinet": 10,
    "television": 10,
    "bed": 10,
    "dining_table": 10,
    "desk": 12,
    "wardrobe": 12,
    "refrigerator": 12,
    "sink": 12,
    "oven": 12,
    "range_hood": 12,
    "toilet": 12,
    "shower": 12,
    "bathtub": 12,
    "sofa": 20,
    "coffee_table": 30,
    "side_table": 35,
    "dining_chair": 40,
    "armchair": 40,
    "plant": 60,
    "rug": 70,
}

ANCHOR_PRIORITY_BY_SLOT_HINT = {
    "media": 5,
    "counter": 7,
    "cooktop": 8,
    "range_hood": 9,
    "sink": 10,
    "bed": 10,
    "sofa": 20,
    "coffee": 30,
    "side_table": 35,
    "chair": 40,
}

SINGLE_LAYOUT_POSITION_MUTABLE_ROLES = {"sofa", "coffee_table", "dining_chair", "side_table", "armchair", "plant", "rug"}
SINGLE_LAYOUT_YAW_MUTABLE_ROLES = {"sofa", "dining_chair", "armchair"}


def optimization_unit_id(entity: dict[str, Any]) -> str:
    return str(entity.get("layout_slot_id") or entity.get("entity_id") or "")


def relation_target_id(value: Any) -> str:
    return str(value or "")


def add_unique_constraint(target: list[list[str]], constraint: list[str]) -> None:
    if constraint not in target:
        target.append(constraint)


def graph_priority(entity: dict[str, Any]) -> tuple[int, str]:
    unit_id = optimization_unit_id(entity)
    role = str(entity.get("role", ""))
    priority = ANCHOR_PRIORITY_BY_ROLE.get(role, 50)
    for hint, hinted_priority in ANCHOR_PRIORITY_BY_SLOT_HINT.items():
        if hint in unit_id:
            priority = min(priority, hinted_priority)
    return priority, unit_id


def single_layout_mutability(entity: dict[str, Any]) -> tuple[bool, bool]:
    role = str(entity.get("role", ""))
    mutable_position = role in SINGLE_LAYOUT_POSITION_MUTABLE_ROLES
    mutable_yaw = role in SINGLE_LAYOUT_YAW_MUTABLE_ROLES
    if entity.get("wall_anchor") and role != "sofa":
        mutable_position = False
        mutable_yaw = False
    if entity.get("procedural_kind") == "desk_chair":
        mutable_position = True
        mutable_yaw = True
    return mutable_position, mutable_yaw


def build_indoor_constraint_graph(manifest: dict[str, Any]) -> dict[str, Any]:
    """Build an interpretable indoor constraint graph for single-layout repair."""
    rooms = manifest_rooms_by_id(manifest)
    entities = [ent for ent in manifest.get("entities", []) if optimization_unit_id(ent)]
    by_room_role = entities_by_room_role(manifest)
    by_unit = {optimization_unit_id(ent): ent for ent in entities}
    object_constraints: dict[str, list[list[str]]] = defaultdict(list)
    optimization_units: list[dict[str, Any]] = []

    for ent in entities:
        unit_id = optimization_unit_id(ent)
        role = str(ent.get("role", ""))
        room_id = str(ent.get("room_id", ""))
        if role in WALL_BACKED_ROLES_FOR_OPT or ent.get("wall_anchor"):
            add_unique_constraint(object_constraints[unit_id], ["edge", "global"])
            if ent.get("wall_anchor"):
                add_unique_constraint(object_constraints[unit_id], ["backed_by", str(ent.get("wall_anchor")), "position"])
        elif role in CENTER_ROLES_FOR_OPT:
            add_unique_constraint(object_constraints[unit_id], ["middle", "global"])
        else:
            add_unique_constraint(object_constraints[unit_id], ["middle", "global"])

        if ent.get("face_target_slot_id"):
            add_unique_constraint(object_constraints[unit_id], ["face_to", relation_target_id(ent.get("face_target_slot_id")), "rotation"])
        if ent.get("supported_by_entity_id"):
            add_unique_constraint(object_constraints[unit_id], ["near", relation_target_id(ent.get("supported_by_entity_id")), "distance"])

        priority, _ = graph_priority(ent)
        mutable_position, mutable_yaw = single_layout_mutability(ent)
        optimization_units.append({
            "unit_id": unit_id,
            "entity_id": ent.get("entity_id"),
            "room_id": room_id,
            "role": role,
            "anchor_priority": priority,
            "mutable_position": mutable_position,
            "mutable_yaw": mutable_yaw,
        })

    for room_id in sorted({str(ent.get("room_id", "")) for ent in entities}):
        sofa = next(iter(by_room_role.get((room_id, "sofa"), [])), None)
        media = next((ent for ent in by_room_role.get((room_id, "cabinet"), []) if "media" in optimization_unit_id(ent) or "media" in str(ent.get("entity_id", ""))), None)
        television = next(iter(by_room_role.get((room_id, "television"), [])), None)
        target_media = media or television
        if sofa and target_media:
            sofa_id = optimization_unit_id(sofa)
            media_id = optimization_unit_id(target_media)
            add_unique_constraint(object_constraints[sofa_id], ["near", media_id, "distance"])
            add_unique_constraint(object_constraints[sofa_id], ["face_to", media_id, "rotation"])
            add_unique_constraint(object_constraints[media_id], ["face_to", sofa_id, "rotation"])
            for coffee in by_room_role.get((room_id, "coffee_table"), []):
                coffee_id = optimization_unit_id(coffee)
                add_unique_constraint(object_constraints[coffee_id], ["middle", "global"])
                add_unique_constraint(object_constraints[coffee_id], ["near", sofa_id, "distance"])
                add_unique_constraint(object_constraints[coffee_id], ["near", media_id, "distance"])
        if media and television:
            media_id = optimization_unit_id(media)
            tv_id = optimization_unit_id(television)
            add_unique_constraint(object_constraints[tv_id], ["aligned", media_id, "alignment"])
            add_unique_constraint(object_constraints[tv_id], ["near", media_id, "distance"])

        if room_id == "kitchen":
            counter = find_room_entity_v16_22(entities, room_id, {"counter", "cabinet"}, tokens=("kitchen_counter",))
            sink = find_room_entity_v16_22(entities, room_id, {"sink"}, tokens=("kitchen_sink",))
            cooktop = find_room_entity_v16_22(entities, room_id, {"oven", "cooktop"}, tokens=("kitchen_cooktop", "cooktop"))
            hood = find_room_entity_v16_22(entities, room_id, {"range_hood", "hood"}, tokens=("kitchen_range_hood", "range_hood"))
            if counter:
                counter_id = optimization_unit_id(counter)
                for fixture in (sink, cooktop, hood):
                    if fixture:
                        fixture_id = optimization_unit_id(fixture)
                        add_unique_constraint(object_constraints[fixture_id], ["near", counter_id, "distance"])
                        add_unique_constraint(object_constraints[fixture_id], ["aligned", counter_id, "alignment"])
            if hood and cooktop:
                add_unique_constraint(object_constraints[optimization_unit_id(hood)], ["aligned", optimization_unit_id(cooktop), "alignment"])
            if sink and cooktop:
                add_unique_constraint(object_constraints[optimization_unit_id(sink)], ["work_run_gap", optimization_unit_id(cooktop), "distance"])

        if room_id == "bath":
            for fixture in [
                *by_room_role.get((room_id, "toilet"), []),
                *by_room_role.get((room_id, "sink"), []),
                *by_room_role.get((room_id, "shower"), []),
                *by_room_role.get((room_id, "bathtub"), []),
            ]:
                add_unique_constraint(object_constraints[optimization_unit_id(fixture)], ["front_clearance", "free", "position"])

        table = next(iter(by_room_role.get((room_id, "dining_table"), [])), None)
        if table:
            table_id = optimization_unit_id(table)
            add_unique_constraint(object_constraints[table_id], ["middle", "global"])
            for chair in by_room_role.get((room_id, "dining_chair"), []):
                chair_id = optimization_unit_id(chair)
                add_unique_constraint(object_constraints[chair_id], ["near", table_id, "distance"])
                add_unique_constraint(object_constraints[chair_id], ["face_to", table_id, "rotation"])

        bed = next(iter(by_room_role.get((room_id, "bed"), [])), None)
        if bed:
            bed_id = optimization_unit_id(bed)
            for side_table in by_room_role.get((room_id, "side_table"), []):
                side_id = optimization_unit_id(side_table)
                add_unique_constraint(object_constraints[side_id], ["near", bed_id, "distance"])
                add_unique_constraint(object_constraints[side_id], ["aligned", bed_id, "alignment"])

        desk = next(iter(by_room_role.get((room_id, "desk"), [])), None)
        if desk:
            desk_id = optimization_unit_id(desk)
            for chair in by_room_role.get((room_id, "dining_chair"), []):
                if chair.get("procedural_kind") == "desk_chair":
                    chair_id = optimization_unit_id(chair)
                    add_unique_constraint(object_constraints[chair_id], ["near", desk_id, "distance"])
                    add_unique_constraint(object_constraints[chair_id], ["face_to", desk_id, "rotation"])

    anchor_order: dict[str, list[str]] = {}
    for room_id in sorted({unit["room_id"] for unit in optimization_units}):
        room_units = [unit for unit in optimization_units if unit["room_id"] == room_id]
        room_units.sort(key=lambda unit: (int(unit["anchor_priority"]), str(unit["unit_id"])))
        anchor_order[room_id] = [str(unit["unit_id"]) for unit in room_units]

    return {
        "schema": "robohousegen.indoor_constraint_graph.v16_7",
        "scene_id": manifest.get("scene_id"),
        "rooms": {
            room_id: {
                "room_type": room.get("room_type"),
                "bounds_m": room.get("bounds_m"),
                "entity_count": sum(1 for ent in entities if str(ent.get("room_id", "")) == room_id),
            }
            for room_id, room in sorted(rooms.items())
        },
        "anchor_order": anchor_order,
        "object_constraints": {unit_id: constraints for unit_id, constraints in sorted(object_constraints.items())},
        "optimization_units": sorted(optimization_units, key=lambda unit: (str(unit["room_id"]), int(unit["anchor_priority"]), str(unit["unit_id"]))),
    }


def garden_selection_score_report(manifest: dict[str, Any]) -> dict[str, Any]:
    score = compute_garden_constraint_report(manifest)
    hard_penalty = 0.0 if candidate_is_hard_valid(manifest) else 10000.0
    orientation_penalty = float((score.get("quality_metrics") or {}).get("orientation_score_penalty", 0.0))
    score["hard_validation_penalty"] = hard_penalty
    score["orientation_score_penalty"] = round(orientation_penalty, 5)
    score["selection_weighted_total"] = round(float(score["weighted_total"]) + hard_penalty + orientation_penalty, 5)
    return score


def indoor_optimizer_entity_box(entity: dict[str, Any]) -> list[float] | None:
    center = entity_center_xy(entity)
    dims_xyz = entity.get("dimensions_m")
    if center is None or not dims_xyz or len(dims_xyz) < 2:
        return None
    item = {"dimensions_m": [float(dims_xyz[0]), float(dims_xyz[1]), float(dims_xyz[2]) if len(dims_xyz) > 2 else 0.5]}
    return base.box_from(center, item, float(entity.get("yaw_deg", 0.0)), clearance=0.0)


def box_inside_room(room: dict[str, Any], box: list[float], tol: float = 0.02) -> bool:
    x0, y0, x1, y1 = [float(v) for v in room.get("bounds_m", [0.0, 0.0, 0.0, 0.0])]
    return box[0] >= x0 - tol and box[1] >= y0 - tol and box[2] <= x1 + tol and box[3] <= y1 + tol


def entity_slot_text_v16_22(entity: dict[str, Any]) -> str:
    return " ".join(
        str(entity.get(key, "")).lower()
        for key in (
            "entity_id",
            "role",
            "asset_id",
            "layout_slot_id",
            "procedural_kind",
            "replaces_procedural_kind",
            "semantic_group",
        )
    )


def entity_matches_slot_or_role_v16_22(
    entity: dict[str, Any],
    roles: set[str],
    *,
    tokens: tuple[str, ...] = (),
) -> bool:
    role = str(entity.get("role", "")).lower()
    if role in roles:
        return True
    text = entity_slot_text_v16_22(entity)
    return any(token in text for token in tokens)


def find_room_entity_v16_22(
    entities: list[dict[str, Any]],
    room_id: str,
    roles: set[str],
    *,
    tokens: tuple[str, ...] = (),
) -> dict[str, Any] | None:
    return next(
        (
            entity
            for entity in entities
            if str(entity.get("room_id", "")) == str(room_id)
            and entity_matches_slot_or_role_v16_22(entity, roles, tokens=tokens)
        ),
        None,
    )


def entity_wall_side_v16_22(entity: dict[str, Any]) -> str:
    side = str(entity.get("wall_anchor") or entity.get("placement_side") or "")
    return side if side in {"N", "S", "E", "W"} else ""


FUNCTIONAL_ROOM_RICHNESS_SCHEMA_V16_21P = "robohousegen.functional_room_richness.v16_21p"


def room_entity_has_module_v16_21p(entity: dict[str, Any], module: str) -> bool:
    role = str(entity.get("role") or "").lower()
    text = entity_slot_text_v16_22(entity)
    if module == "counter":
        return role == "cabinet" and "kitchen_counter" in text
    if module == "upper_cabinet":
        return role == "cabinet" and "kitchen_upper_cabinet" in text
    if module == "sink":
        return role == "sink" and ("kitchen_sink" in text or "bath_sink" in text or "sink" in text)
    if module == "cooktop":
        return role in {"oven", "cooktop"} and ("cooktop" in text or "kitchen_cooktop" in text)
    if module == "range_hood":
        return role == "range_hood" or "range_hood" in text
    if module == "refrigerator":
        return role == "refrigerator" or "refrigerator" in text
    if module == "tabletop_detail":
        return role in {"cup", "vase", "book"} or any(token in text for token in ("small_bowl", "table_cup", "dining_plate", "book_stack"))
    if module == "sofa":
        return role == "sofa"
    if module == "coffee_table":
        return role == "coffee_table"
    if module == "media_console":
        return role == "cabinet" and any(token in text for token in ("media_console", "tv_stand", "tv cabinet", "living_media_console"))
    if module == "television":
        return role == "television"
    if module == "plant":
        return role == "plant"
    if module == "side_table":
        return role == "side_table"
    if module == "rug":
        return role == "rug"
    if module == "dining_table":
        return role == "dining_table"
    if module == "dining_chair":
        return role == "dining_chair"
    if module == "tableware":
        return role in {"cup", "vase"} or any(token in text for token in ("dining_plate", "centerpiece", "table_cup"))
    if module == "toilet":
        return role == "toilet"
    if module == "mirror":
        return role == "mirror"
    if module == "wet_fixture":
        return role in {"shower", "bathtub"} or any(token in text for token in ("shower", "bathtub"))
    if module == "bed":
        return role == "bed"
    if module == "wardrobe":
        return role == "wardrobe"
    if module == "vanity":
        return role == "desk" and ("vanity" in text or "master_vanity" in text)
    if module == "bed_foot_tv":
        return role == "television" and ("master_television" in text or "bed_foot" in text or "television" in text)
    if module == "bedside_table":
        return role == "side_table" or "bedside" in text or "nightstand" in text
    if module == "bedside_lamp":
        return role == "lamp" and ("bedside" in text or "lamp" in text)
    if module == "desk":
        return role == "desk" and ("bedroom_desk" in text or "guest_desk" in text or "study" in text or "desk" in text)
    if module == "desk_chair":
        return role in {"dining_chair", "desk_chair"} and ("desk_chair" in text or "guest_desk_chair" in text)
    if module == "bookcase":
        return role == "cabinet" and "bookcase" in text
    if module == "book":
        return role == "book" or "book" in text
    return False


def functional_room_richness_required_modules_v16_21p(room_id: str, room_type: str) -> list[str]:
    if room_id == "kitchen" or room_type == "kitchen":
        return ["counter", "upper_cabinet", "sink", "cooktop", "range_hood", "refrigerator"]
    if room_id == "living" or room_type == "living_room":
        return ["sofa", "coffee_table", "media_console", "television", "plant"]
    if room_id == "dining" or room_type == "dining_room":
        return ["dining_table", "dining_chair", "tableware"]
    if room_id == "bath" or room_type == "bathroom":
        return ["toilet", "sink", "mirror", "wet_fixture"]
    if room_id == "master" or room_type == "master_bedroom":
        return ["bed", "wardrobe", "vanity", "bed_foot_tv", "bedside_table", "bedside_lamp"]
    if room_id == "guest" or room_type == "guest_bedroom":
        return ["bed", "desk", "desk_chair", "bookcase", "wardrobe", "book"]
    if room_type in {"study", "study_room"} or room_id == "study":
        return ["desk", "desk_chair", "bookcase", "book"]
    return []


def functional_room_richness_enrichment_modules_v16_21p(room_id: str, room_type: str) -> list[str]:
    if room_id == "kitchen" or room_type == "kitchen":
        return ["tabletop_detail"]
    if room_id == "living" or room_type == "living_room":
        return ["side_table", "rug"]
    if room_id == "bath" or room_type == "bathroom":
        return ["tabletop_detail"]
    if room_id == "master" or room_type == "master_bedroom":
        return ["rug", "plant"]
    if room_id == "guest" or room_type == "guest_bedroom":
        return ["tabletop_detail"]
    return []


def compute_functional_room_richness_report_v16_21p(manifest: dict[str, Any]) -> dict[str, Any]:
    rooms = manifest_rooms_by_id(manifest)
    entities_by_room: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for entity in manifest.get("entities", []) or []:
        entities_by_room[str(entity.get("room_id") or "")].append(entity)
    room_reports: dict[str, dict[str, Any]] = {}
    missing_required: list[dict[str, Any]] = []
    missing_enrichment: list[dict[str, Any]] = []
    for room_id, room in rooms.items():
        room_type = str(room.get("room_type") or "")
        required = functional_room_richness_required_modules_v16_21p(room_id, room_type)
        enrichment = functional_room_richness_enrichment_modules_v16_21p(room_id, room_type)
        if not required and not enrichment:
            continue
        room_entities = entities_by_room.get(room_id, [])
        present: dict[str, bool] = {}
        for module in required + enrichment:
            present[module] = any(room_entity_has_module_v16_21p(entity, module) for entity in room_entities)
        for module in required:
            if not present.get(module):
                missing_required.append({"room_id": room_id, "room_type": room_type, "module": module})
        for module in enrichment:
            if not present.get(module):
                missing_enrichment.append({"room_id": room_id, "room_type": room_type, "module": module})
        required_present_count = sum(1 for module in required if present.get(module))
        enrichment_present_count = sum(1 for module in enrichment if present.get(module))
        required_score = required_present_count / max(1, len(required))
        enrichment_score = 1.0 if not enrichment else enrichment_present_count / max(1, len(enrichment))
        room_reports[room_id] = {
            "room_type": room_type,
            "required_modules": required,
            "enrichment_modules": enrichment,
            "present_modules": present,
            "required_passed": all(present.get(module) for module in required),
            "enrichment_missing": [module for module in enrichment if not present.get(module)],
            "required_present_count": required_present_count,
            "enrichment_present_count": enrichment_present_count,
            "score": round(0.8 * required_score + 0.2 * enrichment_score, 4),
        }
    scene_score = (
        sum(float(room.get("score", 0.0)) for room in room_reports.values()) / max(1, len(room_reports))
    )
    return {
        "schema": FUNCTIONAL_ROOM_RICHNESS_SCHEMA_V16_21P,
        "scene_id": manifest.get("scene_id"),
        "method": "manifest_level_functional_room_richness_audit",
        "passed": not missing_required,
        "scene_score": round(scene_score, 4),
        "missing_required": missing_required,
        "missing_enrichment": missing_enrichment,
        "rooms": room_reports,
    }


def kitchen_counter_run_length_v16_22(entity: dict[str, Any]) -> float:
    dims_xyz = entity.get("dimensions_m") or []
    if len(dims_xyz) < 2:
        return 0.0
    return max(float(dims_xyz[0]), float(dims_xyz[1]))


def fit_kitchen_counter_record_to_slot_hint_v16_58(
    record: dict[str, Any] | None,
    slot: dict[str, Any] | None,
    *,
    clearance: float = 0.0,
) -> bool:
    if not record or not slot:
        return False
    item = record.get("item") if isinstance(record.get("item"), dict) else record
    hint = slot.get("dimensions_hint_m")
    current = item.get("dimensions_m") if isinstance(item, dict) else None
    if not (isinstance(hint, list) and isinstance(current, list) and len(hint) >= 3 and len(current) >= 3):
        return False
    new_dims = [round(float(hint[0]), 5), round(float(hint[1]), 5), round(float(hint[2]), 5)]
    old_dims = [round(float(current[0]), 5), round(float(current[1]), 5), round(float(current[2]), 5)]
    if old_dims[0] <= new_dims[0] + 0.02 and old_dims[1] <= new_dims[1] + 0.02:
        return False
    item["dimensions_m"] = new_dims
    item["slot_fit_scale_v16_58"] = {
        "schema": "robohousegen.slot_fit_scale.v16_58",
        "slot_id": slot.get("slot_id"),
        "old_dimensions_m": old_dims,
        "new_dimensions_m": new_dims,
        "reason": "fit_real_kitchen_counter_to_metric_slot_dimensions_hint",
    }
    center = item.get("center_xy_m")
    if isinstance(center, list) and len(center) >= 2:
        box = base.box_from((float(center[0]), float(center[1])), item, float(item.get("yaw_deg", 0.0)), clearance=float(clearance))
        record["box"] = [round(float(value), 3) for value in box]
    return True


def wall_flush_slot_fit_enabled_v16_59(slot_id: str, output_role: str, slot: dict[str, Any] | None) -> bool:
    if not isinstance(slot, dict):
        return False
    if slot_id == "kitchen_counter" and output_role == "cabinet":
        return True
    if slot_id == "kitchen_upper_cabinet" and output_role == "cabinet":
        return True
    if slot_id == "living_media_console" and output_role == "cabinet":
        return True
    if output_role == "television" and slot_id.endswith("_television"):
        return True
    procedural_kind = str(slot.get("procedural_kind") or "").lower()
    if output_role == "desk" and (slot_id.endswith("_desk") or "desk" in procedural_kind):
        return True
    if output_role == "wardrobe" and (slot_id.endswith("_wardrobe") or "wardrobe" in procedural_kind):
        return True
    return False


def slot_fit_wall_flush_source_candidate_ok_v16_59(item: dict[str, Any], slot_id: str, output_role: str) -> bool:
    text = category_text(item)
    asset_text = " ".join(
        str(item.get(key) or "")
        for key in ("asset_id", "canonical_path", "runtime_path", "path")
    ).lower()
    if slot_id == "kitchen_upper_cabinet" and output_role == "cabinet":
        return has_any(
            text + " " + asset_text,
            ("topcabinet", "top cabinet", "upper cabinet", "wall cabinet"),
        ) and has_none(
            text,
            ("sink", "basin", "toilet", "oven", "stove", "refrigerator", "fridge", "chair", "table", "wardrobe", "closet", "bookcase", "television", "media", "console", "shower", "bathtub", "lamp", "bed"),
        )
    if slot_id == "kitchen_counter" and output_role == "cabinet":
        known_counter = any(token in asset_text for token in KNOWN_OVERSIZED_KITCHEN_COUNTER_ASSET_TOKENS_V16_58)
        if known_counter:
            return False
        return (
            has_any(text, ("kitchen counter", "base cabinet", "counter cupboard", "cabinet", "cupboard"))
        ) and has_none(
            text,
            (
                "sink",
                "basin",
                "toilet",
                "oven",
                "stove",
                "refrigerator",
                "fridge",
                "chair",
                "table",
                "wardrobe",
                "closet",
                "bookcase",
                "television",
                "tvcabinet",
                "tv cabinet",
                "model_tv",
                "media",
                "console",
                "shower",
                "bathtub",
                "lamp",
                "bed",
            ),
        )
    if slot_id == "living_media_console" and output_role == "cabinet":
        return media_console_candidate_ok_v16_58(item)
    if output_role == "television":
        return strict_role_category_ok(item, "television")
    if output_role == "desk":
        return is_bedroom_desk(item)
    if output_role == "wardrobe":
        return has_any(text, ("wardrobe", "closet")) and has_none(
            text,
            ("kitchen", "counter", "refrigerator", "fridge", "oven", "sink", "toilet", "television", "media"),
        )
    return False


def slot_fit_real_wall_flush_item_to_hint_v16_59(
    item: dict[str, Any],
    slot: dict[str, Any],
    *,
    reason: str,
) -> dict[str, Any]:
    fitted = copy.deepcopy(item)
    hint = slot.get("dimensions_hint_m")
    current = fitted.get("dimensions_m")
    if not (
        isinstance(hint, list)
        and isinstance(current, list)
        and len(hint) >= 3
        and len(current) >= 3
    ):
        return fitted
    old_dims = [round(float(current[0]), 5), round(float(current[1]), 5), round(float(current[2]), 5)]
    new_dims = [round(float(hint[0]), 5), round(float(hint[1]), 5), round(float(hint[2]), 5)]
    if old_dims[0] <= new_dims[0] + 0.02 and old_dims[1] <= new_dims[1] + 0.02:
        return fitted
    fitted["dimensions_m"] = new_dims
    fitted["slot_fit_scale_v16_59"] = {
        "schema": "robohousegen.slot_fit_scale.v16_59",
        "slot_id": slot.get("slot_id"),
        "old_dimensions_m": old_dims,
        "new_dimensions_m": new_dims,
        "reason": reason,
    }
    return fitted


def should_append_slot_fit_wall_flush_variant_v16_59(
    asset_id: str,
    fitted: dict[str, Any],
    seen_asset_ids: set[str],
) -> bool:
    if asset_id not in seen_asset_ids:
        return True
    return isinstance(fitted.get("slot_fit_scale_v16_59"), dict)


def wall_flush_parallel_edge_values_v16_59(
    room: dict[str, Any],
    side: str,
    item: dict[str, Any],
    yaw: float,
    *,
    clearance: float,
) -> list[float]:
    x0, y0, x1, y1 = b(room)
    w, d = base.dims_xy(item, yaw)
    margin = max(0.0, float(clearance))
    if side in {"N", "S"}:
        lo = x0 + w / 2.0 + margin
        hi = x1 - w / 2.0 - margin
    elif side in {"E", "W"}:
        lo = y0 + d / 2.0 + margin
        hi = y1 - d / 2.0 - margin
    else:
        return []
    if lo > hi:
        return []
    return [round(lo, 3), round(hi, 3)]


def wall_axis_delta_v16_22(
    first_center: tuple[float, float],
    second_center: tuple[float, float],
    side: str,
) -> float:
    if side in {"N", "S"}:
        return abs(float(first_center[0]) - float(second_center[0]))
    if side in {"E", "W"}:
        return abs(float(first_center[1]) - float(second_center[1]))
    return distance_xy(first_center, second_center)


def yaw_abs_diff_v16_22(first_yaw: float, second_yaw: float) -> float:
    return abs(((float(first_yaw) - float(second_yaw) + 180.0) % 360.0) - 180.0)


def fixture_front_clearance_box_v16_22(
    box: list[float],
    side: str,
    *,
    depth: float = BATH_FIXTURE_FRONT_CLEARANCE_M_V16_22,
) -> list[float] | None:
    if side == "N":
        return [box[0], box[1] - depth, box[2], box[1]]
    if side == "S":
        return [box[0], box[3], box[2], box[3] + depth]
    if side == "E":
        return [box[0] - depth, box[1], box[0], box[3]]
    if side == "W":
        return [box[2], box[1], box[2] + depth, box[3]]
    return None


def functional_room_bundle_warnings_v16_22(manifest: dict[str, Any]) -> list[dict[str, Any]]:
    rooms = manifest_rooms_by_id(manifest)
    entities = list(manifest.get("entities", []))
    warnings: list[dict[str, Any]] = []

    kitchen_room = rooms.get("kitchen")
    kitchen_entities = [
        entity for entity in entities if str(entity.get("room_id", "")) == "kitchen"
    ]
    counter = find_room_entity_v16_22(
        kitchen_entities,
        "kitchen",
        {"counter", "cabinet"},
        tokens=("kitchen_counter",),
    )
    sink = find_room_entity_v16_22(
        kitchen_entities,
        "kitchen",
        {"sink"},
        tokens=("kitchen_sink",),
    )
    cooktop = find_room_entity_v16_22(
        kitchen_entities,
        "kitchen",
        {"oven", "cooktop"},
        tokens=("kitchen_cooktop", "cooktop"),
    )
    hood = find_room_entity_v16_22(
        kitchen_entities,
        "kitchen",
        {"range_hood", "hood"},
        tokens=("kitchen_range_hood", "range_hood"),
    )
    if kitchen_room and counter:
        run_length = kitchen_counter_run_length_v16_22(counter)
        if run_length < KITCHEN_COUNTER_MIN_RUN_M_V16_22:
            warnings.append({
                "schema": FUNCTIONAL_ROOM_BUNDLE_SCHEMA_V16_22,
                "room_id": "kitchen",
                "kind": "kitchen_counter_run_too_short",
                "counter_entity_id": counter.get("entity_id"),
                "run_length_m": round(run_length, 4),
                "required_min_run_m": KITCHEN_COUNTER_MIN_RUN_M_V16_22,
            })
    if sink and cooktop:
        sink_center = entity_center_xy(sink)
        cook_center = entity_center_xy(cooktop)
        sink_side = entity_wall_side_v16_22(sink)
        cook_side = entity_wall_side_v16_22(cooktop)
        if sink_side and cook_side and sink_side != cook_side:
            warnings.append({
                "schema": FUNCTIONAL_ROOM_BUNDLE_SCHEMA_V16_22,
                "room_id": "kitchen",
                "kind": "kitchen_sink_cooktop_wall_mismatch",
                "sink_entity_id": sink.get("entity_id"),
                "cooktop_entity_id": cooktop.get("entity_id"),
                "sink_side": sink_side,
                "cooktop_side": cook_side,
            })
        if sink_center and cook_center:
            side = sink_side or cook_side
            axis_gap = wall_axis_delta_v16_22(sink_center, cook_center, side)
            if (
                axis_gap < KITCHEN_SINK_COOKTOP_MIN_AXIS_GAP_M_V16_22
                or axis_gap > KITCHEN_SINK_COOKTOP_MAX_AXIS_GAP_M_V16_22
            ):
                warnings.append({
                    "schema": FUNCTIONAL_ROOM_BUNDLE_SCHEMA_V16_22,
                    "room_id": "kitchen",
                    "kind": "kitchen_sink_cooktop_work_run_spacing_bad",
                    "sink_entity_id": sink.get("entity_id"),
                    "cooktop_entity_id": cooktop.get("entity_id"),
                    "axis_gap_m": round(axis_gap, 4),
                    "desired_axis_gap_m": [
                        KITCHEN_SINK_COOKTOP_MIN_AXIS_GAP_M_V16_22,
                        KITCHEN_SINK_COOKTOP_MAX_AXIS_GAP_M_V16_22,
                    ],
                })
    if hood and cooktop:
        hood_center = entity_center_xy(hood)
        cook_center = entity_center_xy(cooktop)
        hood_side = entity_wall_side_v16_22(hood)
        cook_side = entity_wall_side_v16_22(cooktop)
        if hood_side and cook_side and hood_side != cook_side:
            warnings.append({
                "schema": FUNCTIONAL_ROOM_BUNDLE_SCHEMA_V16_22,
                "room_id": "kitchen",
                "kind": "kitchen_hood_cooktop_wall_mismatch",
                "hood_entity_id": hood.get("entity_id"),
                "cooktop_entity_id": cooktop.get("entity_id"),
                "hood_side": hood_side,
                "cooktop_side": cook_side,
            })
        if hood_center and cook_center:
            side = hood_side or cook_side
            axis_delta = wall_axis_delta_v16_22(hood_center, cook_center, side)
            if axis_delta > KITCHEN_HOOD_COOKTOP_MAX_AXIS_DELTA_M_V16_22:
                warnings.append({
                    "schema": FUNCTIONAL_ROOM_BUNDLE_SCHEMA_V16_22,
                    "room_id": "kitchen",
                    "kind": "kitchen_hood_cooktop_axis_misaligned",
                    "hood_entity_id": hood.get("entity_id"),
                    "cooktop_entity_id": cooktop.get("entity_id"),
                    "axis_delta_m": round(axis_delta, 4),
                    "axis_delta_limit_m": KITCHEN_HOOD_COOKTOP_MAX_AXIS_DELTA_M_V16_22,
                })

    living_entities = [
        entity for entity in entities if str(entity.get("room_id", "")) == "living"
    ]
    media = find_room_entity_v16_22(
        living_entities,
        "living",
        {"media_console", "media_cabinet"},
        tokens=("living_media_console", "media_console"),
    )
    tv = find_room_entity_v16_22(
        living_entities,
        "living",
        {"television"},
        tokens=("living_television", "television", "tv_panel"),
    )
    if media and not tv:
        warnings.append({
            "schema": FUNCTIONAL_ROOM_BUNDLE_SCHEMA_V16_22,
            "room_id": "living",
            "kind": "living_missing_tv_panel",
            "media_entity_id": media.get("entity_id"),
        })
    if media and tv:
        media_id = str(media.get("entity_id", ""))
        if str(tv.get("layout_slot_id") or "") != "living_television" or str(tv.get("supported_by_entity_id") or "") != media_id:
            warnings.append({
                "schema": FUNCTIONAL_ROOM_BUNDLE_SCHEMA_V16_22,
                "room_id": "living",
                "kind": "living_tv_missing_media_slot_binding",
                "tv_entity_id": tv.get("entity_id"),
                "media_entity_id": media.get("entity_id"),
                "tv_layout_slot_id": tv.get("layout_slot_id"),
                "tv_supported_by_entity_id": tv.get("supported_by_entity_id"),
            })
        tv_side = entity_wall_side_v16_22(tv)
        media_side = entity_wall_side_v16_22(media)
        if tv_side and media_side and tv_side != media_side:
            warnings.append({
                "schema": FUNCTIONAL_ROOM_BUNDLE_SCHEMA_V16_22,
                "room_id": "living",
                "kind": "living_tv_media_wall_mismatch",
                "tv_entity_id": tv.get("entity_id"),
                "media_entity_id": media.get("entity_id"),
                "tv_side": tv_side,
                "media_side": media_side,
            })
        tv_center = entity_center_xy(tv)
        media_center = entity_center_xy(media)
        if tv_center and media_center:
            axis_delta = wall_axis_delta_v16_22(tv_center, media_center, tv_side or media_side)
            if axis_delta > LIVING_TV_MEDIA_MAX_AXIS_DELTA_M_V16_22:
                warnings.append({
                    "schema": FUNCTIONAL_ROOM_BUNDLE_SCHEMA_V16_22,
                    "room_id": "living",
                    "kind": "living_tv_media_axis_misaligned",
                    "tv_entity_id": tv.get("entity_id"),
                    "media_entity_id": media.get("entity_id"),
                    "axis_delta_m": round(axis_delta, 4),
                    "axis_delta_limit_m": LIVING_TV_MEDIA_MAX_AXIS_DELTA_M_V16_22,
                })
        yaw_delta = yaw_abs_diff_v16_22(
            float(tv.get("contract_yaw_deg", tv.get("yaw_deg", 0.0))),
            float(media.get("contract_yaw_deg", media.get("yaw_deg", 0.0))),
        )
        if yaw_delta > 35.0:
            warnings.append({
                "schema": FUNCTIONAL_ROOM_BUNDLE_SCHEMA_V16_22,
                "room_id": "living",
                "kind": "living_tv_media_yaw_misaligned",
                "tv_entity_id": tv.get("entity_id"),
                "media_entity_id": media.get("entity_id"),
                "yaw_delta_deg": round(yaw_delta, 3),
            })

    bath_room = rooms.get("bath")
    bath_entities = [
        entity for entity in entities if str(entity.get("room_id", "")) == "bath"
    ]
    if bath_room:
        door_keepouts = bath_door_keepout_boxes(manifest.get("floor_plan", {}), "bath")
        fixture_entries: list[tuple[dict[str, Any], list[float], str]] = []
        for fixture in bath_entities:
            if str(fixture.get("role", "")) not in {"toilet", "sink", "shower", "bathtub"}:
                continue
            side = entity_wall_side_v16_22(fixture)
            box = indoor_optimizer_entity_box(fixture)
            if not side or box is None:
                continue
            fixture_entries.append((fixture, box, side))
        for fixture, fixture_box, side in fixture_entries:
            clear = fixture_front_clearance_box_v16_22(fixture_box, side)
            if clear is None:
                continue
            if not box_inside_room(bath_room, clear, tol=0.02):
                warnings.append({
                    "schema": FUNCTIONAL_ROOM_BUNDLE_SCHEMA_V16_22,
                    "room_id": "bath",
                    "kind": "bath_fixture_front_clearance_outside_room",
                    "entity_id": fixture.get("entity_id"),
                    "role": fixture.get("role"),
                    "side": side,
                    "clearance_box": [round(value, 4) for value in clear],
                })
            blocker_id = None
            blocker_role = None
            overlap_area = 0.0
            for zone in door_keepouts:
                area = box_overlap_area(clear, zone)
                if area > overlap_area:
                    blocker_id = "bath_door_keepout"
                    blocker_role = "door_keepout"
                    overlap_area = area
            for other, other_box, _other_side in fixture_entries:
                if str(other.get("entity_id")) == str(fixture.get("entity_id")):
                    continue
                area = box_overlap_area(clear, other_box)
                if area > overlap_area:
                    blocker_id = str(other.get("entity_id"))
                    blocker_role = str(other.get("role"))
                    overlap_area = area
            if overlap_area > BATH_FRONT_CLEARANCE_OVERLAP_TOL_M2_V16_22:
                warnings.append({
                    "schema": FUNCTIONAL_ROOM_BUNDLE_SCHEMA_V16_22,
                    "room_id": "bath",
                    "kind": "bath_fixture_front_clearance_blocked",
                    "entity_id": fixture.get("entity_id"),
                    "role": fixture.get("role"),
                    "side": side,
                    "blocked_by": blocker_id,
                    "blocked_role": blocker_role,
                    "overlap_area_m2": round(overlap_area, 4),
                    "clearance_box": [round(value, 4) for value in clear],
                })

    return warnings


def manifest_state_is_locally_safe(manifest: dict[str, Any], entity_id: str) -> bool:
    rooms = manifest_rooms_by_id(manifest)
    target = next((ent for ent in manifest.get("entities", []) if str(ent.get("entity_id")) == entity_id), None)
    if target is None:
        return False
    room = rooms.get(str(target.get("room_id", "")))
    target_box = indoor_optimizer_entity_box(target)
    if room is None or target_box is None or not box_inside_room(room, target_box):
        return False
    target_role = str(target.get("role", ""))
    if target_role in FLOOR_DECOR_ROLES or target_role in {"book", "cup", "vase", "lamp"}:
        return True
    for other in manifest.get("entities", []):
        if str(other.get("entity_id")) == entity_id or str(other.get("room_id", "")) != str(target.get("room_id", "")):
            continue
        other_role = str(other.get("role", ""))
        if other_role in FLOOR_DECOR_ROLES or other_role in {"book", "cup", "vase", "lamp"}:
            continue
        if target.get("supported_by_entity_id") == other.get("entity_id") or other.get("supported_by_entity_id") == target.get("entity_id"):
            continue
        other_box = indoor_optimizer_entity_box(other)
        if other_box is None:
            continue
        inter = base.intersection(target_box, other_box)
        ia = base.box_area(inter)
        if ia <= 0.025:
            continue
        ratio = ia / max(1e-6, min(base.box_area(target_box), base.box_area(other_box)))
        if ratio > 0.08:
            return False
    return True


def yaw_toward(source: dict[str, Any], target: dict[str, Any]) -> float | None:
    source_center = entity_center_xy(source)
    target_center = entity_center_xy(target)
    if source_center is None or target_center is None:
        return None
    dx = target_center[0] - source_center[0]
    dy = target_center[1] - source_center[1]
    if abs(dx) < 1e-6 and abs(dy) < 1e-6:
        return None
    return normalize_yaw_deg(math.degrees(math.atan2(dx, dy)))


def target_entity_for_constraint(unit_by_id: dict[str, dict[str, Any]], entity: dict[str, Any], target_id: str) -> dict[str, Any] | None:
    if target_id in unit_by_id:
        return unit_by_id[target_id]
    return next((ent for ent in unit_by_id.values() if str(ent.get("entity_id")) == target_id), None)


def candidate_yaws_for_entity(entity: dict[str, Any], constraints: list[list[str]], unit_by_id: dict[str, dict[str, Any]]) -> list[float]:
    current = normalize_yaw_deg(float(entity.get("yaw_deg", 0.0)))
    out = [current, 0.0, 90.0, -90.0, 180.0]
    for constraint in constraints:
        if len(constraint) >= 3 and constraint[0] == "face_to" and constraint[-1] == "rotation":
            target = target_entity_for_constraint(unit_by_id, entity, constraint[1])
            if target:
                yaw = yaw_toward(entity, target)
                if yaw is not None:
                    out.insert(0, yaw)
    deduped: list[float] = []
    for yaw in out:
        normalized = normalize_yaw_deg(yaw)
        if all(abs(normalized - existing) > 1e-4 for existing in deduped):
            deduped.append(normalized)
    return deduped


def candidate_centers_for_entity(entity: dict[str, Any], room: dict[str, Any], constraints: list[list[str]]) -> list[tuple[float, float]]:
    center = entity_center_xy(entity)
    if center is None:
        return []
    centers = [center]
    step = SINGLE_LAYOUT_OPT_STEP_M
    for dx, dy in [(step, 0.0), (-step, 0.0), (0.0, step), (0.0, -step), (2 * step, 0.0), (-2 * step, 0.0), (0.0, 2 * step), (0.0, -2 * step)]:
        centers.append((center[0] + dx, center[1] + dy))
    dims_xyz = entity.get("dimensions_m") or [0.4, 0.4, 0.4]
    width = float(dims_xyz[0])
    depth = float(dims_xyz[1]) if len(dims_xyz) > 1 else width
    x0, y0, x1, y1 = [float(v) for v in room.get("bounds_m", [0.0, 0.0, 0.0, 0.0])]
    side = str(entity.get("wall_anchor") or "")
    if side == "E":
        centers.append((x1 - max(width, depth) / 2.0, center[1]))
    elif side == "W":
        centers.append((x0 + max(width, depth) / 2.0, center[1]))
    elif side == "N":
        centers.append((center[0], y1 - max(width, depth) / 2.0))
    elif side == "S":
        centers.append((center[0], y0 + max(width, depth) / 2.0))
    if any(len(c) >= 2 and c[0] == "middle" and c[-1] == "global" for c in constraints):
        centers.append(room_center_xy(room))
    deduped: list[tuple[float, float]] = []
    for cx, cy in centers:
        rounded = (round(float(cx), 3), round(float(cy), 3))
        if rounded not in deduped:
            deduped.append(rounded)
    return deduped


def apply_entity_pose(entity: dict[str, Any], center: tuple[float, float], yaw: float) -> None:
    entity["center_xy_m"] = [round(float(center[0]), 4), round(float(center[1]), 4)]
    entity["yaw_deg"] = round(normalize_yaw_deg(yaw), 4)
    if "world_front_vector_xy" in entity:
        v = world_front_vector_for_asset(entity, float(entity["yaw_deg"]))
        entity["world_front_vector_xy"] = [round(v[0], 4), round(v[1], 4)]


def failed_constraint_samples(score: dict[str, Any]) -> list[dict[str, Any]]:
    metrics = score.get("quality_metrics") or {}
    return list(metrics.get("relation_failed_samples") or []) + list(metrics.get("orientation_failed_samples") or [])


def optimize_single_layout_manifest(manifest: dict[str, Any]) -> dict[str, Any]:
    optimized = copy.deepcopy(manifest)
    graph = build_indoor_constraint_graph(optimized)
    before_score = garden_selection_score_report(optimized)
    best_score = before_score
    changed_entities: list[dict[str, Any]] = []
    rooms = manifest_rooms_by_id(optimized)

    for _pass_index in range(SINGLE_LAYOUT_OPT_MAX_PASSES):
        improved_this_pass = False
        for unit in graph["optimization_units"]:
            if not unit.get("mutable_yaw", True) and not unit.get("mutable_position", True):
                continue
            unit_id = str(unit["unit_id"])
            entity = next((ent for ent in optimized.get("entities", []) if optimization_unit_id(ent) == unit_id), None)
            room = rooms.get(str(unit.get("room_id", "")))
            if entity is None or room is None:
                continue
            original_center = entity_center_xy(entity)
            original_yaw = float(entity.get("yaw_deg", 0.0))
            if original_center is None:
                continue
            constraints = graph["object_constraints"].get(unit_id, [])
            unit_by_id = {optimization_unit_id(ent): ent for ent in optimized.get("entities", []) if optimization_unit_id(ent)}
            centers = candidate_centers_for_entity(entity, room, constraints) if unit.get("mutable_position", True) else [original_center]
            yaws = candidate_yaws_for_entity(entity, constraints, unit_by_id) if unit.get("mutable_yaw", True) else [original_yaw]

            entity_best_center = original_center
            entity_best_yaw = original_yaw
            entity_best_score = best_score
            for center in centers:
                for yaw in yaws:
                    trial = copy.deepcopy(optimized)
                    trial_entity = next((ent for ent in trial.get("entities", []) if optimization_unit_id(ent) == unit_id), None)
                    if trial_entity is None:
                        continue
                    apply_entity_pose(trial_entity, center, yaw)
                    if not manifest_state_is_locally_safe(trial, str(trial_entity.get("entity_id"))):
                        continue
                    trial_score = garden_selection_score_report(trial)
                    if float(trial_score["selection_weighted_total"]) + 1e-5 < float(entity_best_score["selection_weighted_total"]):
                        entity_best_center = center
                        entity_best_yaw = yaw
                        entity_best_score = trial_score
            if float(entity_best_score["selection_weighted_total"]) + 1e-5 < float(best_score["selection_weighted_total"]):
                apply_entity_pose(entity, entity_best_center, entity_best_yaw)
                changed_entities.append({
                    "unit_id": unit_id,
                    "entity_id": entity.get("entity_id"),
                    "room_id": unit.get("room_id"),
                    "role": unit.get("role"),
                    "before_center_xy_m": [round(original_center[0], 4), round(original_center[1], 4)],
                    "after_center_xy_m": list(entity.get("center_xy_m", [])),
                    "before_yaw_deg": round(normalize_yaw_deg(original_yaw), 4),
                    "after_yaw_deg": entity.get("yaw_deg"),
                    "before_selection_weighted_total": best_score.get("selection_weighted_total"),
                    "after_selection_weighted_total": entity_best_score.get("selection_weighted_total"),
                })
                best_score = entity_best_score
                improved_this_pass = True
        if not improved_this_pass:
            break

    after_score = garden_selection_score_report(optimized)
    optimized["single_layout_global_optimization_v16_7"] = {
        "enabled": True,
        "method": "single_layout_constraint_graph_local_search",
        "single_layout_candidate_count": 1,
        "max_passes": SINGLE_LAYOUT_OPT_MAX_PASSES,
        "step_m": SINGLE_LAYOUT_OPT_STEP_M,
        "constraint_graph": graph,
        "before_score": before_score,
        "after_score": after_score,
        "changed_entities": changed_entities,
        "remaining_failed_checks": failed_constraint_samples(after_score),
    }
    optimized["garden_constraint_optimization_v16_4"] = {
        "enabled": USE_GARDEN_CONSTRAINT_OPT,
        "candidate_index": 0,
        "candidate_scene_index": optimized.get("scene_index", 0),
        "candidate_count": 1,
        "selected_score": after_score,
        "single_layout_global_optimizer_v16_7": True,
    }
    return optimized


def candidate_centers_v8(room: dict[str, Any], item: dict[str, Any], yaw: float, preferred: list[tuple[float, float]], rng: random.Random) -> list[tuple[float, float]]:
    # No whole-room random grid fallback. Only local perturbations around semantically chosen anchors.
    offsets = [(0, 0), (0.25, 0), (-0.25, 0), (0, 0.25), (0, -0.25), (0.45, 0), (-0.45, 0), (0, 0.45), (0, -0.45), (0.35, 0.35), (-0.35, 0.35), (0.35, -0.35), (-0.35, -0.35)]
    centers: list[tuple[float, float]] = []
    for px, py in preferred:
        for dx, dy in offsets:
            cc = base.clamp_center(room, item, yaw, (px + dx, py + dy), margin=0.18)
            if cc is not None:
                rounded = (round(cc[0], 3), round(cc[1], 3))
                if rounded not in centers:
                    centers.append(rounded)
    return centers


# Monkey-patch the v2 module so its inherited LayoutBuilder.place no longer scatters
# rejected furniture across the room on a shuffled grid.
base.candidate_centers = candidate_centers_v8


def sanitize_render_manifest_item_v16_21(item: dict[str, Any]) -> dict[str, Any]:
    out = dict(item)
    suffix = str(out.get("suffix") or "").lower()
    path_text = str(out.get("canonical_path") or out.get("runtime_path") or out.get("path") or "").lower()
    if not suffix:
        for ext in (".usdc", ".usda", ".usd", ".glb"):
            if path_text.endswith(ext) or ext in path_text:
                suffix = ext
                break
    if suffix in {".usd", ".usda", ".usdc", ".glb"} and "asset_sha256" in out:
        out["source_asset_sha256_v16_21"] = out.pop("asset_sha256")
        out["render_manifest_sanitized_v16_21"] = "removed_import_asset_sha256"
    return out


class LayoutBuilderV8(base.LayoutBuilder):
    def __init__(self, scene_index: int, plan: dict[str, Any], pools: dict[str, list[dict[str, Any]]], rng: random.Random, *, bed_slots: list[dict[str, Any]] | None = None):
        super().__init__(scene_index, plan, pools, rng)
        self._door_zones = door_zones(plan)
        self._open_connection_zones = {
            str(room.get("room_id")): open_connection_keepout_boxes_v16_15(plan, str(room.get("room_id")))
            for room in plan.get("rooms", [])
            if room.get("room_id")
        }
        self.metric_layout_contract = build_metric_layout_contract_v14(plan)
        self.furniture_layout_slots = generate_furniture_layout_slots_v14(plan, self.metric_layout_contract, bed_slots=bed_slots)
        if bed_slots is None:
            from bed_head_window_contract import initialize_bed_window_exclusions
            initialize_bed_window_exclusions(plan,self.furniture_layout_slots)
            add_exterior_windows(plan)
        self.metric_layout_contract['windows'] = build_window_contract_v14(plan)
        reserved_beds = [slot for slot in self.furniture_layout_slots if slot.get('role') == 'bed']
        self.furniture_layout_slots = generate_furniture_layout_slots_v14(plan,self.metric_layout_contract,bed_slots=reserved_beds)
        self.metric_layout_contract['windows'] = build_window_contract_v14(plan)
        self.slot_by_id = {slot["slot_id"]: slot for slot in self.furniture_layout_slots}
        self.semantic_warnings: list[dict[str, Any]] = []
        self.constraint_first_decisions: list[dict[str, Any]] = []
        self.asset_orientation_overlay = load_asset_orientation_overlay(ASSET_ORIENTATION_OVERLAY_PATH)
        self._room_conditioned_preferred_asset_id: str | None = None
        self._asset_use_counts_v16_101: defaultdict[str, int] = defaultdict(int)
        self._asset_selection_history_v16_101: list[dict[str, Any]] = []
        self._asset_selection_pool_stats_v16_101: list[dict[str, Any]] = []
        self._asset_selection_shortages_v16_101: list[dict[str, Any]] = []
        self._asset_selection_call_index_v16_101 = 0
        self._asset_suite_preferred_ids_v16_101: dict[str, str] = {}
        self._asset_suite_breaks_v16_101: list[dict[str, Any]] = []

    def add_entity(self, item: dict[str, Any], room_id: str, output_role: str, center: tuple[float, float], yaw: float, *, suffix: str | None = None, base_z: float = 0.0, supported_by: str | None = None, placement_box: list[float] | None = None, pool_key: str | None = None) -> dict[str, Any]:
        reasons = asset_admission_reasons_v17(item, pool_key, output_role)
        if BLENDER_SAFE_ASSET_FILTER_ENABLED and not entity_is_procedural_or_placeholder_v16_15(item) and not asset_is_blender_safe_v16_13b(item):
            reasons.append("blender_safe_filter")
        if reasons:
            raise ValueError(f"asset_admission_rejected:{output_role}:{item.get('asset_id')}:{','.join(reasons)}")
        rec = super().add_entity(
            sanitize_render_manifest_item_v16_21(item),
            room_id,
            output_role,
            center,
            yaw,
            suffix=suffix,
            base_z=base_z,
            supported_by=supported_by,
            placement_box=placement_box,
            pool_key=pool_key,
        )
        asset_id = str(item.get("asset_id") or rec.get("item", {}).get("asset_id") or "")
        self._asset_use_counts_v16_101[asset_id] += 1
        BATCH_ASSET_USE_COUNTS_V16_101[("*", asset_id)] += 1
        BATCH_ASSET_USE_COUNTS_V16_101[(output_role, asset_id)] += 1
        suite_key = "dining_chair" if output_role in {"dining_chair", "real_dining_chair"} else ""
        if suite_key and asset_id:
            previous = self._asset_suite_preferred_ids_v16_101.setdefault(suite_key, asset_id)
            if previous != asset_id:
                self._asset_suite_breaks_v16_101.append({
                    "suite": suite_key,
                    "expected_asset_id": previous,
                    "selected_asset_id": asset_id,
                    "role": output_role,
                    "reason": "preferred_suite_candidate_not_feasible",
                })
        self._asset_selection_history_v16_101.append({
            "kind": "selected",
            "asset_id": asset_id,
            "role": output_role,
            "pool_key": pool_key or output_role,
            "room_id": room_id,
            "scene_index": self.scene_index,
        })
        self._flush_asset_selection_checkpoint_v16_101()
        return rec

    def _record_asset_candidate_attempt_v16_101(
        self,
        *,
        item: dict[str, Any],
        output_role: str,
        pool_key: str,
        stage: str,
        reason: str,
    ) -> None:
        self._asset_selection_history_v16_101.append({
            "kind": "rejected",
            "asset_id": str(item.get("asset_id") or ""),
            "role": output_role,
            "pool_key": pool_key,
            "stage": stage,
            "reason": reason,
            "scene_index": self.scene_index,
        })

    def _flush_asset_selection_checkpoint_v16_101(self) -> None:
        BATCH_ASSET_SELECTION_SCENES_V16_101[self.scene_index] = self.asset_selection_report_v16_101()
        try:
            path = OUT_ROOT / "asset_selection_checkpoint_v16_101.json"
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps({
                "schema": "robohousegen.asset_selection_checkpoint.v16_101",
                "router_version": ASSET_SELECTION_ROUTER_VERSION_V16_101,
                "seed": SEED,
                "reuse_penalty": ASSET_REUSE_PENALTY_V16_101,
                "scenes": {str(k): v for k, v in sorted(BATCH_ASSET_SELECTION_SCENES_V16_101.items())},
                "batch_asset_use_counts": {f"{role}:{asset_id}": count for (role, asset_id), count in sorted(BATCH_ASSET_USE_COUNTS_V16_101.items())},
            }, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        except OSError:
            # Checkpoint persistence must not alter placement behavior on read-only outputs.
            pass

    def asset_selection_report_v16_101(self) -> dict[str, Any]:
        selected = [event for event in self._asset_selection_history_v16_101 if event.get("kind") == "selected"]
        return {
            "schema": "robohousegen.asset_selection_report.v16_101",
            "router_version": ASSET_SELECTION_ROUTER_VERSION_V16_101,
            "scene_index": self.scene_index,
            "seed": SEED + self.scene_index,
            "reuse_penalty": ASSET_REUSE_PENALTY_V16_101,
            "selected_count": len(selected),
            "unique_selected_asset_count": len({str(event.get("asset_id")) for event in selected}),
            "reuse_ratio_unique_over_selected": round(
                len({str(event.get("asset_id")) for event in selected}) / max(1, len(selected)), 3
            ),
            "pool_stats": list(self._asset_selection_pool_stats_v16_101),
            "shortages": list(self._asset_selection_shortages_v16_101),
            "suite_preferred_asset_ids": dict(self._asset_suite_preferred_ids_v16_101),
            "suite_breaks": list(self._asset_suite_breaks_v16_101),
            "selection_history": list(self._asset_selection_history_v16_101),
        }

    def pool(self, pool_key: str) -> list[dict[str, Any]]:
        if PROCEDURAL_ALGORITHM_ONLY and pool_key in {"real_dining_chair", "dining_table_real", "real_chair"}:
            role = "dining_table" if pool_key == "dining_table_real" else "dining_chair"
            return self.pools.get(role, [])
        if pool_key in TABLEWARE_ALIAS_KIND_BY_POOL_V16_98:
            return backfill_tableware_alias_pools_v16_98(self.pools).get(pool_key, [])
        if pool_key == "upright_refrigerator":
            filtered = [item for item in self.pools.get("refrigerator", []) if is_upright_fridge(item)]
            return filtered or self.pools.get("refrigerator", [])
        if pool_key == "bedroom_desk":
            merged = unique_asset_items_v16_83(list(self.pools.get("bedroom_desk", [])) + list(self.pools.get("desk", [])))
            filtered = [item for item in merged if is_bedroom_desk(item)]
            return filtered or merged
        if pool_key == "bath_sink":
            merged = unique_asset_items_v16_83(list(self.pools.get("bath_sink", [])) + list(self.pools.get("sink", [])))
            filtered = [item for item in merged if is_bath_sink(item)]
            return filtered
        if pool_key == "real_dining_chair":
            return real_dining_chair_candidates_v16_17(self.pools)
        if pool_key == "real_chair":
            merged = (
                list(self.pools.get("desk_chair", []))
                + list(self.pools.get("dining_chair", []))
                + list(self.pools.get("armchair", []))
            )
            filtered = []
            seen: set[str] = set()
            for item in merged:
                aid = str(item.get("asset_id"))
                if aid in seen:
                    continue
                if item.get("procedural_kind") or str(item.get("source") or "") == "procedural_asset_pool_fallback":
                    continue
                if not allow_room_conditioned_asset_in_pool_v16_25(item, "real_chair"):
                    continue
                seen.add(aid)
                text = category_text(item)
                x, y, z = dims3(item)
                if (
                    is_guest_desk_chair_seed_v16_27(item)
                    and ("chair" in text)
                    and 0.38 <= min(x, y) <= 0.92
                    and 0.42 <= max(x, y) <= 1.18
                    and 0.45 <= z <= 1.50
                ):
                    filtered.append(item)
                    continue
                if ("chair" in text) and not any(bad in text for bad in ("armchair", "tablechair", "teatablechair", "wheelchair", "office", "gaming", "stool", "bar stool", "swing", "sofa", "table")) and 0.38 <= min(x, y) <= 0.92 and 0.42 <= max(x, y) <= 1.18 and 0.45 <= z <= 1.50:
                    filtered.append(item)
            return filtered
        if pool_key == "dining_table_real":
            merged = list(self.pools.get("dining_table", []))
            filtered = []
            seen: set[str] = set()
            for item in merged:
                aid = str(item.get("asset_id"))
                if aid in seen:
                    continue
                seen.add(aid)
                text = category_text(item)
                x, y, z = dims3(item)
                if has_any(text, ("dining table", "table")) and has_none(text, ("tablet", "tablecloth", "foldingtable", "folding table", "small_living_room", "small living room", "desk", "coffee", "dressing", "chair", "stool", "lamp", "toy", "cabinet", "wardrobe", "teatablechair", "sink", "toilet")) and 0.42 <= min(x, y) <= 1.50 and 0.75 <= max(x, y) <= 2.30 and 0.45 <= z <= 1.10:
                    filtered.append(item)
            return filtered
        if pool_key == "media_console":
            merged = unique_asset_items_v16_83(list(self.pools.get("media_console", [])) + list(self.pools.get("cabinet", [])))
            return media_console_candidates_v16_58(merged)
        if pool_key == "kitchen_counter":
            dedicated = kitchen_counter_candidates_v16_58(unique_asset_items_v16_83(list(self.pools.get("kitchen_counter", []))))
            if dedicated:
                return dedicated
            return kitchen_counter_candidates_v16_58(unique_asset_items_v16_83(list(self.pools.get("cabinet", []))))
        if pool_key == "kitchen_upper_cabinet":
            return [
                item
                for item in unique_asset_items_v16_83(list(self.pools.get("kitchen_upper_cabinet", [])) + list(self.pools.get("cabinet", [])))
                if slot_fit_wall_flush_source_candidate_ok_v16_59(item, "kitchen_upper_cabinet", "cabinet")
            ]
        if pool_key == "table_lamp":
            filtered = []
            for item in unique_asset_items_v16_83(list(self.pools.get("table_lamp", [])) + list(self.pools.get("lamp", []))):
                if is_table_lamp_asset_v16_16(item):
                    filtered.append(item)
            return filtered
        return super().pool(pool_key)

    def candidates(self, pool_key: str, output_role: str) -> list[dict[str, Any]]:
        # Do not call base.candidates here: it rotates and truncates the pool before
        # this version's semantic/material gates get a chance to inspect every item.
        full_pool = unique_asset_items_v16_83(list(self.pool(pool_key)))
        items = supplement_fit_sensitive_compact_candidates_v16_78(full_pool, full_pool, output_role)
        if pool_key == "media_console":
            filtered = media_console_candidates_v16_58(items)
        else:
            filtered = [item for item in items if strict_role_category_ok(item, output_role)]
        if filtered:
            items = filtered
        elif output_role in STRICT_EMPTY_CANDIDATE_BLOCK_ROLES_V16_15:
            self.semantic_warnings.append({"kind": "strict_asset_filter_empty", "role": output_role, "pool_key": pool_key, "candidate_count": len(items)})
            items = []
        semantic_candidate_count = len(items)
        rejected_reasons: Counter[str] = Counter()
        admitted: list[dict[str, Any]] = []
        for item in items:
            reasons = list(asset_admission_reasons_v17(item, pool_key, output_role))
            if BLENDER_SAFE_ASSET_FILTER_ENABLED and not entity_is_procedural_or_placeholder_v16_15(item) and not asset_is_blender_safe_v16_13b(item):
                reasons.append("blender_safe_filter")
            reasons = list(dict.fromkeys(reasons))
            if reasons:
                for reason in reasons:
                    rejected_reasons[reason] += 1
                continue
            admitted.append(item)
        items = unique_asset_items_v16_83(admitted)
        preferred_id = self._room_conditioned_preferred_asset_id
        preferred_ids: set[str] = set()
        if preferred_id:
            preferred_ids.add(str(preferred_id))
        suite_key = "dining_chair" if output_role in {"dining_chair", "real_dining_chair"} else ""
        if suite_key and self._asset_suite_preferred_ids_v16_101.get(suite_key):
            preferred_ids.add(self._asset_suite_preferred_ids_v16_101[suite_key])
        seed_material = f"{SEED + self.scene_index}|{pool_key}|{output_role}|{self._asset_selection_call_index_v16_101}"
        selection_seed = int(hashlib.sha256(seed_material.encode("utf-8")).hexdigest()[:16], 16)
        self._asset_selection_call_index_v16_101 += 1
        ordered = seeded_weighted_asset_order_v16_101(
            items,
            seed=selection_seed,
            output_role=output_role,
            local_use_counts=self._asset_use_counts_v16_101,
            preferred_ids=preferred_ids,
        )
        if preferred_id:
            ordered = [item for item in ordered if str(item.get("asset_id") or "") == str(preferred_id)] + [
                item for item in ordered if str(item.get("asset_id") or "") != str(preferred_id)
            ]
        elif suite_key and self._asset_suite_preferred_ids_v16_101.get(suite_key):
            suite_id = self._asset_suite_preferred_ids_v16_101[suite_key]
            ordered = [item for item in ordered if str(item.get("asset_id") or "") == suite_id] + [
                item for item in ordered if str(item.get("asset_id") or "") != suite_id
            ]
        role_cfg = base.mod.ROLE_CFG.get(output_role) or base.mod.ROLE_CFG.get(pool_key) or {}
        candidate_limit = max(1, int(role_cfg.get("limit", len(ordered) or 1)))
        final_items = ordered[:candidate_limit]
        stat = {
            "scene_index": self.scene_index,
            "pool_key": pool_key,
            "output_role": output_role,
            "candidate_call_index": self._asset_selection_call_index_v16_101 - 1,
            "raw_pool_count": len(full_pool),
            "semantic_candidate_count": semantic_candidate_count,
            "material_admitted_count": len(items),
            "final_candidate_count": len(final_items),
            "configured_limit": candidate_limit,
            "rejected_reason_counts": dict(sorted(rejected_reasons.items())),
            "ordered_asset_ids": [str(item.get("asset_id") or "") for item in final_items],
        }
        self._asset_selection_pool_stats_v16_101.append(stat)
        if not final_items:
            shortage = {
                "pool_key": pool_key,
                "output_role": output_role,
                "raw_pool_count": len(full_pool),
                "compatible_candidate_count": 0,
                "rejected_reason_counts": dict(sorted(rejected_reasons.items())),
                "reason": "no_compatible_real_asset_candidate",
            }
            self._asset_selection_shortages_v16_101.append(shortage)
        elif len(final_items) == 1:
            self._asset_selection_shortages_v16_101.append({
                "pool_key": pool_key,
                "output_role": output_role,
                "raw_pool_count": len(full_pool),
                "compatible_candidate_count": 1,
                "reason": "single_compatible_candidate_shortage",
            })
        self._flush_asset_selection_checkpoint_v16_101()
        return final_items

    def resolve_room_conditioned_asset_v16_24(
        self,
        conditioned: dict[str, Any] | None,
        pool_key: str | None,
        output_role: str,
    ) -> dict[str, Any] | None:
        if not isinstance(conditioned, dict):
            return None
        if conditioned.get("canonical_path") and not conditioned.get("requires_pool_resolution"):
            return conditioned if asset_candidate_admitted_v17(conditioned, pool_key, output_role) else None
        target_id = str(conditioned.get("asset_id") or "")
        if not target_id:
            return None
        search_keys: list[str] = []
        for key in (pool_key, output_role, str(conditioned.get("role") or "")):
            if key and key not in search_keys:
                search_keys.append(str(key))
        for key in search_keys:
            for item in self.pool(key):
                if str(item.get("asset_id") or "") == target_id:
                    merged = merge_room_conditioned_pool_asset_v16_24(item, conditioned)
                    return merged if asset_candidate_admitted_v17(merged, pool_key, output_role) else None
        found = self.find_certified_asset(target_id)
        if found:
            item, _pool_key = found
            merged = merge_room_conditioned_pool_asset_v16_24(item, conditioned)
            return merged if asset_candidate_admitted_v17(merged, pool_key, output_role) else None
        return None

    def annotate_room_conditioned_record_v16_24(
        self,
        rec: dict[str, Any] | None,
        conditioned: dict[str, Any] | None,
    ) -> dict[str, Any] | None:
        if not rec or not isinstance(conditioned, dict):
            return rec
        item = rec.get("item")
        if not isinstance(item, dict):
            return rec
        if str(item.get("asset_id") or "") != str(conditioned.get("asset_id") or ""):
            return rec
        merged = merge_room_conditioned_pool_asset_v16_24(item, conditioned)
        item.update(merged)
        item["real_asset_binding"] = "v16_24_certified_contract_trace"
        return rec

    def door_zone_overlap_area(self, room_id: str, box: list[float]) -> float:
        return sum(base.box_area(base.intersection(box, zone)) for zone in self._door_zones.get(room_id, []))

    def open_connection_zone_overlap_area(self, room_id: str, box: list[float]) -> float:
        return sum(base.box_area(base.intersection(box, zone)) for zone in self._open_connection_zones.get(room_id, []))

    def box_hits_door_zone(self, room_id: str, box: list[float], role: str) -> bool:
        if role in FLOOR_DECOR_ROLES or role in {"book", "cup", "vase"}:
            return False
        area = self.door_zone_overlap_area(room_id, box)
        threshold = 0.012 if role in STRICT_DOOR_ROLES else 0.03
        return area > threshold

    def box_hits_open_connection_zone(self, room_id: str, box: list[float], role: str) -> bool:
        if role in FLOOR_DECOR_ROLES or role in {"book", "cup", "vase"}:
            return False
        return self.open_connection_zone_overlap_area(room_id, box) > 0.03

    def compact_guest_desk_open_connection_safe_v16_88(self, room_id: str, box: list[float], output_role: str, slot_id: str) -> bool:
        if output_role != "desk" or not str(slot_id).endswith("_desk"):
            return False
        if self.open_connection_zone_overlap_area(room_id, box) <= 0.03:
            return True
        return not box_blocks_actual_open_connection_segment_v16_88(self.plan, room_id, box)

    def desk_chair_open_connection_safe_v16_88(self, room_id: str, box: list[float], output_role: str, slot_id: str | None = None) -> bool:
        if output_role not in {"dining_chair", "desk_chair"} or not str(slot_id or "").endswith("_desk_chair"):
            return False
        if self.open_connection_zone_overlap_area(room_id, box) <= 0.03:
            return True
        return not box_blocks_actual_open_connection_segment_v16_88(self.plan, room_id, box)

    def wall_flush_slot_collision_ok_v16_88(
        self,
        room_id: str,
        box: list[float],
        output_role: str,
        slot_id: str,
        supported_by: str | None = None,
    ) -> tuple[bool, str | None]:
        if output_role not in FLOOR_DECOR_ROLES and self.box_hits_door_zone(room_id, box, output_role):
            return False, "door_keepout"
        if output_role not in FLOOR_DECOR_ROLES and self.box_hits_open_connection_zone(room_id, box, output_role):
            if not self.compact_guest_desk_open_connection_safe_v16_88(room_id, box, output_role, slot_id):
                return False, "open_connection_keepout"
        if output_role in FLOOR_DECOR_ROLES:
            return True, None
        for other in self.occupied[room_id]:
            if other.get("role") in FLOOR_DECOR_ROLES:
                continue
            if supported_by and other["entity_id"] == supported_by:
                continue
            other_kind = other["item"].get("procedural_kind") or other["item"].get("replaces_procedural_kind")
            if output_role == "range_hood" and (other_kind in {"kitchen_counter", "cooktop"} or other.get("role") == "oven"):
                continue
            if room_id == "kitchen":
                kitchen_vertical_stack = {"kitchen_counter", "kitchen_upper_cabinet", "kitchen_sink", "cooktop", "range_hood"}
                if other_kind in kitchen_vertical_stack and output_role in {"cabinet", "sink", "oven", "range_hood"}:
                    continue
            pair = (output_role, other["role"])
            if pair in base.SUPPORT_OVERLAP_ROLES or (pair[1], pair[0]) in base.SUPPORT_OVERLAP_ROLES:
                if supported_by and other["entity_id"] == supported_by:
                    continue
            inter = base.intersection(box, other["box"])
            if base.overlap_ratio(box, other["box"]) > 0.08 and base.box_area(inter) > 0.025:
                return False, "occupied_collision"
        return True, None

    def nearest_wall_distance(self, room_id: str, box: list[float]) -> float:
        rb = b(base.room_by_id(self.plan, room_id))
        return min(abs(box[0] - rb[0]), abs(box[2] - rb[2]), abs(box[1] - rb[1]), abs(box[3] - rb[3]))

    def constraint_first_slot_for_candidate(self, room_id: str, output_role: str, preferred: list[tuple[float, float]]) -> dict[str, Any] | None:
        slots = [slot for slot in self.furniture_layout_slots if str(slot.get("room_id")) == str(room_id) and str(slot.get("role")) == str(output_role)]
        if not slots:
            return None
        if not preferred:
            return slots[0]
        px, py = preferred[0]
        return min(slots, key=lambda slot: distance_xy((float(slot.get("center_xy_m", [px, py])[0]), float(slot.get("center_xy_m", [px, py])[1])), (px, py)))

    def candidate_score(self, room_id: str, output_role: str, box: list[float], center: tuple[float, float], preferred: list[tuple[float, float]], item: dict[str, Any] | None = None, yaw: float = 0.0) -> float:
        door_penalty = self.door_zone_overlap_area(room_id, box) * 240.0
        open_connection_penalty = self.open_connection_zone_overlap_area(room_id, box) * 240.0
        if preferred:
            pref_penalty = min((center[0] - px) ** 2 + (center[1] - py) ** 2 for px, py in preferred) ** 0.5
        else:
            pref_penalty = 0.0
        wall_penalty = 0.0
        if output_role in WALL_ANCHORED_ROLES:
            # Wall-mounted/against-wall furniture must stay close to a real wall;
            # this prevents the "floating TV cabinet / sofa" failure seen in V5.
            wall_penalty = self.nearest_wall_distance(room_id, box) * 8.0
        score = door_penalty + open_connection_penalty + wall_penalty + pref_penalty * 0.45
        if USE_CONSTRAINT_FIRST_LAYOUT and item is not None:
            slot = self.constraint_first_slot_for_candidate(room_id, output_role, preferred)
            room = base.room_by_id(self.plan, room_id)
            loss = score_constraint_first_pose(
                role=output_role,
                room=room,
                item=item,
                slot=slot,
                placed_entities=list(self.entities),
                center=center,
                yaw=yaw,
            )
            score += float(loss["selection_weighted_total"])
        return score

    def sorted_centers(self, room_id: str, output_role: str, item: dict[str, Any], yaw: float, preferred: list[tuple[float, float]], clearance: float) -> list[tuple[float, float]]:
        room = base.room_by_id(self.plan, room_id)
        centers = candidate_centers_v8(room, item, yaw, preferred, self.rng)
        scored: list[tuple[float, tuple[float, float]]] = []
        for center in centers:
            box = base.box_from(center, item, yaw, clearance=clearance)
            scored.append((self.candidate_score(room_id, output_role, box, center, preferred, item=item, yaw=yaw), center))
        scored.sort(key=lambda x: x[0])
        return [center for _, center in scored]

    def record_constraint_first_decision(self, output_role: str, room_id: str, item: dict[str, Any], yaw: float, center: tuple[float, float], preferred: list[tuple[float, float]], pool_key: str) -> None:
        if not USE_CONSTRAINT_FIRST_LAYOUT or len(self.constraint_first_decisions) >= 240:
            return
        slot = self.constraint_first_slot_for_candidate(room_id, output_role, preferred)
        score = score_constraint_first_pose(
            role=output_role,
            room=base.room_by_id(self.plan, room_id),
            item=item,
            slot=slot,
            placed_entities=list(self.entities),
            center=center,
            yaw=yaw,
        )
        self.constraint_first_decisions.append({
            "stage": "search_and_optimization",
            "role": output_role,
            "room_id": room_id,
            "pool_key": pool_key,
            "slot_id": (slot or {}).get("slot_id"),
            "selected_center_xy_m": [round(float(center[0]), 4), round(float(center[1]), 4)],
            "selected_yaw_deg": round(normalize_yaw_deg(float(yaw)), 4),
            "selection_weighted_total": score.get("selection_weighted_total"),
            "component_totals": score.get("component_totals"),
        })

    def collision_free(self, room_id: str, box: list[float], output_role: str, supported_by: str | None = None, slot_id: str | None = None) -> bool:
        if output_role not in FLOOR_DECOR_ROLES and self.box_hits_door_zone(room_id, box, output_role):
            return False
        if output_role not in FLOOR_DECOR_ROLES and self.box_hits_open_connection_zone(room_id, box, output_role):
            if not self.desk_chair_open_connection_safe_v16_88(room_id, box, output_role, slot_id):
                return False
        if output_role in FLOOR_DECOR_ROLES:
            return True
        for other in self.occupied[room_id]:
            if other.get("role") in FLOOR_DECOR_ROLES:
                continue
            if supported_by and other["entity_id"] == supported_by:
                continue
            other_kind = other["item"].get("procedural_kind") or other["item"].get("replaces_procedural_kind")
            if output_role == "range_hood" and (other_kind in {"kitchen_counter", "cooktop"} or other.get("role") == "oven"):
                continue
            if room_id == "kitchen":
                kitchen_vertical_stack = {"kitchen_counter", "kitchen_upper_cabinet", "kitchen_sink", "cooktop", "range_hood"}
                if other_kind in kitchen_vertical_stack and output_role in {"cabinet", "sink", "oven", "range_hood"}:
                    continue
            pair = (output_role, other["role"])
            if pair in base.SUPPORT_OVERLAP_ROLES or (pair[1], pair[0]) in base.SUPPORT_OVERLAP_ROLES:
                if supported_by and other["entity_id"] == supported_by:
                    continue
            inter = base.intersection(box, other["box"])
            if base.overlap_ratio(box, other["box"]) > 0.08 and base.box_area(inter) > 0.025:
                return False
        return True

    def remove_entity_v16_11(self, entity_id: str, room_id: str | None = None) -> None:
        self.entities = [ent for ent in self.entities if str(ent.get("entity_id")) != str(entity_id)]
        room_ids = [room_id] if room_id else list(self.occupied.keys())
        for rid in room_ids:
            self.occupied[rid] = [rec for rec in self.occupied.get(rid, []) if str(rec.get("entity_id")) != str(entity_id)]

    def collision_free_excluding_v16_11(self, room_id: str, box: list[float], output_role: str, entity_id: str) -> bool:
        if output_role not in FLOOR_DECOR_ROLES and self.box_hits_door_zone(room_id, box, output_role):
            return False
        if output_role not in FLOOR_DECOR_ROLES and self.box_hits_open_connection_zone(room_id, box, output_role):
            return False
        if output_role in FLOOR_DECOR_ROLES:
            return True
        for other in self.occupied.get(room_id, []):
            if str(other.get("entity_id")) == str(entity_id):
                continue
            if str(other.get("item", {}).get("supported_by_entity_id", "")) == str(entity_id):
                continue
            if other.get("role") in FLOOR_DECOR_ROLES:
                continue
            inter = base.intersection(box, other["box"])
            if base.overlap_ratio(box, other["box"]) > 0.08 and base.box_area(inter) > 0.025:
                return False
        return True

    def wall_snap_centers_v16_11(self, room: dict[str, Any], item: dict[str, Any], yaw: float, side: str) -> list[tuple[float, float]]:
        x0, y0, x1, y1 = b(room)
        cx, cy = c(room)
        w, d = base.dims_xy(item, yaw)
        old = entity_center_xy(item) or (cx, cy)
        wall_gap = 0.035
        centers: list[tuple[float, float]] = []
        if side in {"N", "S"}:
            y = y1 - d / 2.0 - wall_gap if side == "N" else y0 + d / 2.0 + wall_gap
            xs = [old[0], cx, old[0] - 0.25, old[0] + 0.25, x0 + w / 2.0 + wall_gap, x1 - w / 2.0 - wall_gap]
            for x in xs:
                centers.append((min(max(x, x0 + w / 2.0 + wall_gap), x1 - w / 2.0 - wall_gap), y))
        elif side in {"E", "W"}:
            x = x1 - w / 2.0 - wall_gap if side == "E" else x0 + w / 2.0 + wall_gap
            ys = [old[1], cy, old[1] - 0.25, old[1] + 0.25, y0 + d / 2.0 + wall_gap, y1 - d / 2.0 - wall_gap]
            for y in ys:
                centers.append((x, min(max(y, y0 + d / 2.0 + wall_gap), y1 - d / 2.0 - wall_gap)))
        unique: list[tuple[float, float]] = []
        for center in centers:
            rounded = (round(center[0], 3), round(center[1], 3))
            if rounded not in unique:
                unique.append(rounded)
        return unique

    def repair_wall_anchor_entity_v16_11(self, room_id: str, rec: dict[str, Any]) -> bool:
        role = str(rec.get("role", ""))
        item = rec.get("item") or {}
        side = str(item.get("wall_anchor") or item.get("placement_side") or "")
        if role not in {"wardrobe", "desk", "cabinet"} or side not in {"N", "S", "E", "W"}:
            return False
        if self.nearest_wall_distance(room_id, rec["box"]) <= 0.18:
            return False
        room = base.room_by_id(self.plan, room_id)
        yaw = float(item.get("yaw_deg", 0.0))
        best: tuple[float, list[float], tuple[float, float]] | None = None
        for center in self.wall_snap_centers_v16_11(room, item, yaw, side):
            box = base.box_from(center, item, yaw, clearance=0.025)
            if not box_inside_room(room, box, tol=0.02):
                continue
            if not self.collision_free_excluding_v16_11(room_id, box, role, str(rec.get("entity_id"))):
                continue
            dist = self.nearest_wall_distance(room_id, box)
            if best is None or dist < best[0]:
                best = (dist, box, center)
        if best is None or best[0] > 0.18:
            return False
        _, box, center = best
        item["center_xy_m"] = [round(center[0], 3), round(center[1], 3)]
        item["roomwise_repair_v16_11"] = "wall_anchor_snap_to_room_boundary"
        rec["box"] = box
        for ent in self.entities:
            if str(ent.get("entity_id")) == str(rec.get("entity_id")):
                ent["center_xy_m"] = item["center_xy_m"]
                ent["roomwise_repair_v16_11"] = item["roomwise_repair_v16_11"]
        self.roomwise_repairs_v16_11 = getattr(self, "roomwise_repairs_v16_11", [])
        self.roomwise_repairs_v16_11.append({
            "kind": "wall_anchor_snap_to_room_boundary",
            "room_id": room_id,
            "entity_id": rec.get("entity_id"),
            "role": role,
            "side": side,
            "new_center_xy_m": item["center_xy_m"],
            "nearest_wall_distance_m": round(best[0], 3),
        })
        return True

    def dining_chair_rear_clearance_valid_v16_11(self, room_id: str, rec: dict[str, Any]) -> bool:
        side = str((rec.get("item") or {}).get("placement_side") or "")
        if side not in {"N", "S", "E", "W"}:
            return True
        required = float((rec.get("item") or {}).get("rear_clearance_required_m", 0.45))
        clear = chair_rear_clearance_box(rec["box"], side, required)
        room = base.room_by_id(self.plan, room_id)
        return box_inside_room(room, clear, tol=0.02)

    def repair_roomwise_layout_v16_11(self) -> list[dict[str, Any]]:
        self.roomwise_repairs_v16_11 = getattr(self, "roomwise_repairs_v16_11", [])
        for room_id, items in list(self.occupied.items()):
            for rec in list(items):
                repaired = self.repair_wall_anchor_entity_v16_11(room_id, rec)
                role = str(rec.get("role", ""))
                item = rec.get("item") or {}
                relation = str(item.get("layout_relation") or item.get("layout_slot_id") or item.get("procedural_kind") or "")
                if not repaired and role == "cabinet" and room_id in {"master", "guest"} and "bookcase" in relation and self.nearest_wall_distance(room_id, rec["box"]) > 0.18:
                    self.remove_entity_v16_11(str(rec.get("entity_id")), room_id)
                    self.roomwise_repairs_v16_11.append({
                        "kind": "remove_optional_bedroom_bookcase_not_wall_backed",
                        "room_id": room_id,
                        "entity_id": rec.get("entity_id"),
                        "nearest_wall_distance_m": round(self.nearest_wall_distance(room_id, rec["box"]), 3),
                    })
        dining = list(self.occupied.get("dining", []))
        chairs = [rec for rec in dining if rec.get("role") == "dining_chair"]
        removable = [rec for rec in chairs if not self.dining_chair_rear_clearance_valid_v16_11("dining", rec)]
        removed = 0
        for rec in removable:
            if len(chairs) - removed <= 2:
                break
            self.remove_entity_v16_11(str(rec.get("entity_id")), "dining")
            removed += 1
            self.roomwise_repairs_v16_11.append({
                "kind": "remove_dining_chair_without_rear_clearance",
                "room_id": "dining",
                "entity_id": rec.get("entity_id"),
                "side": (rec.get("item") or {}).get("placement_side"),
            })
        return self.roomwise_repairs_v16_11

    def room_records_v16_14(self, room_id: str) -> list[dict[str, Any]]:
        return [rec for rec in self.occupied.get(room_id, []) if str((rec.get("item") or {}).get("room_id", room_id)) == room_id]

    def sync_wall_flush_slots_v16_14(self) -> list[dict[str, Any]]:
        """Treat real-asset wall projection as the authoritative roomwise slot pose."""
        repairs: list[dict[str, Any]] = []
        for room_id, items in list(self.occupied.items()):
            for rec in list(items):
                role = str(rec.get("role", ""))
                item = rec.get("item") or {}
                slot_id = str(item.get("layout_slot_id") or "")
                projection = item.get("wall_flush_projection") or {}
                if role not in WALL_ANCHORED_ROLES or not slot_id or not projection:
                    continue
                slot = self.slot_by_id.get(slot_id)
                projected = projection.get("projected_center_xy_m") or item.get("center_xy_m")
                if not slot or not projected or len(projected) < 2:
                    continue
                old_center = slot.get("center_xy_m") or [0.0, 0.0]
                new_center = [round(float(projected[0]), 3), round(float(projected[1]), 3)]
                old_yaw = float(slot.get("yaw_deg", item.get("contract_yaw_deg", item.get("yaw_deg", 0.0))))
                new_yaw = round(float(item.get("contract_yaw_deg", item.get("yaw_deg", old_yaw))), 3)
                center_delta = distance_xy((float(old_center[0]), float(old_center[1])), (new_center[0], new_center[1]))
                yaw_delta = abs(((new_yaw - old_yaw + 180.0) % 360.0) - 180.0)
                if center_delta < 0.005 and yaw_delta < 0.5:
                    continue
                slot["center_xy_m"] = new_center
                slot["yaw_deg"] = new_yaw
                slot["roomwise_repair_v16_14"] = "sync_wall_flush_slot_to_real_asset_pose"
                slot["wall_flush_projection_synchronized"] = True
                repairs.append({
                    "kind": "sync_wall_flush_slot_to_real_asset_pose",
                    "room_id": room_id,
                    "entity_id": rec.get("entity_id"),
                    "slot_id": slot_id,
                    "role": role,
                    "old_center_xy_m": [round(float(old_center[0]), 3), round(float(old_center[1]), 3)],
                    "new_center_xy_m": new_center,
                    "old_yaw_deg": round(old_yaw, 3),
                    "new_yaw_deg": new_yaw,
                })
        return repairs

    def place_compact_bedside_table_v16_14(self, room_id: str, bed: dict[str, Any]) -> dict[str, Any] | None:
        bed_side = str((bed.get("item") or {}).get("wall_anchor") or "")
        if bed_side not in {"N", "S", "E", "W"}:
            return None
        room = base.room_by_id(self.plan, room_id)
        if not room:
            return None
        x0, y0, x1, y1 = b(room)
        bed_box = self.entity_visual_box(bed, clearance=0.0)
        table_dims = (0.34, 0.30, 0.48)
        yaw = SIDE_YAW.get(bed_side, 0.0)
        item = self.procedural_item("compact_bedside_table", table_dims)
        w, d = base.dims_xy(item, yaw)
        gap = 0.045
        centers: list[tuple[str, tuple[float, float]]] = []
        if bed_side == "N":
            cy = y1 - d / 2.0 - WALL_BACK_VISUAL_GAP_M
            centers = [
                ("E", (bed_box[2] + gap + w / 2.0, cy)),
                ("W", (bed_box[0] - gap - w / 2.0, cy)),
            ]
        elif bed_side == "S":
            cy = y0 + d / 2.0 + WALL_BACK_VISUAL_GAP_M
            centers = [
                ("E", (bed_box[2] + gap + w / 2.0, cy)),
                ("W", (bed_box[0] - gap - w / 2.0, cy)),
            ]
        elif bed_side == "E":
            cx = x1 - w / 2.0 - WALL_BACK_VISUAL_GAP_M
            centers = [
                ("N", (cx, bed_box[3] + gap + d / 2.0)),
                ("S", (cx, bed_box[1] - gap - d / 2.0)),
            ]
        elif bed_side == "W":
            cx = x0 + w / 2.0 + WALL_BACK_VISUAL_GAP_M
            centers = [
                ("N", (cx, bed_box[3] + gap + d / 2.0)),
                ("S", (cx, bed_box[1] - gap - d / 2.0)),
            ]
        start_missing = len(self.missing)
        for table_side, center in centers:
            visual_box = base.box_from(center, item, yaw, clearance=0.0)
            if not box_inside_room(room, visual_box, tol=0.02):
                continue
            rec = self.place_procedural(
                "side_table",
                room_id,
                "compact_bedside_table",
                center,
                table_dims,
                yaw=yaw,
                suffix="v16_14_compact_nightstand",
                clearance=0.003,
            )
            if rec:
                rec["item"].update({
                    "contract_yaw_deg": float(yaw),
                    "placement_side": table_side,
                    "wall_anchor": bed_side,
                    "front_target_entity_id": bed.get("entity_id"),
                    "layout_relation": "v16_14_compact_nightstand_flush_with_bed_head_wall",
                    "roomwise_repair_v16_14": "add_missing_master_bedside_table",
                })
                del self.missing[start_missing:]
                return rec
        del self.missing[start_missing:]
        return None

    def ensure_master_bedside_minimum_v16_14(self) -> list[dict[str, Any]]:
        repairs: list[dict[str, Any]] = []
        room_id = "master"
        records = self.room_records_v16_14(room_id)
        bed = next((rec for rec in records if rec.get("role") == "bed"), None)
        if not bed:
            return repairs
        side_tables = [rec for rec in records if rec.get("role") == "side_table"]
        if not side_tables:
            table = self.place_compact_bedside_table_v16_14(room_id, bed)
            if table:
                side_tables = [table]
                repairs.append({
                    "kind": "add_missing_master_bedside_table",
                    "room_id": room_id,
                    "entity_id": table.get("entity_id"),
                    "target_entity_id": bed.get("entity_id"),
                })
        has_lamp = any(rec.get("role") == "lamp" for rec in self.room_records_v16_14(room_id))
        if not has_lamp and side_tables:
            start_missing = len(self.missing)
            lamp = self.place_procedural_on_support(
                "lamp",
                room_id,
                side_tables[0],
                "bedside_lamp",
                suffix="v16_14_compact_bedside_lamp",
                dims=(0.14, 0.14, 0.34),
                clearance=0.0,
            )
            if lamp:
                lamp["item"]["roomwise_repair_v16_14"] = "add_missing_master_bedside_lamp"
                repairs.append({
                    "kind": "add_missing_master_bedside_lamp",
                    "room_id": room_id,
                    "entity_id": lamp.get("entity_id"),
                    "support_entity_id": side_tables[0].get("entity_id"),
                })
            del self.missing[start_missing:]
        return repairs

    def repair_roomwise_layout_v16_14(self) -> list[dict[str, Any]]:
        self.roomwise_repairs_v16_14 = getattr(self, "roomwise_repairs_v16_14", [])
        if not USE_ROOMWISE_STRONG_OPT:
            return self.roomwise_repairs_v16_14
        self.roomwise_repairs_v16_14.extend(self.sync_wall_flush_slots_v16_14())
        self.roomwise_repairs_v16_14.extend(self.ensure_master_bedside_minimum_v16_14())
        return self.roomwise_repairs_v16_14

    def _place_once(self, output_role: str, room_id: str, yaw: float, preferred: list[tuple[float, float]], *, pool_key: str | None = None, suffix: str | None = None, base_z: float = 0.0, supported_by: str | None = None, clearance: float = 0.09, allow_fallback: bool = False) -> dict[str, Any] | None:
        pkey = pool_key or output_role
        candidates = self.candidates(pkey, output_role)
        if not candidates:
            self.missing.append(f"no_pool:{pkey}->{output_role}")
            return None
        first_fit = None
        room = base.room_by_id(self.plan, room_id)
        for item in candidates:
            try:
                repaired = apply_asset_orientation_overlay(base.mod.repair_runtime(dict(item)), output_role, self.asset_orientation_overlay)
            except Exception as exc:
                self._record_asset_candidate_attempt_v16_101(
                    item=item,
                    output_role=output_role,
                    pool_key=pkey,
                    stage="runtime_prepare",
                    reason=f"{type(exc).__name__}:{exc}",
                )
                continue
            item_yaw = asset_yaw_for_role_contract_yaw(repaired, yaw, output_role)
            centers = self.sorted_centers(room_id, output_role, repaired, item_yaw, preferred, clearance)
            candidate_rejected = False
            for center in centers:
                box = base.box_from(center, repaired, item_yaw, clearance=clearance)
                if self.collision_free(room_id, box, output_role, supported_by=supported_by):
                    self.record_constraint_first_decision(output_role, room_id, repaired, item_yaw, center, preferred, pkey)
                    try:
                        rec = self.add_entity(repaired, room_id, output_role, center, item_yaw, suffix=suffix, base_z=base_z, supported_by=supported_by, placement_box=box, pool_key=pkey)
                    except ValueError as exc:
                        if not str(exc).startswith("asset_admission_rejected:"):
                            raise
                        self._record_asset_candidate_attempt_v16_101(
                            item=repaired,
                            output_role=output_role,
                            pool_key=pkey,
                            stage="add_entity",
                            reason=str(exc),
                        )
                        candidate_rejected = True
                        break
                    rec["item"]["contract_yaw_deg"] = float(yaw)
                    if not rec["item"].get("procedural_kind"):
                        rec["item"]["real_asset_binding"] = "v16_2_pool_candidate"
                        rec["item"]["world_front_vector_xy"] = [round(v, 4) for v in world_front_vector_for_asset(rec["item"], item_yaw)]
                    return rec
            if candidate_rejected:
                continue
            if first_fit is None and preferred:
                c0 = base.clamp_center(room, repaired, item_yaw, preferred[0], margin=0.18)
                if c0 is not None:
                    first_fit = (repaired, item_yaw, c0, base.box_from(c0, repaired, item_yaw, clearance=clearance))
        if allow_fallback and first_fit is not None:
            item, item_yaw, c0, box = first_fit
            if self.collision_free(room_id, box, output_role, supported_by=supported_by):
                self.placement_warnings.append({"kind": "collision_fallback", "room_id": room_id, "role": output_role, "asset_id": item["asset_id"]})
                self.record_constraint_first_decision(output_role, room_id, item, item_yaw, c0, preferred, pkey)
                try:
                    rec = self.add_entity(item, room_id, output_role, c0, item_yaw, suffix=suffix, base_z=base_z, supported_by=supported_by, placement_box=box, pool_key=pkey)
                except ValueError as exc:
                    if not str(exc).startswith("asset_admission_rejected:"):
                        raise
                    self._record_asset_candidate_attempt_v16_101(
                        item=item,
                        output_role=output_role,
                        pool_key=pkey,
                        stage="fallback_add_entity",
                        reason=str(exc),
                    )
                    return None
                rec["item"]["contract_yaw_deg"] = float(yaw)
                if not rec["item"].get("procedural_kind"):
                    rec["item"]["real_asset_binding"] = "v16_2_pool_candidate_fallback"
                    rec["item"]["world_front_vector_xy"] = [round(v, 4) for v in world_front_vector_for_asset(rec["item"], item_yaw)]
                return rec
        self.missing.append(f"cannot_place:{room_id}:{output_role}")
        return None

    def place(self, output_role: str, room_id: str, yaw: float, preferred: list[tuple[float, float]], *, pool_key: str | None = None, suffix: str | None = None, base_z: float = 0.0, supported_by: str | None = None, clearance: float = 0.09, allow_fallback: bool = False) -> dict[str, Any] | None:
        start_missing = len(self.missing)
        start_warnings = len(self.placement_warnings)
        rec = self._place_once(output_role, room_id, yaw, preferred, pool_key=pool_key, suffix=suffix, base_z=base_z, supported_by=supported_by, clearance=clearance, allow_fallback=False)
        if rec is not None:
            del self.missing[start_missing:]
            del self.placement_warnings[start_warnings:]
            return rec
        # Second semantic pass: keep the same hand-authored anchors, but reduce padding for
        # tight bathrooms/guest rooms. This restores completeness without whole-room random scatter.
        if output_role not in FLOOR_DECOR_ROLES and supported_by is None and clearance > 0.035:
            rec = self._place_once(output_role, room_id, yaw, preferred, pool_key=pool_key, suffix=suffix, base_z=base_z, supported_by=supported_by, clearance=max(0.025, clearance * 0.42), allow_fallback=False)
            if rec is not None:
                del self.missing[start_missing:]
                del self.placement_warnings[start_warnings:]
                return rec
        if allow_fallback and output_role in FLOOR_DECOR_ROLES:
            rec = self._place_once(output_role, room_id, yaw, preferred, pool_key=pool_key, suffix=suffix, base_z=base_z, supported_by=supported_by, clearance=max(0.025, clearance * 0.35), allow_fallback=True)
            if rec is not None:
                del self.missing[start_missing:]
                del self.placement_warnings[start_warnings:]
                return rec
        del self.missing[start_missing:]
        del self.placement_warnings[start_warnings:]
        self.missing.append(f"cannot_place:{room_id}:{output_role}")
        return None

    def optional_place(self, *args, **kwargs):
        missing_len = len(self.missing)
        warnings_len = len(self.placement_warnings)
        kwargs.setdefault("allow_fallback", False)
        rec = self.place(*args, **kwargs)
        if rec is None:
            del self.missing[missing_len:]
            del self.placement_warnings[warnings_len:]
        return rec

    def annotate_slot_entity(self, rec: dict[str, Any] | None, slot: dict[str, Any]) -> dict[str, Any] | None:
        if rec is None:
            return None
        rec["item"]["layout_slot_id"] = slot.get("slot_id")
        rec["item"]["layout_authority"] = slot.get("layout_authority", "metric_layout_contract_v14")
        rec["item"]["semantic_group"] = slot.get("semantic_group")
        if slot.get("wall_anchor"):
            rec["item"]["wall_anchor"] = slot.get("wall_anchor")
        if slot.get("face_target_slot_id"):
            rec["item"]["face_target_slot_id"] = slot.get("face_target_slot_id")
        if slot.get("relation"):
            rec["item"]["layout_relation"] = slot.get("relation")
        if slot.get("media_anchor_selection_v16_15"):
            rec["item"]["media_anchor_selection_v16_15"] = slot.get("media_anchor_selection_v16_15")
        if slot.get("front_clearance_box_xy_m"):
            rec["item"]["front_clearance_box_xy_m"] = slot.get("front_clearance_box_xy_m")
        if slot.get("front_clearance_required_m") is not None:
            rec["item"]["front_clearance_required_m"] = slot.get("front_clearance_required_m")
        return rec

    def place_slot(self, slot_id: str, *, role: str | None = None, pool_key: str | None = None, suffix: str | None = None, clearance: float = 0.08, optional: bool = False) -> dict[str, Any] | None:
        slot = self.slot_by_id.get(slot_id)
        if not slot:
            if not optional:
                self.missing.append(f"missing_layout_slot:{slot_id}")
            return None
        output_role = role or str(slot["role"])
        pkey = pool_key or slot.get("pool_key") or output_role
        center = tuple(float(v) for v in slot["center_xy_m"])
        yaw = float(slot.get("yaw_deg", 0.0))
        rec = self.optional_place(output_role, str(slot["room_id"]), yaw, [center], pool_key=pkey, suffix=suffix or slot_id, clearance=clearance) if optional else self.place(output_role, str(slot["room_id"]), yaw, [center], pool_key=pkey, suffix=suffix or slot_id, clearance=clearance)
        return self.annotate_slot_entity(rec, slot)

    def place_wall_flush_procedural_slot(
        self,
        slot_id: str,
        *,
        role: str,
        kind: str,
        dims: tuple[float, float, float],
        suffix: str | None = None,
        base_z: float = 0.0,
        clearance: float = 0.03,
    ) -> dict[str, Any] | None:
        if strict_visible_procedural_block_enabled_v16_60(role):
            self.missing.append(f"strict_real_asset_required:{slot_id}:{role}:{kind}")
            self.placement_warnings.append({
                "kind": "strict_real_asset_coverage_blocked_wall_flush_procedural",
                "slot_id": slot_id,
                "role": role,
                "procedural_kind": kind,
            })
            return None
        slot = self.slot_by_id.get(slot_id)
        if not slot:
            self.missing.append(f"missing_layout_slot:{slot_id}")
            return None
        side = str(slot.get("wall_anchor") or "")
        if side not in {"N", "S", "E", "W"}:
            return None
        room_id = str(slot["room_id"])
        center = tuple(float(v) for v in slot["center_xy_m"])
        yaw = float(slot.get("yaw_deg", 0.0))
        item = self.procedural_item(kind, dims)
        for projected_center in self.wall_flush_centers_for_item(room_id, side, item, yaw, center, clearance=clearance):
            box = base.box_from(projected_center, item, yaw, clearance=clearance)
            if role == "desk" and self.desk_candidate_front_clearance_blocked_by_occupied_v16_21p(room_id, box, side):
                continue
            if not self.collision_free(room_id, box, role, supported_by=None):
                continue
            rec = self.add_entity(item, room_id, role, projected_center, yaw, suffix=suffix or slot_id, base_z=base_z, placement_box=box, pool_key=kind)
            rec["item"]["contract_yaw_deg"] = yaw
            rec["item"]["wall_flush_projection"] = {
                "side": side,
                "source_slot_center_xy_m": [round(float(v), 3) for v in center],
                "projected_center_xy_m": [round(float(v), 3) for v in projected_center],
                "uses_real_asset_bbox": False,
            }
            return self.annotate_slot_entity(rec, slot)
        return None

    def place_procedural_slot(self, slot_id: str, *, role: str | None = None, kind: str | None = None, suffix: str | None = None, base_z: float = 0.0, supported_by: str | None = None, clearance: float = 0.03) -> dict[str, Any] | None:
        slot = self.slot_by_id.get(slot_id)
        if not slot:
            self.missing.append(f"missing_layout_slot:{slot_id}")
            return None
        dims_hint = slot.get("dimensions_hint_m") or [0.5, 0.5, 0.5]
        dims_tuple = (float(dims_hint[0]), float(dims_hint[1]), float(dims_hint[2]))
        output_role = role or str(slot["role"])
        procedural_kind = kind or str(slot.get("procedural_kind") or slot["role"])
        room_id = str(slot["room_id"])
        center = tuple(float(v) for v in slot["center_xy_m"])
        yaw = float(slot.get("yaw_deg", 0.0))
        side = str(slot.get("wall_anchor") or "")
        if supported_by is None and output_role in WALL_ANCHORED_ROLES and side in {"N", "S", "E", "W"}:
            rec = self.place_wall_flush_procedural_slot(
                slot_id,
                role=output_role,
                kind=procedural_kind,
                dims=dims_tuple,
                suffix=suffix or slot_id,
                base_z=base_z,
                clearance=clearance,
            )
            if rec:
                return rec
        rec = self.place_procedural(output_role, room_id, procedural_kind, center, dims_tuple, yaw=yaw, suffix=suffix or slot_id, base_z=base_z, supported_by=supported_by, clearance=clearance)
        return self.annotate_slot_entity(rec, slot)

    def place_procedural_slot_exact_center_v16_22(
        self,
        slot_id: str,
        *,
        role: str | None = None,
        kind: str | None = None,
        suffix: str | None = None,
        base_z: float = 0.0,
        supported_by: str | None = None,
        clearance: float = 0.0,
    ) -> dict[str, Any] | None:
        slot = self.slot_by_id.get(slot_id)
        if not slot:
            self.missing.append(f"missing_layout_slot:{slot_id}")
            return None
        dims_hint = slot.get("dimensions_hint_m") or [0.5, 0.5, 0.5]
        dims_tuple = (float(dims_hint[0]), float(dims_hint[1]), float(dims_hint[2]))
        output_role = role or str(slot["role"])
        procedural_kind = kind or str(slot.get("procedural_kind") or slot["role"])
        room_id = str(slot["room_id"])
        center = tuple(float(v) for v in slot["center_xy_m"])
        yaw = float(slot.get("yaw_deg", 0.0))
        rec = self.place_procedural(
            output_role,
            room_id,
            procedural_kind,
            center,
            dims_tuple,
            yaw=yaw,
            suffix=suffix or slot_id,
            base_z=base_z,
            supported_by=supported_by,
            clearance=clearance,
        )
        return self.annotate_slot_entity(rec, slot)

    def place_real_slot_exact_center_v16_22(
        self,
        slot_id: str,
        *,
        role: str,
        pool_key: str,
        suffix: str,
        base_z: float = 0.0,
        supported_by: str | None = None,
        clearance: float = 0.002,
        replaced_kind: str | None = None,
    ) -> dict[str, Any] | None:
        slot = self.slot_by_id.get(slot_id)
        if not slot:
            return None
        output_role = role or str(slot["role"])
        if PROCEDURAL_ALGORITHM_ONLY and supported_by is None:
            rec = self.place_procedural_slot_exact_center_v16_22(
                slot_id,
                role=output_role,
                kind=str(slot.get("procedural_kind") or replaced_kind or output_role),
                suffix=suffix,
                base_z=base_z,
                clearance=0.0,
            )
            if rec:
                rec["item"]["procedural_algorithm_only_slot_dimensions"] = True
            return rec
        room_id = str(slot["room_id"])
        center = tuple(float(value) for value in slot["center_xy_m"])
        contract_yaw = float(slot.get("yaw_deg", 0.0))
        room = base.room_by_id(self.plan, room_id)
        conditioned_raw = room_conditioned_slot_asset_v16_20(slot_id) or room_conditioned_replaced_kind_asset_v16_20(replaced_kind)
        conditioned = self.resolve_room_conditioned_asset_v16_24(conditioned_raw, pool_key, role)
        candidate_items: list[dict[str, Any]] = []
        if conditioned:
            candidate_items.append(conditioned)
        candidate_items.extend(
            item
            for item in self.candidates(pool_key, role)
            if not conditioned
            or str(item.get("asset_id") or "") != str(conditioned.get("asset_id") or "")
        )
        if wall_flush_slot_fit_enabled_v16_59(slot_id, role, slot):
            source_keys = list(dict.fromkeys([pool_key, "kitchen_counter", "kitchen_upper_cabinet", "wardrobe", "cabinet"]))
            seen_asset_ids: set[str] = {str(item.get("asset_id") or "") for item in candidate_items}
            for source_key in source_keys:
                for item in self.pools.get(source_key, []):
                    asset_id = str(item.get("asset_id") or "")
                    if not asset_id:
                        continue
                    if not slot_fit_wall_flush_source_candidate_ok_v16_59(item, slot_id, role):
                        continue
                    fitted = slot_fit_real_wall_flush_item_to_hint_v16_59(
                        item,
                        slot,
                        reason=f"fit_real_{role}_asset_to_metric_exact_slot",
                    )
                    if not should_append_slot_fit_wall_flush_variant_v16_59(asset_id, fitted, seen_asset_ids):
                        continue
                    fitted["real_asset_binding"] = "v16_59_exact_slot_fit_real_asset"
                    candidate_items.append(fitted)
                    seen_asset_ids.add(asset_id)
        for item in candidate_items:
            repaired = apply_asset_orientation_overlay(base.mod.repair_runtime(dict(item)), role, self.asset_orientation_overlay)
            yaw = asset_yaw_for_role_contract_yaw(repaired, contract_yaw, role)
            box = base.box_from(center, repaired, yaw, clearance=clearance)
            if not box_inside_room(room, box, tol=0.02):
                continue
            if not self.collision_free(room_id, box, role, supported_by=supported_by):
                continue
            rec = self.add_entity(
                repaired,
                room_id,
                role,
                center,
                yaw,
                suffix=suffix,
                base_z=base_z,
                supported_by=supported_by,
                placement_box=box,
                pool_key=pool_key,
            )
            rec["item"]["contract_yaw_deg"] = contract_yaw
            rec["item"]["real_asset_binding"] = (
                "v16_22_exact_functional_bundle_asset"
                if not conditioned or str(item.get("asset_id") or "") != str(conditioned.get("asset_id") or "")
                else "v16_22_exact_room_conditioned_bundle_asset"
            )
            if conditioned and str(item.get("asset_id") or "") == str(conditioned.get("asset_id") or ""):
                rec["item"]["room_conditioned_retrieval_v16_19"] = dict(
                    conditioned.get("room_conditioned_retrieval_v16_19") or {}
                )
                self.annotate_room_conditioned_record_v16_24(rec, conditioned)
            rec["item"]["world_front_vector_xy"] = [round(v, 4) for v in world_front_vector_for_asset(rec["item"], yaw)]
            if replaced_kind:
                rec["item"]["replaces_procedural_kind"] = replaced_kind
            return self.annotate_slot_entity(rec, slot)
        return None

    def place_functional_supported_slot_v16_22(
        self,
        slot_id: str,
        *,
        role: str,
        pool_key: str,
        kind: str,
        suffix: str,
        base_z: float,
        supported_by: str,
        clearance: float = 0.002,
    ) -> dict[str, Any] | None:
        rec = self.place_real_slot_exact_center_v16_22(
            slot_id,
            role=role,
            pool_key=pool_key,
            suffix=f"real_{suffix}",
            base_z=base_z,
            supported_by=supported_by,
            clearance=clearance,
            replaced_kind=kind,
        )
        if rec:
            return rec
        return self.place_procedural_slot(
            slot_id,
            role=role,
            kind=kind,
            suffix=f"fixed_{suffix}",
            base_z=base_z,
            supported_by=supported_by,
            clearance=0.0,
        )

    def find_certified_asset(self, asset_id: str) -> tuple[dict[str, Any], str] | None:
        for pool_key, items in self.pools.items():
            for item in items:
                if item.get("asset_id") == asset_id:
                    output_role = str(item.get("role") or fallback_role_for_pool_key_v16_13b(pool_key))
                    if not asset_candidate_admitted_v17(item, pool_key, output_role):
                        continue
                    return dict(item), pool_key
        return None

    def place_certified_slot(self, slot_id: str, *, role: str | None = None, asset_id: str | None = None, suffix: str | None = None, base_z: float = 0.0, clearance: float = 0.04, optional: bool = False) -> dict[str, Any] | None:
        slot = self.slot_by_id.get(slot_id)
        if not slot:
            if not optional:
                self.missing.append(f"missing_layout_slot:{slot_id}")
            return None
        chosen_id = asset_id or CERTIFIED_SLOT_ASSET_IDS.get(slot_id)
        if not chosen_id:
            return None
        found = self.find_certified_asset(chosen_id)
        if not found:
            if not optional:
                self.missing.append(f"missing_certified_asset:{slot_id}:{chosen_id}")
            return None
        item, pool_key = found
        output_role = role or str(slot["role"])
        repaired = apply_asset_orientation_overlay(base.mod.repair_runtime(dict(item)), output_role, self.asset_orientation_overlay)
        center = tuple(float(v) for v in slot["center_xy_m"])
        contract_yaw = float(slot.get("yaw_deg", 0.0))
        yaw = asset_yaw_for_role_contract_yaw(repaired, contract_yaw, output_role)
        box = base.box_from(center, repaired, yaw, clearance=clearance)
        if not self.collision_free(str(slot["room_id"]), box, output_role, supported_by=None):
            if not optional:
                self.missing.append(f"cannot_place_certified:{slot_id}:{chosen_id}")
            return None
        rec = self.add_entity(repaired, str(slot["room_id"]), output_role, center, yaw, suffix=suffix or f"certified_{slot_id}", base_z=base_z, placement_box=box, pool_key=f"certified:{pool_key}")
        rec["item"]["asset_certified_role"] = output_role
        conditioned = room_conditioned_slot_asset_v16_20(slot_id)
        if conditioned and str(conditioned.get("asset_id") or "") == str(chosen_id):
            rec["item"]["asset_certification"] = "critical_asset_coverage_v16_21"
            rec["item"]["real_asset_binding"] = "v16_21_critical_asset_coverage"
            rec["item"]["room_conditioned_retrieval_v16_19"] = dict(
                conditioned.get("room_conditioned_retrieval_v16_19") or {}
            )
        else:
            rec["item"]["asset_certification"] = "v14_fixed_asset_whitelist"
            rec["item"]["real_asset_binding"] = "v16_2_certified_slot"
        rec["item"]["certified_slot_id"] = slot_id
        rec["item"]["contract_yaw_deg"] = contract_yaw
        rec["item"]["world_front_vector_xy"] = [round(v, 4) for v in world_front_vector_for_asset(rec["item"], yaw)]
        return self.annotate_slot_entity(rec, slot)

    def mark_real_replacement(self, rec: dict[str, Any] | None, replaced_kind: str | None = None) -> dict[str, Any] | None:
        if rec and not rec["item"].get("procedural_kind"):
            rec["item"].setdefault("real_asset_binding", "v16_2_real_asset_replacement")
            if replaced_kind:
                rec["item"]["replaces_procedural_kind"] = replaced_kind
        return rec

    def wall_flush_centers_for_item(
        self,
        room_id: str,
        side: str,
        item: dict[str, Any],
        yaw: float,
        preferred_center: tuple[float, float],
        *,
        clearance: float = 0.0,
    ) -> list[tuple[float, float]]:
        """Return candidate centers whose visual back face is flush with a room wall.

        Metric layout slots were authored with procedural dimensions. Once a real
        asset is chosen, its measured bbox may be narrower/deeper than the slot
        hint.  Without this second projection, wardrobes/fridges/cabinets appear
        to float away from the wall.
        """
        if side not in {"N", "S", "E", "W"}:
            return [preferred_center]
        room = base.room_by_id(self.plan, room_id)
        x0, y0, x1, y1 = b(room)
        w, d = base.dims_xy(item, yaw)
        eps = WALL_BACK_VISUAL_GAP_M
        pad_x = w / 2.0 + max(0.02, min(0.08, clearance))
        pad_y = d / 2.0 + max(0.02, min(0.08, clearance))

        def clamp(v: float, lo: float, hi: float) -> float | None:
            if lo > hi:
                return None
            return min(max(float(v), lo), hi)

        centers: list[tuple[float, float]] = []
        inner = WALL_FACE_OFFSET_M
        if side in {"S", "N"}:
            y = y0 + inner + d / 2.0 + eps if side == "S" else y1 - inner - d / 2.0 - eps
            edge_xs = wall_flush_parallel_edge_values_v16_59(room, side, item, yaw, clearance=clearance)
            axis_lo = min([x0 + inner + pad_x] + edge_xs)
            axis_hi = max([x1 - inner - pad_x] + edge_xs)
            xs = [preferred_center[0], preferred_center[0] - 0.28, preferred_center[0] + 0.28, (x0 + x1) / 2.0, x0 + inner + pad_x, x1 - inner - pad_x] + edge_xs
            for x in xs:
                cx = clamp(x, axis_lo, axis_hi)
                if cx is not None:
                    centers.append((round(cx, 4), round(y, 4)))
        else:
            x = x0 + inner + w / 2.0 + eps if side == "W" else x1 - inner - w / 2.0 - eps
            edge_ys = wall_flush_parallel_edge_values_v16_59(room, side, item, yaw, clearance=clearance)
            axis_lo = min([y0 + inner + pad_y] + edge_ys)
            axis_hi = max([y1 - inner - pad_y] + edge_ys)
            ys = [preferred_center[1], preferred_center[1] - 0.28, preferred_center[1] + 0.28, (y0 + y1) / 2.0, y0 + inner + pad_y, y1 - inner - pad_y] + edge_ys
            for y in ys:
                cy = clamp(y, axis_lo, axis_hi)
                if cy is not None:
                    centers.append((round(x, 4), round(cy, 4)))

        out: list[tuple[float, float]] = []
        seen: set[tuple[float, float]] = set()
        for cxy in centers:
            if cxy not in seen:
                seen.add(cxy)
                out.append(cxy)
        return out or [preferred_center]

    def wall_flush_real_slot_candidate_items(self, slot_id: str, output_role: str, pool_key: str | None, prefer_certified: bool) -> list[tuple[dict[str, Any], str, bool]]:
        candidates: list[tuple[dict[str, Any], str, bool]] = []
        slot_fit_candidates: list[tuple[dict[str, Any], str, bool]] = []
        pkey = pool_key or output_role
        slot = self.slot_by_id.get(slot_id)
        conditioned_raw = room_conditioned_slot_asset_v16_20(slot_id)
        conditioned = self.resolve_room_conditioned_asset_v16_24(conditioned_raw, pkey, output_role)
        if conditioned:
            candidates.append((conditioned, f"room_conditioned:{slot_id}", False))
        if prefer_certified:
            chosen_ids: list[str] = []
            chosen_id = CERTIFIED_SLOT_ASSET_IDS.get(slot_id)
            if chosen_id and not (
                conditioned and str(chosen_id) == str(conditioned.get("asset_id") or "")
            ):
                chosen_ids.append(chosen_id)
            if output_role == "wardrobe":
                chosen_ids.extend(sorted(CERTIFIED_WARDROBE_ASSET_IDS))
            for chosen_id in chosen_ids:
                found = self.find_certified_asset(chosen_id)
                if found:
                    item, found_pool = found
                    candidates.append((item, f"certified:{found_pool}", True))
        for item in self.candidates(pkey, output_role):
            if conditioned and str(item.get("asset_id") or "") == str(conditioned.get("asset_id") or ""):
                continue
            candidates.append((item, pkey, False))
        if wall_flush_slot_fit_enabled_v16_59(slot_id, output_role, slot):
            source_keys = [pkey]
            if slot_id == "kitchen_counter":
                source_keys.extend(["kitchen_counter", "cabinet"])
            if output_role == "wardrobe":
                source_keys.extend(["wardrobe", "cabinet"])
            if slot_id == "living_media_console":
                source_keys.extend(["media_console", "cabinet"])
            if output_role == "desk":
                source_keys.extend(["bedroom_desk", "desk"])
            source_keys = list(dict.fromkeys(source_keys))
            seen: set[str] = {
                str(item.get("asset_id") or "")
                for item, _, _ in candidates
            }
            for source_key in source_keys:
                for item in self.pools.get(source_key, []):
                    asset_id = str(item.get("asset_id") or "")
                    if not asset_id:
                        continue
                    if not slot_fit_wall_flush_source_candidate_ok_v16_59(item, slot_id, output_role):
                        continue
                    if not isinstance(slot, dict):
                        continue
                    fitted = slot_fit_real_wall_flush_item_to_hint_v16_59(
                        item,
                        slot,
                        reason=f"fit_real_{output_role}_asset_to_metric_wall_flush_slot",
                    )
                    if not should_append_slot_fit_wall_flush_variant_v16_59(asset_id, fitted, seen):
                        continue
                    fitted["real_asset_binding"] = "v16_59_wall_flush_slot_fit_real_asset"
                    slot_fit_candidates.append((fitted, f"slot_fit:{source_key}", False))
                    seen.add(asset_id)
        return slot_fit_candidates + candidates

    def place_wall_flush_real_slot(
        self,
        slot_id: str,
        *,
        role: str,
        pool_key: str | None,
        suffix: str | None,
        base_z: float,
        clearance: float,
        prefer_certified: bool,
    ) -> dict[str, Any] | None:
        slot = self.slot_by_id.get(slot_id)
        if not slot:
            return None
        side = str(slot.get("wall_anchor") or "")
        if side not in {"N", "S", "E", "W"}:
            return None
        room_id = str(slot["room_id"])
        preferred_center = tuple(float(v) for v in slot["center_xy_m"])
        contract_yaw = float(slot.get("yaw_deg", SIDE_YAW.get(side, 0.0)))
        output_role = role
        conditioned_raw = room_conditioned_slot_asset_v16_20(slot_id)
        conditioned = self.resolve_room_conditioned_asset_v16_24(conditioned_raw, pool_key or slot.get("pool_key"), output_role) or conditioned_raw
        pkey_hint = pool_key or slot.get("pool_key")
        candidate_items = self.wall_flush_real_slot_candidate_items(slot_id, output_role, pkey_hint, prefer_certified)
        failure_reason_counts: dict[str, int] = {}
        sample_candidates: list[dict[str, Any]] = []

        def record_wall_flush_failure(reason: str, item: dict[str, Any] | None = None, box: list[float] | None = None) -> None:
            _increment_report_count(failure_reason_counts, reason)
            if item is not None and len(sample_candidates) < 5:
                sample: dict[str, Any] = {
                    "asset_id": item.get("asset_id"),
                    "dimensions_m": item.get("dimensions_m"),
                    "reason": reason,
                }
                if box is not None:
                    sample["box_xy_m"] = [round(float(v), 3) for v in box]
                    sample["door_overlap_m2"] = round(float(self.door_zone_overlap_area(room_id, box)), 5)
                    sample["open_connection_overlap_m2"] = round(float(self.open_connection_zone_overlap_area(room_id, box)), 5)
                sample_candidates.append(sample)

        if not candidate_items:
            raw_pool_count = len(self.pools.get(str(pkey_hint or output_role), []))
            reason = "candidate_role_mapping_empty" if raw_pool_count > 0 else "candidate_pool_empty"
            record_wall_flush_failure(reason)
        collision_failure_reasons = {"door_keepout", "open_connection_keepout", "occupied_collision"}
        for item, pkey, certified in candidate_items:
            repaired = apply_asset_orientation_overlay(base.mod.repair_runtime(dict(item)), output_role, self.asset_orientation_overlay)
            yaw = asset_yaw_for_role_contract_yaw(repaired, contract_yaw, output_role)
            centers = self.wall_flush_centers_for_item(room_id, side, repaired, yaw, preferred_center, clearance=clearance)
            if not centers:
                record_wall_flush_failure("no_wall_flush_centers", repaired)
            for center in centers:
                box = base.box_from(center, repaired, yaw, clearance=clearance)
                if not box_inside_room(base.room_by_id(self.plan, room_id), box, tol=0.02):
                    record_wall_flush_failure("outside_room_bounds", repaired, box)
                    continue
                if not bath_wall_flush_candidate_clearance_ok_v16_22(
                    self.plan,
                    room_id,
                    output_role,
                    side,
                    box,
                    obstacle_boxes=[],
                ):
                    record_wall_flush_failure("bath_front_clearance", repaired, box)
                    continue
                collision_ok, collision_reason = self.wall_flush_slot_collision_ok_v16_88(
                    room_id,
                    box,
                    output_role,
                    slot_id,
                    supported_by=None,
                )
                if not collision_ok:
                    record_wall_flush_failure(
                        collision_reason if collision_reason in collision_failure_reasons else "occupied_collision",
                        repaired,
                        box,
                    )
                    continue
                rec = self.add_entity(repaired, room_id, output_role, center, yaw, suffix=suffix or f"real_{slot_id}", base_z=base_z, placement_box=box, pool_key=pkey)
                rec["item"]["contract_yaw_deg"] = contract_yaw
                rec["item"]["real_asset_binding"] = (
                    "v16_21_critical_asset_coverage"
                    if conditioned and str(item.get("asset_id") or "") == str(conditioned.get("asset_id") or "")
                    else "v16_2_wall_flush_real_asset"
                )
                if conditioned and str(item.get("asset_id") or "") == str(conditioned.get("asset_id") or ""):
                    rec["item"]["room_conditioned_retrieval_v16_19"] = dict(
                        conditioned.get("room_conditioned_retrieval_v16_19") or {}
                    )
                    self.annotate_room_conditioned_record_v16_24(rec, conditioned)
                rec["item"]["wall_flush_projection"] = {
                    "side": side,
                    "source_slot_center_xy_m": [round(float(v), 3) for v in preferred_center],
                    "projected_center_xy_m": [round(float(v), 3) for v in center],
                    "uses_real_asset_bbox": True,
                }
                rec["item"]["world_front_vector_xy"] = [round(v, 4) for v in world_front_vector_for_asset(rec["item"], yaw)]
                if certified:
                    rec["item"]["asset_certified_role"] = output_role
                    rec["item"]["asset_certification"] = "v14_fixed_asset_whitelist"
                    rec["item"]["certified_slot_id"] = slot_id
                rec = self.annotate_slot_entity(rec, slot)
                align_wall_anchor_record_front_v16_25(rec, side)
                return rec
        self.placement_warnings.append({
            "kind": "wall_flush_real_slot_failure_v16_84",
            "slot_id": slot_id,
            "room_id": room_id,
            "role": output_role,
            "pool_key": str(pkey_hint or output_role),
            "raw_pool_count": len(self.pools.get(str(pkey_hint or output_role), [])),
            "candidate_count": len(candidate_items),
            "failure_reason_counts": dict(sorted(failure_reason_counts.items())),
            "sample_candidates": sample_candidates,
        })
        return None

    def place_real_slot(
        self,
        slot_id: str,
        *,
        role: str | None = None,
        pool_key: str | None = None,
        suffix: str | None = None,
        base_z: float = 0.0,
        supported_by: str | None = None,
        clearance: float = 0.035,
        optional: bool = False,
        prefer_certified: bool = True,
        replaced_kind: str | None = None,
    ) -> dict[str, Any] | None:
        slot = self.slot_by_id.get(slot_id)
        if not slot:
            if not optional:
                self.missing.append(f"missing_layout_slot:{slot_id}")
            return None
        output_role = role or str(slot["role"])
        if PROCEDURAL_ALGORITHM_ONLY and supported_by is None:
            rec = self.place_procedural_slot(
                slot_id,
                role=output_role,
                kind=str(slot.get("procedural_kind") or replaced_kind or output_role),
                suffix=suffix or f"procedural_{slot_id}",
                base_z=base_z,
                clearance=0.0,
            )
            if rec:
                rec["item"]["procedural_algorithm_only_slot_dimensions"] = True
            return rec
        if supported_by is None and output_role in WALL_ANCHORED_ROLES and str(slot.get("wall_anchor") or "") in {"N", "S", "E", "W"}:
            rec = self.place_wall_flush_real_slot(
                slot_id,
                role=output_role,
                pool_key=pool_key,
                suffix=suffix,
                base_z=base_z,
                clearance=clearance,
                prefer_certified=prefer_certified,
            )
            if rec:
                return self.mark_real_replacement(rec, replaced_kind)
        if prefer_certified and supported_by is None:
            rec = self.place_certified_slot(slot_id, role=output_role, suffix=suffix or f"real_{slot_id}", base_z=base_z, clearance=clearance, optional=True)
            if rec:
                return self.mark_real_replacement(rec, replaced_kind)
        pkey = pool_key or slot.get("pool_key") or output_role
        center = tuple(float(v) for v in slot["center_xy_m"])
        contract_yaw = float(slot.get("yaw_deg", 0.0))
        place_fn = self.optional_place if optional else self.place
        conditioned = room_conditioned_slot_asset_v16_20(slot_id)
        if conditioned is None:
            conditioned = room_conditioned_replaced_kind_asset_v16_20(replaced_kind)
        previous_preferred = self._room_conditioned_preferred_asset_id
        self._room_conditioned_preferred_asset_id = (
            str(conditioned.get("asset_id"))
            if conditioned
            else None
        )
        try:
            rec = place_fn(output_role, str(slot["room_id"]), contract_yaw, [center], pool_key=pkey, suffix=suffix or f"real_{slot_id}", base_z=base_z, supported_by=supported_by, clearance=clearance)
        finally:
            self._room_conditioned_preferred_asset_id = previous_preferred
        rec = self.annotate_slot_entity(rec, slot)
        if rec and conditioned and str(rec["item"].get("asset_id") or "") == str(conditioned.get("asset_id") or ""):
            rec["item"]["real_asset_binding"] = "v16_21_critical_asset_coverage"
            rec["item"]["room_conditioned_retrieval_v16_19"] = dict(
                conditioned.get("room_conditioned_retrieval_v16_19") or {}
            )
            self.annotate_room_conditioned_record_v16_24(rec, conditioned)
        if rec:
            rec["item"].update(apply_replaced_kind_semantics_v16_98(rec["item"], output_role, replaced_kind))
        return self.mark_real_replacement(rec, replaced_kind)

    def place_on_support(self, output_role: str, room_id: str, support: dict[str, Any] | None, *, pool_key: str | None = None, suffix: str | None = None, jitter: tuple[float, float] = (0.0, 0.0), yaw: float | None = None):
        if not support:
            return None
        box = support["box"]
        item = support["item"]
        center = ((box[0] + box[2]) / 2.0 + jitter[0], (box[1] + box[3]) / 2.0 + jitter[1])
        base_z = min(1.05, max(0.28, float(item.get("dimensions_m", [0, 0, 0.65])[2])))
        support_yaw = float(item.get("yaw_deg", 0.0)) if yaw is None else float(yaw)
        return self.optional_place(output_role, room_id, support_yaw, [center], pool_key=pool_key or output_role, suffix=suffix, base_z=base_z, supported_by=support["entity_id"], clearance=0.01)

    def place_real_on_support(
        self,
        output_role: str,
        room_id: str,
        support: dict[str, Any] | None,
        *,
        pool_key: str | None = None,
        suffix: str | None = None,
        local_offset: tuple[float, float] = (0.0, 0.0),
        yaw: float | None = None,
        clearance: float = 0.002,
        replaced_kind: str | None = None,
    ) -> dict[str, Any] | None:
        if output_role == "cup" and replaced_kind in TABLEWARE_ALIAS_KIND_BY_POOL_V16_98:
            pool_key = replaced_kind
        if output_role == "television":
            rec = self.place_real_on_support_direct_v16_15(
                output_role,
                room_id,
                support,
                pool_key=pool_key,
                suffix=suffix,
                local_offset=local_offset,
                yaw=yaw,
                clearance=clearance,
                replaced_kind=replaced_kind,
            )
            if rec:
                return rec
        if not support:
            return None
        box = support["box"]
        item = support["item"]
        support_yaw = float(item.get("contract_yaw_deg", item.get("yaw_deg", 0.0))) if yaw is None else float(yaw)
        ang = math.radians(float(item.get("yaw_deg", support_yaw)))
        ca, sa = math.cos(ang), math.sin(ang)
        ox, oy = local_offset
        cx = (box[0] + box[2]) / 2.0 + ox * ca - oy * sa
        cy = (box[1] + box[3]) / 2.0 + ox * sa + oy * ca
        cx = min(max(cx, box[0] + 0.06), box[2] - 0.06)
        cy = min(max(cy, box[1] + 0.06), box[3] - 0.06)
        base_z = min(1.30, max(0.18, float(item.get("dimensions_m", [0, 0, 0.65])[2])))
        conditioned_raw = room_conditioned_replaced_kind_asset_v16_20(replaced_kind)
        conditioned = self.resolve_room_conditioned_asset_v16_24(conditioned_raw, pool_key or output_role, output_role)
        previous_preferred = self._room_conditioned_preferred_asset_id
        self._room_conditioned_preferred_asset_id = (
            str(conditioned.get("asset_id"))
            if conditioned
            else None
        )
        try:
            rec = self.optional_place(output_role, room_id, support_yaw, [(cx, cy)], pool_key=pool_key or output_role, suffix=suffix, base_z=base_z, supported_by=support["entity_id"], clearance=clearance)
        finally:
            self._room_conditioned_preferred_asset_id = previous_preferred
        if rec and conditioned and str(rec["item"].get("asset_id") or "") == str(conditioned.get("asset_id") or ""):
            rec["item"]["real_asset_binding"] = "v16_21_critical_asset_coverage"
            rec["item"]["room_conditioned_retrieval_v16_19"] = dict(
                conditioned.get("room_conditioned_retrieval_v16_19") or {}
            )
            self.annotate_room_conditioned_record_v16_24(rec, conditioned)
        if rec:
            rec["item"].update(apply_replaced_kind_semantics_v16_98(rec["item"], output_role, replaced_kind))
        return self.mark_real_replacement(rec, replaced_kind)

    def place_real_on_support_direct_v16_15(
        self,
        output_role: str,
        room_id: str,
        support: dict[str, Any] | None,
        *,
        pool_key: str | None = None,
        suffix: str | None = None,
        local_offset: tuple[float, float] = (0.0, 0.0),
        yaw: float | None = None,
        clearance: float = 0.002,
        replaced_kind: str | None = None,
    ) -> dict[str, Any] | None:
        if output_role == "cup" and replaced_kind in TABLEWARE_ALIAS_KIND_BY_POOL_V16_98:
            pool_key = replaced_kind
        if not support:
            return None
        box = support["box"]
        support_item = support["item"]
        support_yaw = float(support_item.get("contract_yaw_deg", support_item.get("yaw_deg", 0.0))) if yaw is None else float(yaw)
        ang = math.radians(float(support_item.get("yaw_deg", support_yaw)))
        ca, sa = math.cos(ang), math.sin(ang)
        ox, oy = local_offset
        cx = (box[0] + box[2]) / 2.0 + ox * ca - oy * sa
        cy = (box[1] + box[3]) / 2.0 + ox * sa + oy * ca
        cx = min(max(cx, box[0] + 0.06), box[2] - 0.06)
        cy = min(max(cy, box[1] + 0.06), box[3] - 0.06)
        base_z = min(1.30, max(0.18, float(support_item.get("dimensions_m", [0, 0, 0.65])[2])))
        pkey = pool_key or output_role
        conditioned_raw = room_conditioned_replaced_kind_asset_v16_20(replaced_kind)
        conditioned = self.resolve_room_conditioned_asset_v16_24(conditioned_raw, pkey, output_role)
        candidate_items = []
        if conditioned:
            candidate_items.append(conditioned)
        candidate_items.extend(
            item
            for item in self.candidates(pkey, output_role)
            if not conditioned
            or str(item.get("asset_id") or "") != str(conditioned.get("asset_id") or "")
        )
        if not candidate_items and output_role in STRICT_EMPTY_CANDIDATE_BLOCK_ROLES_V16_15:
            candidate_items = [item for item in self.pool(pkey) if strict_role_category_ok(item, output_role)]
        for item in candidate_items:
            if not asset_candidate_admitted_v17(item, pkey, output_role):
                continue
            repaired = apply_asset_orientation_overlay(base.mod.repair_runtime(dict(item)), output_role, self.asset_orientation_overlay)
            repaired = apply_replaced_kind_semantics_v16_98(repaired, output_role, replaced_kind)
            item_yaw = asset_yaw_for_role_contract_yaw(repaired, support_yaw, output_role)
            placement_box = base.box_from((cx, cy), repaired, item_yaw, clearance=clearance)
            if not self.collision_free(room_id, placement_box, output_role, supported_by=support["entity_id"]):
                continue
            rec = self.add_entity(repaired, room_id, output_role, (cx, cy), item_yaw, suffix=suffix or f"real_{output_role}_on_support", base_z=base_z, supported_by=support["entity_id"], placement_box=placement_box, pool_key=pkey)
            rec["item"]["contract_yaw_deg"] = support_yaw
            rec["item"]["real_asset_binding"] = (
                "v16_21_critical_asset_coverage"
                if conditioned and str(item.get("asset_id") or "") == str(conditioned.get("asset_id") or "")
                else "v16_15_direct_support_real_asset"
            )
            if conditioned and str(item.get("asset_id") or "") == str(conditioned.get("asset_id") or ""):
                rec["item"]["room_conditioned_retrieval_v16_19"] = dict(
                    conditioned.get("room_conditioned_retrieval_v16_19") or {}
                )
                self.annotate_room_conditioned_record_v16_24(rec, conditioned)
            rec["item"]["world_front_vector_xy"] = [round(v, 4) for v in world_front_vector_for_asset(rec["item"], item_yaw)]
            if replaced_kind:
                rec["item"]["replaces_procedural_kind"] = replaced_kind
            return rec
        return None

    def place_procedural_on_support(self, output_role: str, room_id: str, support: dict[str, Any] | None, kind: str, *, suffix: str | None = None, local_offset: tuple[float, float] = (0.0, 0.0), dims: tuple[float, float, float] = (0.18, 0.18, 0.035), yaw: float | None = None, clearance: float = 0.002):
        if not support:
            return None
        support_pool_for_kind = {
            "dining_plate": "dining_plate",
            "table_cup": "table_cup",
            "small_bowl": "small_bowl",
            "bath_counter_bottle": "bath_counter_bottle",
            "book_stack": "book",
            "bedside_lamp": "table_lamp",
        }.get(kind, output_role)
        if strict_visible_procedural_block_enabled_v16_60(output_role):
            rec = self.place_real_on_support(
                output_role,
                room_id,
                support,
                pool_key=support_pool_for_kind,
                suffix=(suffix or f"real_{kind}"),
                local_offset=local_offset,
                clearance=clearance,
                replaced_kind=kind,
            )
            if rec:
                return rec
            self.missing.append(f"strict_visible_real_asset_required:{room_id}:{output_role}:{kind}")
            self.placement_warnings.append({
                "kind": "strict_visible_real_asset_blocked_procedural_on_support_v16_60",
                "room_id": room_id,
                "role": output_role,
                "procedural_kind": kind,
                "pool_key": support_pool_for_kind,
                "support_entity_id": support.get("entity_id"),
            })
            return None
        box = support["box"]
        item = support["item"]
        support_yaw = float(item.get("yaw_deg", 0.0))
        ang = math.radians(support_yaw)
        ca, sa = math.cos(ang), math.sin(ang)
        ox, oy = local_offset
        cx = (box[0] + box[2]) / 2.0 + ox * ca - oy * sa
        cy = (box[1] + box[3]) / 2.0 + ox * sa + oy * ca
        # Keep tabletop/decor footprints on their declared support.  Previous
        # library-based cups/vases could visually overhang the counter/desk even
        # though `supported_by_entity_id` was set, which VLM correctly flagged.
        pad_x = min(max(0.012, float(dims[0]) / 2.0 + 0.012), max(0.012, (box[2] - box[0]) / 2.0 - 0.012))
        pad_y = min(max(0.012, float(dims[1]) / 2.0 + 0.012), max(0.012, (box[3] - box[1]) / 2.0 - 0.012))
        cx = min(max(cx, box[0] + pad_x), box[2] - pad_x)
        cy = min(max(cy, box[1] + pad_y), box[3] - pad_y)
        base_z = min(1.05, max(0.28, float(item.get("dimensions_m", [0, 0, 0.65])[2])))
        return self.place_procedural(output_role, room_id, kind, (cx, cy), dims, yaw=support_yaw if yaw is None else float(yaw), suffix=suffix, base_z=base_z, supported_by=support["entity_id"], clearance=clearance)

    def place_book_on_support(self, room_id: str, support: dict[str, Any] | None, *, suffix: str, local_offset: tuple[float, float]) -> dict[str, Any] | None:
        rec = self.place_real_on_support("book", room_id, support, pool_key="book", suffix=suffix, local_offset=local_offset, clearance=0.0, replaced_kind="book_stack")
        if rec:
            return rec
        return self.place_procedural_on_support("book", room_id, support, "book_stack", suffix=f"fixed_{suffix}", local_offset=local_offset, dims=(0.22, 0.16, 0.035), clearance=0.0)

    def recenter_slot_between_entities(self, slot_id: str, room_id: str, first: dict[str, Any] | None, second: dict[str, Any] | None) -> None:
        slot = self.slot_by_id.get(slot_id)
        if not slot or not first or not second:
            return
        a = first["item"].get("center_xy_m") or [0.0, 0.0]
        bxy = second["item"].get("center_xy_m") or [0.0, 0.0]
        room = base.room_by_id(self.plan, room_id)
        x0, y0, x1, y1 = b(room)
        dims_hint = slot.get("dimensions_hint_m") or [0.85, 0.52, 0.42]
        margin_x = max(0.28, float(dims_hint[0]) / 2.0 + 0.08)
        margin_y = max(0.22, float(dims_hint[1]) / 2.0 + 0.08)
        cx = min(max((float(a[0]) + float(bxy[0])) / 2.0, x0 + margin_x), x1 - margin_x)
        cy = min(max((float(a[1]) + float(bxy[1])) / 2.0, y0 + margin_y), y1 - margin_y)
        slot["center_xy_m"] = [round(cx, 3), round(cy, 3)]
        slot["relation"] = "coffee_table_between_actual_sofa_and_media"

    def place_real_coffee_table_gap_slot_v16_58(
        self,
        slot_id: str = "living_coffee_table",
        *,
        sofa: dict[str, Any] | None = None,
        media: dict[str, Any] | None = None,
    ) -> dict[str, Any] | None:
        slot = self.slot_by_id.get(slot_id)
        if not slot:
            return None
        room_id = str(slot["room_id"])
        room = base.room_by_id(self.plan, room_id)
        fallback_center = tuple(float(v) for v in slot.get("center_xy_m", [0.0, 0.0]))
        centers = coffee_table_gap_candidate_centers_v16_58(sofa, media, fallback_center)
        contract_yaw = float(slot.get("yaw_deg", 0.0))
        yaw_candidates = [contract_yaw, contract_yaw + 90.0, contract_yaw - 90.0]
        tried: list[dict[str, Any]] = []
        for item in self.candidates("coffee_table", "coffee_table"):
            repaired = apply_asset_orientation_overlay(
                base.mod.repair_runtime(dict(item)),
                "coffee_table",
                self.asset_orientation_overlay,
            )
            for yaw_candidate in yaw_candidates:
                yaw = asset_yaw_for_role_contract_yaw(repaired, yaw_candidate, "coffee_table")
                for center in centers:
                    clamped = base.clamp_center(room, repaired, yaw, center, margin=0.12)
                    if clamped is None:
                        continue
                    box = base.box_from(clamped, repaired, yaw, clearance=0.012)
                    if not box_inside_room(room, box, tol=0.02):
                        continue
                    tried.append({
                        "asset_id": repaired.get("asset_id"),
                        "center_xy_m": [round(float(clamped[0]), 3), round(float(clamped[1]), 3)],
                        "yaw_deg": round(float(yaw), 3),
                    })
                    if not self.collision_free(room_id, box, "coffee_table", supported_by=None):
                        continue
                    self.record_constraint_first_decision(
                        "coffee_table",
                        room_id,
                        repaired,
                        yaw,
                        clamped,
                        centers,
                        "coffee_table",
                    )
                    rec = self.add_entity(
                        repaired,
                        room_id,
                        "coffee_table",
                        clamped,
                        yaw,
                        suffix="real_low_coffee_table_gapfit",
                        base_z=0.0,
                        supported_by=None,
                        placement_box=box,
                        pool_key="coffee_table",
                    )
                    rec["item"]["contract_yaw_deg"] = contract_yaw
                    rec["item"]["real_asset_binding"] = "v16_58_gap_fit_real_coffee_table"
                    rec["item"]["replaces_procedural_kind"] = "coffee_table"
                    rec["item"]["layout_relation"] = "coffee_table_between_actual_sofa_and_media"
                    rec["item"]["world_front_vector_xy"] = [round(v, 4) for v in world_front_vector_for_asset(rec["item"], yaw)]
                    rec["item"]["gap_fit_v16_58"] = {
                        "method": "actual_sofa_media_bbox_gap_centers",
                        "candidate_count": len(centers),
                        "selected_center_xy_m": [round(float(clamped[0]), 3), round(float(clamped[1]), 3)],
                        "source_slot_center_xy_m": [round(float(v), 3) for v in fallback_center],
                        "sofa_entity_id": (sofa or {}).get("entity_id"),
                        "media_entity_id": (media or {}).get("entity_id"),
                    }
                    return self.annotate_slot_entity(rec, slot)
        self.placement_warnings.append({
            "kind": "cannot_place_real_coffee_table_gapfit_v16_58",
            "slot_id": slot_id,
            "candidate_center_count": len(centers),
            "tried_count": len(tried),
            "tried_examples": tried[:8],
        })
        return None

    def reselect_guest_desk_slot_from_actual_bed(self, room_id: str, bed: dict[str, Any] | None, preferred_side: str | None = None) -> None:
        if not bed:
            return
        slot = self.slot_by_id.get(f"{room_id}_desk")
        if not slot:
            return
        actual_bed_box = self.entity_visual_box(bed, clearance=0.05)
        rule = select_guest_desk_rule_after_actual_bed_v16_16(
            self.plan,
            room_id,
            bed_side=str(bed["item"].get("wall_anchor") or ""),
            actual_bed_box=actual_bed_box,
            preferred_side=preferred_side,
        )
        dx, dy, dyaw = rule["center"]
        slot.update({
            "center_xy_m": [round(float(dx), 3), round(float(dy), 3)],
            "yaw_deg": round(float(dyaw), 3),
            "wall_anchor": rule["side"],
            "dimensions_hint_m": [round(float(v), 3) for v in rule["dims"]],
            "procedural_kind": str(rule.get("procedural_kind") or "bedroom_desk"),
            "relation": f"{rule.get('procedural_kind', 'bedroom_desk')}_back_against_wall_front_clearance_m={MIN_DESK_FRONT_CLEARANCE_M:.2f}_reselected_after_real_bed",
            "front_clearance_box_xy_m": rule["front_clearance_box_xy_m"],
            "front_clearance_required_m": round(float(rule["front_clearance_required_m"]), 3),
            "clearance_score": rule["clearance_score"],
        })
        if rule.get("clearance_repair_v16_16"):
            slot["clearance_repair_v16_16"] = rule["clearance_repair_v16_16"]
        self.sync_guest_desk_chair_slot_from_desk_slot_v16_21p(room_id)

    def sync_guest_desk_chair_slot_from_desk_slot_v16_21p(self, room_id: str, desk_entity: dict[str, Any] | None = None) -> None:
        desk_slot = self.slot_by_id.get(f"{room_id}_desk")
        chair_slot = self.slot_by_id.get(f"{room_id}_desk_chair")
        if not desk_slot or not chair_slot:
            return
        desk_item = (desk_entity or {}).get("item") or {}
        desk_side = str(desk_item.get("wall_anchor") or desk_item.get("placement_side") or desk_slot.get("wall_anchor") or "")
        desk_front = OPPOSITE_SIDE.get(desk_side)
        if desk_front not in {"N", "S", "E", "W"}:
            return
        if desk_item.get("center_xy_m"):
            dx, dy = [float(v) for v in desk_item.get("center_xy_m", [0.0, 0.0])]
        else:
            dx, dy = [float(v) for v in desk_slot.get("center_xy_m", [0.0, 0.0])]
        ivx, ivy = inward_vector_for_side(desk_side)
        chair_center = (dx + ivx * 0.64, dy + ivy * 0.64)
        chair_slot.update({
            "center_xy_m": [round(float(chair_center[0]), 3), round(float(chair_center[1]), 3)],
            "yaw_deg": CHAIR_SIDE_YAW.get(desk_front, 0.0),
            "face_target_slot_id": f"{room_id}_desk",
            "relation": "desk_chair_faces_secondary_bedroom_desk",
            "dimensions_hint_m": list(COMPACT_DESK_CHAIR_DIMS),
            "procedural_kind": "desk_chair",
            "desk_slot_sync_v16_21p": True,
            "desk_slot_sync_source_v16_21p": "actual_desk_entity" if desk_entity else "desk_slot",
        })

    def place_compact_guest_desk_fallback(self, room_id: str, bed: dict[str, Any] | None, preferred_side: str | None = None) -> dict[str, Any] | None:
        if not bed:
            return None
        slot = self.slot_by_id.get(f"{room_id}_desk")
        if not slot:
            return None
        actual_bed_box = self.entity_visual_box(bed, clearance=0.05)
        bed_side = str(bed["item"].get("wall_anchor") or "")
        rule = choose_compact_guest_desk_slot(self.plan, room_id, avoid_sides={bed_side}, obstacle_boxes=[("bed", actual_bed_box)], preferred_side=preferred_side)
        dx, dy, dyaw = rule["center"]
        slot.update({
            "center_xy_m": [round(float(dx), 3), round(float(dy), 3)],
            "yaw_deg": round(float(dyaw), 3),
            "wall_anchor": rule["side"],
            "dimensions_hint_m": [round(float(v), 3) for v in rule["dims"]],
            "procedural_kind": "bedroom_desk_compact",
            "relation": f"compact_guest_desk_back_against_wall_front_clearance_m={MIN_DESK_FRONT_CLEARANCE_M:.2f}",
            "front_clearance_box_xy_m": rule["front_clearance_box_xy_m"],
            "front_clearance_required_m": round(float(rule["front_clearance_required_m"]), 3),
            "clearance_score": rule["clearance_score"],
        })
        self.sync_guest_desk_chair_slot_from_desk_slot_v16_21p(room_id)
        real_rec = self.place_real_slot(
            f"{room_id}_desk",
            role="desk",
            pool_key="bedroom_desk",
            suffix="real_compact_wall_desk",
            clearance=0.006,
            optional=True,
            replaced_kind="bedroom_desk_compact",
        )
        if real_rec:
            real_rec["item"]["placement_side"] = rule["side"]
            real_rec["item"]["visual_asset_contract"] = "slot_fit_real_compact_wall_desk_for_guest_bedroom_completeness"
            return real_rec
        rec = self.place_procedural("desk", room_id, "bedroom_desk_compact", (float(dx), float(dy)), rule["dims"], yaw=float(dyaw), suffix="fixed_compact_wall_desk", clearance=0.006)
        if not rec:
            return None
        rec = self.annotate_slot_entity(rec, slot)
        if rec:
            rec["item"]["placement_side"] = rule["side"]
            rec["item"]["visual_asset_contract"] = "compact_wall_desk_for_guest_bedroom_completeness"
        return rec

    def desk_candidate_front_clearance_blocked_by_occupied_v16_21p(self, room_id: str, desk_box: list[float], side: str) -> bool:
        if side not in {"N", "S", "E", "W"}:
            return True
        room = base.room_by_id(self.plan, room_id)
        rb = b(room)
        clear = desk_front_clearance_box_from_box(desk_box, side)
        outside = max(0.0, rb[0] - clear[0]) + max(0.0, rb[1] - clear[1]) + max(0.0, clear[2] - rb[2]) + max(0.0, clear[3] - rb[3])
        if outside > 0.02:
            return True
        blockers: list[tuple[str, list[float]]] = []
        for other in self.occupied.get(room_id, []):
            if other.get("role") in {"dining_chair", "book", "cup", "vase", "lamp", "rug"}:
                continue
            blockers.append((str(other.get("role") or other.get("entity_id") or "obstacle"), other["box"]))
        blocked, _, _ = desk_front_clearance_blocked_by_obstacles_v16_21p(desk_box, side, blockers)
        return blocked

    def guest_desk_front_clearance_blocked_v16_21p(self, room_id: str, desk: dict[str, Any], bed: dict[str, Any] | None) -> dict[str, Any] | None:
        side = str(desk.get("item", {}).get("wall_anchor") or desk.get("item", {}).get("placement_side") or "")
        if side not in {"N", "S", "E", "W"}:
            return {"kind": "guest_desk_front_clearance_invalid_side", "room_id": room_id, "entity_id": desk.get("entity_id"), "side": side}
        room = base.room_by_id(self.plan, room_id)
        rb = b(room)
        desk_box = self.entity_visual_box(desk, clearance=0.0)
        clear = desk_front_clearance_box_from_box(desk_box, side)
        outside = max(0.0, rb[0] - clear[0]) + max(0.0, rb[1] - clear[1]) + max(0.0, clear[2] - rb[2]) + max(0.0, clear[3] - rb[3])
        if outside > 0.02:
            return {
                "kind": "guest_desk_front_clearance_outside_after_wall_flush_projection",
                "room_id": room_id,
                "entity_id": desk.get("entity_id"),
                "outside_m": round(float(outside), 5),
                "clearance_box_xy_m": [round(float(v), 3) for v in clear],
            }
        blockers: list[tuple[str, list[float]]] = []
        if bed:
            blockers.append(("bed", self.entity_visual_box(bed, clearance=0.0)))
        for other in self.occupied.get(room_id, []):
            if str(other.get("entity_id")) == str(desk.get("entity_id")):
                continue
            if str((other.get("item") or {}).get("supported_by_entity_id") or "") == str(desk.get("entity_id")):
                continue
            if other.get("role") in {"dining_chair", "book", "cup", "vase", "lamp", "rug"}:
                continue
            if bed and str(other.get("entity_id")) == str(bed.get("entity_id")):
                continue
            blockers.append((str(other.get("role") or other.get("entity_id") or "obstacle"), self.entity_visual_box(other, clearance=0.0)))
        blocked, overlap, label = desk_front_clearance_blocked_by_obstacles_v16_21p(desk_box, side, blockers)
        if blocked:
            return {
                "kind": "guest_desk_front_clearance_blocked_after_wall_flush_projection",
                "room_id": room_id,
                "entity_id": desk.get("entity_id"),
                "blocked_by_role": label,
                "overlap_area_m2": overlap,
                "clearance_box_xy_m": [round(float(v), 3) for v in clear],
            }
        return None

    def candidate_blocks_guest_desk_clearance_v16_21p(self, room_id: str, desk: dict[str, Any] | None, candidate_box: list[float], label: str) -> bool:
        if not desk:
            return False
        side = str(desk.get("item", {}).get("wall_anchor") or desk.get("item", {}).get("placement_side") or "")
        if side not in {"N", "S", "E", "W"}:
            return True
        desk_box = self.entity_visual_box(desk, clearance=0.0)
        blocked, _, _ = desk_front_clearance_blocked_by_obstacles_v16_21p(desk_box, side, [(label, candidate_box)])
        return blocked

    def place_secondary_storage_clear_of_guest_desk_v16_21p(
        self,
        room_id: str,
        slot_id: str,
        *,
        role: str,
        kind: str,
        compact_kind: str,
        compact_dims: tuple[float, float, float],
        desk: dict[str, Any] | None,
        suffix: str,
    ) -> dict[str, Any] | None:
        slot = self.slot_by_id.get(slot_id)
        if not slot:
            self.missing.append(f"missing_layout_slot:{slot_id}")
            return None
        original_slot = copy.deepcopy(slot)
        room = base.room_by_id(self.plan, room_id)
        x0, y0, x1, y1 = b(room)
        preferred = str(slot.get("wall_anchor") or "")
        sides = [preferred] if preferred in {"N", "S", "E", "W"} else []
        sides += [side for side in side_order_for_room(self.plan, room_id) if side not in sides]
        dims_options = [
            (kind, tuple(float(v) for v in (slot.get("dimensions_hint_m") or compact_dims))),
            (compact_kind, tuple(float(v) for v in compact_dims)),
        ]
        missing_start = len(self.missing)
        for attempt_kind, dims_tuple in dims_options:
            candidate_items: list[tuple[dict[str, Any], str]] = []
            if role == "wardrobe":
                slot_for_fit = copy.deepcopy(slot)
                slot_for_fit["dimensions_hint_m"] = [round(float(v), 3) for v in dims_tuple]
                for source_item in self.pools.get("wardrobe", []):
                    if not slot_fit_wall_flush_source_candidate_ok_v16_59(source_item, slot_id, role):
                        continue
                    fitted = slot_fit_real_wall_flush_item_to_hint_v16_59(
                        source_item,
                        slot_for_fit,
                        reason="fit_real_wardrobe_asset_to_secondary_storage_slot",
                    )
                    fitted["real_asset_binding"] = "v16_59_secondary_storage_slot_fit_real_asset"
                    candidate_items.append((fitted, "slot_fit:wardrobe"))
            if not candidate_items:
                candidate_items.append((self.procedural_item(attempt_kind, dims_tuple), attempt_kind))
            for side in sides:
                yaw = SIDE_YAW.get(side, 0.0)
                parallel = side_parallel_length(room, side)
                max_offset = max(0.0, parallel / 2.0 - float(dims_tuple[0]) / 2.0 - 0.22)
                offsets = list(dict.fromkeys([
                    0.0,
                    -0.35,
                    0.35,
                    -0.7,
                    0.7,
                    -1.05,
                    1.05,
                    -max_offset,
                    max_offset,
                ]))
                for raw_offset in offsets:
                    offset = max(-max_offset, min(max_offset, raw_offset))
                    anchor = side_center_with_offset(room, side, wall_back_inset(float(dims_tuple[1])), offset)
                    anchor = wall_contact_center(room, side, anchor, float(dims_tuple[1]))
                    center = (float(anchor[0]), float(anchor[1]))
                    for item, item_pool_key in candidate_items:
                        box = base.box_from(center, item, yaw, clearance=0.010)
                        if not box_inside_room(room, box, tol=0.02):
                            continue
                        if self.candidate_blocks_guest_desk_clearance_v16_21p(room_id, desk, box, attempt_kind):
                            continue
                        if not self.collision_free(room_id, box, role, supported_by=None):
                            continue
                        slot.update({
                            "center_xy_m": [round(center[0], 3), round(center[1], 3)],
                            "yaw_deg": round(float(yaw), 3),
                            "wall_anchor": side,
                            "dimensions_hint_m": [round(float(v), 3) for v in dims_tuple],
                            "procedural_kind": attempt_kind,
                            "relation": f"{attempt_kind}_back_against_wall_clear_of_secondary_desk_front",
                        })
                        rec = self.add_entity(item, room_id, role, center, yaw, suffix=suffix, placement_box=box, pool_key=item_pool_key)
                        rec["item"]["contract_yaw_deg"] = yaw
                        return self.annotate_slot_entity(rec, slot)
        slot.clear()
        slot.update(original_slot)
        del self.missing[missing_start:]
        self.missing.append(f"cannot_place_secondary_storage_clear_of_guest_desk:{slot_id}")
        return None

    def place_compact_wet_fixture_slot(self, slot_id: str = "bath_shower") -> dict[str, Any] | None:
        slot = self.slot_by_id.get(slot_id)
        if not slot:
            return None
        preferred = str(slot.get("wall_anchor") or "")
        sides = [preferred] if preferred in {"N", "S", "E", "W"} else []
        sides += [s for s in side_order_for_room(self.plan, "bath") if s not in sides]
        room = base.room_by_id(self.plan, "bath")
        x0, y0, x1, y1 = b(room)
        dims_xyz = (0.42, 0.12, 1.85)
        half_wall = base.mod.WALL_THICKNESS_M / 2.0
        wall_gap = 0.005
        for side in sides:
            yaw = SIDE_YAW.get(side, 0.0)
            if side in {"N", "S"}:
                fixed_y = (y1 - half_wall - dims_xyz[1] / 2.0 - wall_gap) if side == "N" else (y0 + half_wall + dims_xyz[1] / 2.0 + wall_gap)
                axis_center = float(slot.get("center_xy_m", [(x0 + x1) / 2.0, (y0 + y1) / 2.0])[0])
                axis_values = [axis_center, (x0 + x1) / 2.0, x0 + 0.48, x1 - 0.48]
                centers = [(min(max(x, x0 + 0.24), x1 - 0.24), fixed_y) for x in axis_values]
            else:
                fixed_x = (x1 - half_wall - dims_xyz[1] / 2.0 - wall_gap) if side == "E" else (x0 + half_wall + dims_xyz[1] / 2.0 + wall_gap)
                axis_center = float(slot.get("center_xy_m", [(x0 + x1) / 2.0, (y0 + y1) / 2.0])[1])
                axis_values = [axis_center, (y0 + y1) / 2.0, y0 + 0.48, y1 - 0.48]
                centers = [(fixed_x, min(max(y, y0 + 0.24), y1 - 0.24)) for y in axis_values]
            for center in centers:
                rec = self.place_procedural("shower", "bath", "shower_stall", center, dims_xyz, yaw=yaw, suffix="compact_fixed_shower_panel", clearance=0.0)
                if rec:
                    rec["item"]["placement_side"] = side
                    rec["item"]["wall_anchor"] = side
                    if slot_id == "bath_shower":
                        rec["item"]["layout_slot_id"] = slot_id
                    else:
                        rec["item"]["fallback_from_slot_id"] = slot_id
                    rec["item"]["layout_relation"] = "compact_wall_wet_fixture_fallback"
                    return rec
        return None

    def place_rug(self, room_id: str, preferred: list[tuple[float, float]], yaw: float = 0, suffix: str | None = None):
        room = base.room_by_id(self.plan, room_id)
        rw, rd = dims(room)
        rec = self.optional_place("rug", room_id, yaw, preferred, pool_key="rug", suffix=suffix or "real_rug", clearance=0.0)
        if rec:
            return self.mark_real_replacement(rec, "rug")
        dd = (min(2.2, max(0.8, rw * 0.55)), min(1.45, max(0.55, rd * 0.38)), 0.025)
        return self.place_procedural("rug", room_id, "rug", preferred[0], dd, yaw=yaw, suffix=suffix or "procedural_rug", clearance=0.0)

    def procedural_item(self, kind: str, dims: tuple[float, float, float]) -> dict[str, Any]:
        return {
            "asset_id": f"procedural:{kind}",
            "source": "RoboHouseGenProcedural",
            "suffix": ".procedural",
            "dimensions_m": [round(float(dims[0]), 3), round(float(dims[1]), 3), round(float(dims[2]), 3)],
            "procedural_kind": kind,
        }

    def place_procedural(self, output_role: str, room_id: str, kind: str, center: tuple[float, float], dims: tuple[float, float, float], *, yaw: float = 0.0, suffix: str | None = None, base_z: float = 0.0, supported_by: str | None = None, clearance: float = 0.04) -> dict[str, Any] | None:
        if strict_visible_procedural_block_enabled_v16_60(output_role):
            self.missing.append(f"strict_real_asset_required:{room_id}:{output_role}:{kind}")
            self.placement_warnings.append({
                "kind": "strict_real_asset_coverage_blocked_procedural",
                "room_id": room_id,
                "role": output_role,
                "procedural_kind": kind,
            })
            return None
        item = self.procedural_item(kind, dims)
        box = base.box_from(center, item, yaw, clearance=clearance)
        if self.collision_free(room_id, box, output_role, supported_by=supported_by):
            return self.add_entity(item, room_id, output_role, center, yaw, suffix=suffix, base_z=base_z, supported_by=supported_by, placement_box=box, pool_key=kind)
        self.missing.append(f"cannot_place_procedural:{room_id}:{kind}")
        return None

    def astra_generated_item(self, asset_id: str, dims: tuple[float, float, float], *, category: str, source: str = "AstraGeneratedAsset") -> dict[str, Any]:
        return {
            "asset_id": asset_id,
            "source": source,
            "category": category,
            "suffix": ".astra_generated",
            "dimensions_m": [round(float(dims[0]), 3), round(float(dims[1]), 3), round(float(dims[2]), 3)],
            "canonical_front_axis": "+Y",
        }

    def place_astra_coffee_table_slot(self, slot_id: str = "living_coffee_table") -> dict[str, Any] | None:
        if STRICT_REAL_ASSET_COVERAGE_ENABLED:
            self.missing.append(f"strict_real_asset_required:living:coffee_table:astra_generated")
            self.placement_warnings.append({
                "kind": "strict_real_asset_coverage_blocked_astra_placeholder",
                "slot_id": slot_id,
                "role": "coffee_table",
            })
            return None
        slot = self.slot_by_id.get(slot_id)
        if not slot:
            self.missing.append(f"missing_layout_slot:{slot_id}")
            return None
        asset_blend_path = os.environ.get("RHG_ASTRA_COFFEE_TABLE_BLEND")
        if not asset_blend_path or not Path(asset_blend_path).is_file():
            self.missing.append("missing_configured_astra_coffee_table_asset")
            return None
        dims_tuple = (1.05, 0.62, 0.40)
        item = self.astra_generated_item(
            "astra_generated:coffee_table_round_v1",
            dims_tuple,
            category="coffee table",
            source="AstraAssetGapWorkflow",
        )
        center = tuple(float(v) for v in slot.get("center_xy_m", [0.0, 0.0]))
        yaw = float(slot.get("yaw_deg", 0.0))
        box = base.box_from(center, item, yaw, clearance=0.018)
        if not self.collision_free(str(slot["room_id"]), box, "coffee_table", supported_by=None):
            self.missing.append(f"cannot_place_astra_coffee_table:{slot_id}")
            return None
        rec = self.add_entity(item, str(slot["room_id"]), "coffee_table", center, yaw, suffix="astra_low_coffee_table", base_z=0.0, supported_by=None, placement_box=box, pool_key="astra_generated:coffee_table")
        rec["item"].update({
            "asset_certified_role": "coffee_table",
            "asset_certification": "astra_gap_asset_v1",
            "real_asset_binding": "v16_2_astra_asset_gap_fill",
            "replaces_procedural_kind": "coffee_table",
            "layout_relation": "coffee_table_between_sofa_and_media",
            "visual_asset_contract": "true_low_coffee_table_not_side_table_not_nightstand",
            "tabletop_anchor_z_m": 0.405,
            "asset_generation_status": "api_503_fallback_local_script",
            "asset_blend_path": asset_blend_path,
        })
        return self.annotate_slot_entity(rec, slot)

    def place_kitchen_group(self, room_id: str = "kitchen") -> dict[str, Any] | None:
        # V9: kitchen layout is authored by the metric-layout slot contract, then
        # instantiated here. This prevents the earlier fridge-only / bathroom-sink
        # kitchen failure mode and keeps the work triangle auditable.
        counter = self.place_real_slot("kitchen_counter", role="cabinet", pool_key="kitchen_counter", suffix="real_counter_run", clearance=0.018, optional=True, replaced_kind="kitchen_counter")
        if counter:
            fit_kitchen_counter_record_to_slot_hint_v16_58(counter, self.slot_by_id.get("kitchen_counter"), clearance=0.018)
        if counter and kitchen_counter_run_length_v16_22(counter["item"]) < KITCHEN_COUNTER_MIN_RUN_M_V16_22:
            self.placement_warnings.append({
                "kind": "kitchen_counter_real_asset_too_short_replaced_by_fixed_run_v16_22",
                "entity_id": counter["entity_id"],
                "asset_id": counter["item"].get("asset_id"),
                "run_length_m": round(kitchen_counter_run_length_v16_22(counter["item"]), 4),
                "required_min_run_m": KITCHEN_COUNTER_MIN_RUN_M_V16_22,
            })
            self.remove_entity_v16_11(str(counter["entity_id"]), room_id)
            counter = None
        if not counter:
            counter = self.place_procedural_slot(
                "kitchen_counter",
                role="cabinet",
                kind="kitchen_counter",
                suffix="fixed_counter_run",
                clearance=0.0,
            )
        if counter:
            upper = self.place_functional_supported_slot_v16_22(
                "kitchen_upper_cabinet",
                role="cabinet",
                pool_key="kitchen_upper_cabinet",
                kind="kitchen_upper_cabinet",
                suffix="upper_wall_cabinet",
                base_z=1.38,
                supported_by=counter["entity_id"],
                clearance=0.0,
            )
            if upper:
                upper["item"]["layout_relation"] = "wall_mounted_upper_cabinets_above_counter_run"
            self.place_functional_supported_slot_v16_22(
                "kitchen_sink",
                role="sink",
                pool_key="sink",
                kind="kitchen_sink",
                suffix="integrated_sink",
                base_z=0.91,
                supported_by=counter["entity_id"],
            )
            self.place_functional_supported_slot_v16_22(
                "kitchen_cooktop",
                role="oven",
                pool_key="oven",
                kind="cooktop",
                suffix="cooktop",
                base_z=0.93,
                supported_by=counter["entity_id"],
            )
            self.place_functional_supported_slot_v16_22(
                "kitchen_range_hood",
                role="range_hood",
                pool_key="range_hood",
                kind="range_hood",
                suffix="range_hood",
                base_z=1.12,
                supported_by=counter["entity_id"],
            )
            counter["item"]["placement_side"] = self.slot_by_id.get("kitchen_counter", {}).get("wall_anchor")
            return counter
        room = base.room_by_id(self.plan, room_id)
        x0, y0, x1, y1 = b(room)
        side_order = self.side_candidates(room_id)
        # Fallback only if the contract slot cannot be instantiated.
        for side in side_order:
            if side in {"N", "S"}:
                length = max(1.55, min(x1 - x0 - 0.78, 3.15))
                if length > x1 - x0 - 0.34:
                    continue
                cx = (x0 + x1) / 2.0
                cy = y1 - 0.34 if side == "N" else y0 + 0.34
                dims_counter = (length, 0.62, 0.88)
                sink_center = (cx - length * 0.24, cy)
                cook_center = (cx + length * 0.24, cy)
            else:
                length = max(1.55, min(y1 - y0 - 0.78, 3.15))
                if length > y1 - y0 - 0.34:
                    continue
                cx = x1 - 0.34 if side == "E" else x0 + 0.34
                cy = (y0 + y1) / 2.0
                dims_counter = (0.62, length, 0.88)
                sink_center = (cx, cy - length * 0.24)
                cook_center = (cx, cy + length * 0.24)
            counter = self.place_procedural("cabinet", room_id, "kitchen_counter", (cx, cy), dims_counter, suffix="counter_run", clearance=0.03)
            if not counter:
                continue
            self.place_procedural("sink", room_id, "kitchen_sink", sink_center, (0.56, 0.42, 0.08), suffix="integrated_sink", base_z=0.91, supported_by=counter["entity_id"], clearance=0.01)
            self.place_procedural("oven", room_id, "cooktop", cook_center, (0.58, 0.42, 0.05), suffix="cooktop", base_z=0.93, supported_by=counter["entity_id"], clearance=0.01)
            hood = self.place_procedural("range_hood", room_id, "range_hood", cook_center, FIXED_ASSET_DIMS["range_hood"], yaw=SIDE_YAW.get(side, 0.0), suffix="range_hood", base_z=1.12, supported_by=counter["entity_id"], clearance=0.0)
            if hood:
                hood["item"]["placement_side"] = side
            counter["item"]["placement_side"] = side
            return counter
        return None

    def place_procedural_against_wall(self, role: str, room_id: str, kind: str, side_order: list[str], *, suffix: str | None = None, clearance: float = 0.035, inset: float = 0.44, long_dim: float = 0.92, depth: float = 0.44, height: float = 0.74) -> dict[str, Any] | None:
        room = base.room_by_id(self.plan, room_id)
        x0, y0, x1, y1 = b(room)
        for side in side_order:
            x, y, yaw = self.wall_anchor(room, side, inset=inset)
            if side in {"N", "S"}:
                dims = (long_dim, depth, height)
                centers = [(x, y), (x - 0.38, y), (x + 0.38, y), (x0 + 0.62, y), (x1 - 0.62, y)]
            else:
                dims = (depth, long_dim, height)
                centers = [(x, y), (x, y - 0.38), (x, y + 0.38), (x, y0 + 0.62), (x, y1 - 0.62)]
            item = self.procedural_item(kind, dims)
            for center in centers:
                clamped = base.clamp_center(room, item, yaw, center, margin=0.14)
                if clamped is None:
                    continue
                rec = self.place_procedural(role, room_id, kind, clamped, dims, yaw=yaw, suffix=suffix, clearance=clearance)
                if rec:
                    rec["item"]["placement_side"] = side
                    return rec
        return None

    def entity_visual_box(self, rec: dict[str, Any], clearance: float = 0.0) -> list[float]:
        item = rec["item"]
        center = tuple(float(v) for v in item["center_xy_m"])
        yaw = float(item.get("yaw_deg", 0.0))
        return base.box_from(center, item, yaw, clearance=clearance)

    def place_next_to_box(self, output_role: str, room_id: str, support: dict[str, Any], side: str, *, suffix: str | None = None, pool_key: str | None = None, clearance: float = 0.035, gap: float = 0.24, base_z: float = 0.0, layout_slot_id: str | None = None) -> dict[str, Any] | None:
        pkey = pool_key or output_role
        candidates = self.candidates(pkey, output_role)
        if not candidates:
            self.missing.append(f"no_pool:{pkey}->{output_role}")
            return None
        support_box = self.entity_visual_box(support, clearance=0.0)
        sx = (support_box[0] + support_box[2]) / 2.0
        sy = (support_box[1] + support_box[3]) / 2.0
        if side in {"N", "S"}:
            lateral_offsets = [0.0, -0.26, 0.26, -0.48, 0.48]
        else:
            lateral_offsets = [0.0, -0.22, 0.22, -0.42, 0.42]
        room = base.room_by_id(self.plan, room_id)
        collision_slot_id = layout_slot_id or (f"{room_id}_desk_chair" if suffix and "desk_chair" in suffix else None)
        for item in candidates:
            try:
                repaired = apply_asset_orientation_overlay(base.mod.repair_runtime(dict(item)), output_role, self.asset_orientation_overlay)
            except Exception as exc:
                self._record_asset_candidate_attempt_v16_101(
                    item=item,
                    output_role=output_role,
                    pool_key=pkey,
                    stage="runtime_prepare",
                    reason=f"{type(exc).__name__}:{exc}",
                )
                continue
            contract_yaw = CHAIR_SIDE_YAW.get(side, 0.0)
            yaw = asset_yaw_for_contract_yaw(repaired, contract_yaw)
            w, d = base.dims_xy(repaired, yaw)
            centers: list[tuple[float, float]] = []
            for off in lateral_offsets:
                if side == "S":
                    centers.append((sx + off, support_box[1] - gap - d / 2.0))
                elif side == "N":
                    centers.append((sx + off, support_box[3] + gap + d / 2.0))
                elif side == "W":
                    centers.append((support_box[0] - gap - w / 2.0, sy + off))
                else:
                    centers.append((support_box[2] + gap + w / 2.0, sy + off))
            for center in centers:
                clamped = base.clamp_center(room, repaired, yaw, center, margin=0.16)
                if clamped is None:
                    continue
                box = base.box_from(clamped, repaired, yaw, clearance=clearance)
                if self.collision_free(room_id, box, output_role, supported_by=None, slot_id=collision_slot_id):
                    try:
                        rec = self.add_entity(repaired, room_id, output_role, clamped, yaw, suffix=suffix, base_z=base_z, placement_box=box, pool_key=pkey)
                    except ValueError as exc:
                        if not str(exc).startswith("asset_admission_rejected:"):
                            raise
                        self._record_asset_candidate_attempt_v16_101(
                            item=repaired,
                            output_role=output_role,
                            pool_key=pkey,
                            stage="add_entity",
                            reason=str(exc),
                        )
                        break
                    rec["item"]["contract_yaw_deg"] = float(contract_yaw)
                    rec["item"]["placement_side"] = side
                    if not rec["item"].get("procedural_kind"):
                        rec["item"]["real_asset_binding"] = "v16_2_relative_pool_candidate"
                        rec["item"]["world_front_vector_xy"] = [round(v, 4) for v in world_front_vector_for_asset(rec["item"], yaw)]
                    return rec
        self.missing.append(f"cannot_place_next_to:{room_id}:{output_role}:{side}")
        return None

    def optional_place_next_to_box(self, *args, **kwargs):
        missing_len = len(self.missing)
        warnings_len = len(self.placement_warnings)
        rec = self.place_next_to_box(*args, **kwargs)
        if rec is None:
            del self.missing[missing_len:]
            del self.placement_warnings[warnings_len:]
        return rec

    def place_bedside_table_at_head_wall(self, room_id: str, bed: dict[str, Any], table_side: str, *, suffix: str, clearance: float = 0.005, gap: float = 0.07) -> dict[str, Any] | None:
        """Place a nightstand beside the bed but flush with the bed-head wall.

        The generic `place_next_to_box` puts side tables beside the bed's center.
        That is fine for a sofa/end-table relation, but wrong for beds: a real
        nightstand should sit near the headboard and usually share the same wall
        plane as the headboard.
        """
        bed_side = str(bed["item"].get("wall_anchor") or "")
        if bed_side not in {"N", "S", "E", "W"}:
            return None
        if table_side not in {"N", "S", "E", "W"}:
            return None
        room = base.room_by_id(self.plan, room_id)
        x0, y0, x1, y1 = b(room)
        bed_box = self.entity_visual_box(bed, clearance=0.0)
        contract_yaw = SIDE_YAW.get(bed_side, 0.0)
        pkey = "side_table"
        conditioned = room_conditioned_replaced_kind_asset_v16_20("bedside_table")
        previous_preferred = self._room_conditioned_preferred_asset_id
        self._room_conditioned_preferred_asset_id = (
            str(conditioned.get("asset_id"))
            if conditioned
            else None
        )
        try:
            candidates = self.candidates(pkey, "side_table")
        finally:
            self._room_conditioned_preferred_asset_id = previous_preferred
        if not candidates:
            return None
        for item in candidates:
            repaired = apply_asset_orientation_overlay(base.mod.repair_runtime(dict(item)), "side_table", self.asset_orientation_overlay)
            yaw = asset_yaw_for_role_contract_yaw(repaired, contract_yaw, "side_table")
            w, d = base.dims_xy(repaired, yaw)
            centers: list[tuple[float, float]] = []
            if bed_side == "E":
                cx = x1 - w / 2.0 - WALL_BACK_VISUAL_GAP_M
                if table_side == "S":
                    centers.append((cx, bed_box[1] - gap - d / 2.0))
                elif table_side == "N":
                    centers.append((cx, bed_box[3] + gap + d / 2.0))
            elif bed_side == "W":
                cx = x0 + w / 2.0 + WALL_BACK_VISUAL_GAP_M
                if table_side == "S":
                    centers.append((cx, bed_box[1] - gap - d / 2.0))
                elif table_side == "N":
                    centers.append((cx, bed_box[3] + gap + d / 2.0))
            elif bed_side == "N":
                cy = y1 - d / 2.0 - WALL_BACK_VISUAL_GAP_M
                if table_side == "W":
                    centers.append((bed_box[0] - gap - w / 2.0, cy))
                elif table_side == "E":
                    centers.append((bed_box[2] + gap + w / 2.0, cy))
            elif bed_side == "S":
                cy = y0 + d / 2.0 + WALL_BACK_VISUAL_GAP_M
                if table_side == "W":
                    centers.append((bed_box[0] - gap - w / 2.0, cy))
                elif table_side == "E":
                    centers.append((bed_box[2] + gap + w / 2.0, cy))
            for center in centers:
                visual_box = base.box_from(center, repaired, yaw, clearance=0.0)
                if visual_box[0] < x0 - 0.02 or visual_box[2] > x1 + 0.02 or visual_box[1] < y0 - 0.02 or visual_box[3] > y1 + 0.02:
                    continue
                box = base.box_from(center, repaired, yaw, clearance=clearance)
                if not self.collision_free(room_id, box, "side_table", supported_by=None):
                    continue
                rec = self.add_entity(repaired, room_id, "side_table", center, yaw, suffix=suffix, base_z=0.0, placement_box=box, pool_key=pkey)
                rec["item"].update({
                    "contract_yaw_deg": float(contract_yaw),
                    "placement_side": table_side,
                    "wall_anchor": bed_side,
                    "front_target_entity_id": bed["entity_id"],
                    "layout_relation": "nightstand_back_flush_with_bed_head_wall",
                    "real_asset_binding": "v16_2_bedside_head_wall",
                    "world_front_vector_xy": [round(v, 4) for v in world_front_vector_for_asset(rec["item"], yaw)],
                })
                if conditioned and str(rec["item"].get("asset_id") or "") == str(conditioned.get("asset_id") or ""):
                    rec["item"]["real_asset_binding"] = "v16_21_critical_asset_coverage"
                    rec["item"]["room_conditioned_retrieval_v16_19"] = dict(
                        conditioned.get("room_conditioned_retrieval_v16_19") or {}
                    )
                return rec
        return None

    def chair_rear_clearance_ok(self, room_id: str, chair_box: list[float], side: str, depth: float) -> tuple[bool, list[float]]:
        clear = chair_rear_clearance_box(chair_box, side, depth)
        room = base.room_by_id(self.plan, room_id)
        if not box_inside_room(room, clear, tol=0.02):
            return False, clear
        if any(box_overlap_area(clear, zone) > 0.01 for zone in self._door_zones.get(room_id, [])):
            return False, clear
        for other in self.occupied.get(room_id, []):
            if other["role"] in FLOOR_DECOR_ROLES | {"book", "cup", "vase", "lamp"}:
                continue
            if box_overlap_area(clear, other["box"]) > 0.025:
                return False, clear
        return True, clear

    def place_procedural_next_to_box(self, output_role: str, room_id: str, support: dict[str, Any], side: str, kind: str, *, suffix: str | None = None, clearance: float = 0.02, gap: float = 0.16, dims: tuple[float, float, float] = (0.42, 0.42, 0.72), rear_clearance_m: float = 0.0) -> dict[str, Any] | None:
        support_box = self.entity_visual_box(support, clearance=0.0)
        sx = (support_box[0] + support_box[2]) / 2.0
        sy = (support_box[1] + support_box[3]) / 2.0
        dx, dy, _ = dims
        lateral_offsets = [0.0, -0.18, 0.18, -0.32, 0.32]
        for off in lateral_offsets:
            if side == "S":
                center = (sx + off, support_box[1] - gap - dy / 2.0)
            elif side == "N":
                center = (sx + off, support_box[3] + gap + dy / 2.0)
            elif side == "W":
                center = (support_box[0] - gap - dx / 2.0, sy + off)
            else:
                center = (support_box[2] + gap + dx / 2.0, sy + off)
            yaw = CHAIR_SIDE_YAW.get(side, 0.0)
            if rear_clearance_m > 0.0:
                temp_item = self.procedural_item(kind, dims)
                candidate_box = base.box_from(center, temp_item, yaw, clearance=0.0)
                ok, clear_box = self.chair_rear_clearance_ok(room_id, candidate_box, side, rear_clearance_m)
                if not ok:
                    self.placement_warnings.append({
                        "kind": "dining_chair_rear_clearance_rejected",
                        "room_id": room_id,
                        "side": side,
                        "clearance_box_xy_m": [round(v, 3) for v in clear_box],
                        "required_m": rear_clearance_m,
                    })
                    continue
            rec = self.place_procedural(output_role, room_id, kind, center, dims, yaw=yaw, suffix=suffix, clearance=clearance)
            if rec:
                rec["item"]["placement_side"] = side
                if rear_clearance_m > 0.0:
                    rec["item"]["rear_clearance_required_m"] = round(rear_clearance_m, 3)
                return rec
        return None

    def place_desk_chair(self, room_id: str, desk: dict[str, Any]):
        desk_side = str(desk["item"].get("placement_side") or desk["item"].get("wall_anchor") or "")
        seat_side = OPPOSITE_SIDE.get(desk_side)
        if not seat_side:
            self.missing.append(f"cannot_place_desk_chair:no_front_side:{room_id}")
            return None
        self.sync_guest_desk_chair_slot_from_desk_slot_v16_21p(room_id, desk)
        # V16.2: use the asset library chair, but keep the deterministic desk-front
        # side and corrected canonical_front_axis yaw.
        conditioned_desk_chair = room_conditioned_replaced_kind_asset_v16_20("desk_chair")
        previous_preferred = self._room_conditioned_preferred_asset_id
        self._room_conditioned_preferred_asset_id = (
            str(conditioned_desk_chair.get("asset_id"))
            if isinstance(conditioned_desk_chair, dict) and conditioned_desk_chair.get("asset_id")
            else None
        )
        try:
            rec = self.place_next_to_box("dining_chair", room_id, desk, seat_side, suffix="real_desk_chair", pool_key="real_chair", clearance=0.002, gap=0.08, layout_slot_id=f"{room_id}_desk_chair")
        finally:
            self._room_conditioned_preferred_asset_id = previous_preferred
        if rec:
            slot = self.slot_by_id.get(f"{room_id}_desk_chair")
            if slot:
                rec = self.annotate_slot_entity(rec, slot) or rec
            rec["item"]["visual_asset_contract"] = "chair_with_seat_back_legs"
            rec["item"]["front_target_entity_id"] = desk.get("entity_id")
            rec["item"]["layout_relation"] = "guest_desk_chair_faces_guest_desk"
            if room_conditioned_source_slot_id_v16_25(rec["item"]) == "guest_desk_chair":
                rec["item"]["real_asset_binding"] = "v16_27_guest_frequency_asset_coverage"
            return rec
        rec = self.place_procedural_next_to_box("dining_chair", room_id, desk, seat_side, "desk_chair", suffix="fixed_compact_desk_chair", clearance=0.004, gap=0.08, dims=COMPACT_DESK_CHAIR_DIMS)
        if rec:
            slot = self.slot_by_id.get(f"{room_id}_desk_chair")
            if slot:
                rec = self.annotate_slot_entity(rec, slot) or rec
            rec["item"]["visual_asset_contract"] = "compact_procedural_chair_for_guest_desk_completeness"
            rec["item"]["front_target_entity_id"] = desk.get("entity_id")
            rec["item"]["layout_relation"] = "compact_desk_chair_faces_guest_desk"
            return rec
        self.missing.append(f"cannot_place_desk_chair:front_blocked:{room_id}:{seat_side}")
        return None

    def place_dining_chairs(self, room_id: str, table: dict[str, Any], max_chairs: int):
        ordered_sides = ["S", "N", "W", "E"]
        placed = []
        table_center = tuple(float(v) for v in table["item"].get("center_xy_m", [0.0, 0.0]))
        table_entity_id = str(table.get("entity_id", ""))
        conditioned_dining_chair = room_conditioned_replaced_kind_asset_v16_20("dining_chair")
        preferred_dining_chair_asset_id = (
            str(conditioned_dining_chair.get("asset_id"))
            if isinstance(conditioned_dining_chair, dict) and conditioned_dining_chair.get("asset_id")
            else None
        )

        def finalize_chair(rec: dict[str, Any]) -> None:
            rec["item"]["visual_asset_contract"] = rec["item"].get("visual_asset_contract") or "chair_with_seat_back_legs"
            chair_center = tuple(float(v) for v in rec["item"].get("center_xy_m", [0.0, 0.0]))
            dx = table_center[0] - chair_center[0]
            dy = table_center[1] - chair_center[1]
            dist = max(1e-6, math.hypot(dx, dy))
            target_vec = [round(dx / dist, 4), round(dy / dist, 4)]
            front_vec = world_front_vector_for_asset(rec["item"], float(rec["item"].get("yaw_deg", 0.0)))
            dot = front_vec[0] * target_vec[0] + front_vec[1] * target_vec[1]
            rec["item"].update({
                "front_target_entity_id": table_entity_id,
                "front_target_vector_xy": target_vec,
                "orientation_dot_to_target": round(float(dot), 4),
                "orientation_contract": "chair_seat_front_faces_dining_table",
            })

        failed_real_sides: list[tuple[int, str]] = []
        for idx, side in enumerate(ordered_sides, start=1):
            if len(placed) >= max_chairs:
                break
            missing_len = len(self.missing)
            previous_preferred = getattr(self, "_room_conditioned_preferred_asset_id", None)
            if preferred_dining_chair_asset_id:
                self._room_conditioned_preferred_asset_id = preferred_dining_chair_asset_id
            try:
                rec = self.place_next_to_box("dining_chair", room_id, table, side, suffix=f"real_ch{idx}", pool_key="real_dining_chair", clearance=0.01, gap=0.16)
            finally:
                self._room_conditioned_preferred_asset_id = previous_preferred
            if (
                rec
                and isinstance(conditioned_dining_chair, dict)
                and str(rec["item"].get("asset_id") or "") == str(conditioned_dining_chair.get("asset_id") or "")
            ):
                rec["item"]["room_conditioned_retrieval_v16_19"] = dict(
                    conditioned_dining_chair.get("room_conditioned_retrieval_v16_19") or {}
                )
                self.annotate_room_conditioned_record_v16_24(rec, conditioned_dining_chair)
            if rec:
                ok_clearance = True
                if rec["item"].get("placement_side") is None:
                    rec["item"]["placement_side"] = side
                if side in {"N", "S", "E", "W"}:
                    dining_room = base.room_by_id(self.plan, room_id)
                    clear_box = chair_rear_clearance_box(rec["box"], side, 0.45)
                    selected_required = 0.45
                    clearance_steps = dining_chair_rear_clearance_steps_v16_25(rec["item"])
                    for required in clearance_steps:
                        candidate_clear = chair_rear_clearance_box(rec["box"], side, required)
                        if box_inside_room(dining_room, candidate_clear, tol=0.02):
                            clear_box = candidate_clear
                            selected_required = required
                            ok_clearance = True
                            break
                    else:
                        ok_clearance = False
                    if ok_clearance:
                        rec["item"]["rear_clearance_required_m"] = round(selected_required, 3)
                        if selected_required < 0.45:
                            rec["item"]["compact_rear_clearance_v16_21"] = {
                                "reason": "tight_dining_room_preserve_real_chair_before_procedural_fallback",
                                "standard_required_m": 0.45,
                                "used_required_m": round(selected_required, 3),
                            }
                    if not ok_clearance:
                        self.placement_warnings.append({
                            "kind": "dining_chair_rear_clearance_rejected_after_real_asset",
                            "room_id": room_id,
                            "side": side,
                            "entity_id": rec["entity_id"],
                            "clearance_box_xy_m": [round(v, 3) for v in clear_box],
                            "required_m": min(clearance_steps),
                            "attempted_required_m": list(clearance_steps),
                        })
                        self.remove_entity_v16_11(str(rec["entity_id"]), room_id)
                        rec = None
            if rec is None:
                del self.missing[missing_len:]
                failed_real_sides.append((idx, side))
                continue
            finalize_chair(rec)
            placed.append(rec)

        minimum_visual_chairs = min(2, max_chairs)
        for idx, side in failed_real_sides:
            if len(placed) >= minimum_visual_chairs:
                break
            rec = None
            missing_len = len(self.missing)
            rec = self.place_procedural_next_to_box(
                "dining_chair",
                room_id,
                table,
                side,
                "dining_chair",
                suffix=f"slot_contract_fallback_dining_chair_{idx}",
                clearance=0.004,
                gap=0.14,
                dims=(0.42, 0.46, 0.82),
                rear_clearance_m=0.45,
            )
            if rec:
                rec["item"]["slot_contract_fallback_reason"] = "no_certified_real_dining_chair"
                rec["item"]["visual_asset_contract"] = "procedural_dining_chair_fallback_v16_17"
                rec["item"]["asset_semantic_contract_v16_17"] = {
                    "asset_id": rec["item"].get("asset_id"),
                    "primary_role": "dining_chair",
                    "allowed_roles": ["dining_chair"],
                    "forbidden_roles": ["armchair", "sofa", "stool", "desk_chair"],
                    "dimensions_m": rec["item"].get("dimensions_m"),
                    "front_axis": "+Y",
                    "front_axis_confidence": 1.0,
                    "morphology": {"has_backrest": True, "seat_height_m": 0.45},
                    "room_compatibility": ["dining"],
                    "certification": "certified",
                    "certification_source": "procedural_slot_fallback_v16_17",
                    "certification_confidence": 1.0,
                }
            else:
                del self.missing[missing_len:]
            if rec is None:
                compact_missing_len = len(self.missing)
                rec = self.place_procedural_next_to_box(
                    "dining_chair",
                    room_id,
                    table,
                    side,
                    "dining_chair",
                    suffix=f"compact_slot_contract_fallback_dining_chair_{idx}",
                    clearance=0.002,
                    gap=0.06,
                    dims=(0.38, 0.40, 0.80),
                    rear_clearance_m=0.20,
                )
                if rec:
                    rec["item"]["slot_contract_fallback_reason"] = "compact_minimum_two_dining_chairs"
                    rec["item"]["rear_clearance_required_m"] = 0.20
                    rec["item"]["visual_asset_contract"] = "compact_procedural_dining_chair_fallback_v16_17"
                    rec["item"]["asset_semantic_contract_v16_17"] = {
                        "asset_id": rec["item"].get("asset_id"),
                        "primary_role": "dining_chair",
                        "allowed_roles": ["dining_chair"],
                        "forbidden_roles": ["armchair", "sofa", "stool", "desk_chair"],
                        "dimensions_m": rec["item"].get("dimensions_m"),
                        "front_axis": "+Y",
                        "front_axis_confidence": 1.0,
                        "morphology": {"has_backrest": True, "seat_height_m": 0.45},
                        "room_compatibility": ["dining"],
                        "certification": "certified",
                        "certification_source": "compact_procedural_slot_fallback_v16_17",
                        "certification_confidence": 1.0,
                    }
                else:
                    del self.missing[compact_missing_len:]
            if rec:
                finalize_chair(rec)
                placed.append(rec)
        if len(placed) < 2:
            self.missing.append(f"cannot_place_minimum_visual_dining_chairs:{room_id}:{len(placed)}")
        return placed

    def wall_anchor(self, room: dict[str, Any], side: str, inset: float = 0.8) -> tuple[float, float, float]:
        x0, y0, x1, y1 = b(room)
        cx, cy = c(room)
        if side == "N":
            return cx, y1 - inset, 180
        if side == "S":
            return cx, y0 + inset, 0
        if side == "E":
            return x1 - inset, cy, 90
        return x0 + inset, cy, -90

    def side_candidates(self, room_id: str, primary_axis: str | None = None) -> list[str]:
        room = base.room_by_id(self.plan, room_id)
        w, d = dims(room)
        entrances = entrance_sides(self.plan, room_id)
        if primary_axis == "bed":
            order = ["N", "S"] if d >= w * 0.95 else ["E", "W"]
            # Prefer a bed wall away from the entrance.
            opposite = {"N": "S", "S": "N", "E": "W", "W": "E"}
            for s in list(entrances):
                if opposite.get(s) in order:
                    order = [opposite[s]] + [x for x in order if x != opposite[s]]
            order += [x for x in ["N", "S", "E", "W"] if x not in order]
            return order
        if w >= d:
            order = ["E", "W", "N", "S"]
        else:
            order = ["N", "S", "E", "W"]
        return [s for s in order if s not in entrances] + [s for s in order if s in entrances]

    def place_against_wall(self, role: str, room_id: str, side_order: list[str], *, suffix: str | None = None, clearance: float = 0.09, pool_key: str | None = None, inset: float = 0.85):
        room = base.room_by_id(self.plan, room_id)
        prefs: list[tuple[float, float]] = []
        yaw = 0.0
        for side in side_order:
            x, y, yaw = self.wall_anchor(room, side, inset=inset)
            x0, y0, x1, y1 = b(room)
            # Add along-wall offsets, still anchored to the chosen wall.
            if side in {"N", "S"}:
                prefs.extend([(x, y), (x - 0.45, y), (x + 0.45, y), (x0 + 0.8, y), (x1 - 0.8, y), (x0 + 1.25, y), (x1 - 1.25, y)])
            else:
                prefs.extend([(x, y), (x, y - 0.45), (x, y + 0.45), (x, y0 + 0.8), (x, y1 - 0.8), (x, y0 + 1.25), (x, y1 - 1.25)])
            rec = self.place(role, room_id, yaw, prefs, suffix=suffix, clearance=clearance, pool_key=pool_key)
            if rec:
                rec["item"]["placement_side"] = side
                return rec
            prefs.clear()
        return None

    def bedroom(self, room_id: str, *, primary: bool):
        room = base.room_by_id(self.plan, room_id)
        x0, y0, x1, y1 = b(room)
        cx, cy = c(room)
        area = max(0.0, (x1 - x0) * (y1 - y0))
        bed_slot = self.slot_by_id.get(f"{room_id}_bed", {})
        bed_kind = str(bed_slot.get("procedural_kind") or ("master_bed" if primary else "guest_bed"))
        bed = self.place_real_slot(f"{room_id}_bed", role="bed", pool_key="bed", suffix="real_bed", clearance=0.018, optional=True, replaced_kind=bed_kind)
        if not bed:
            bed = self.place_procedural_slot(f"{room_id}_bed", role="bed", kind=bed_kind, clearance=0.025)
        wardrobe = None
        wardrobe_missing_start = len(self.missing)
        if primary:
            wardrobe = self.place_real_slot(f"{room_id}_wardrobe", role="wardrobe", pool_key="wardrobe", suffix="real_wall_wardrobe", clearance=0.018, optional=True, replaced_kind="wardrobe")
            if not wardrobe:
                wardrobe = self.place_procedural_slot(f"{room_id}_wardrobe", role="wardrobe", kind="wardrobe", suffix="fixed_wall_wardrobe", clearance=0.025)
        else:
            wardrobe = None
        if primary and not wardrobe:
            del self.missing[wardrobe_missing_start:]
            slot = self.slot_by_id.get(f"{room_id}_wardrobe", {})
            compact_dims = FIXED_ASSET_DIMS["guest_wardrobe_compact"]
            bed_side = str((bed or {}).get("item", {}).get("wall_anchor", ""))
            bed_foot_side = OPPOSITE_SIDE.get(bed_side)
            wardrobe_retry_avoid = {
                side for side in (bed_side, bed_foot_side)
                if side in {"N", "S", "E", "W"}
            }
            try:
                compact_rule = choose_compact_wall_slot_strictly_avoiding_sides_v16_21p(
                    self.plan,
                    room_id,
                    avoid_sides=wardrobe_retry_avoid,
                    long_dim=compact_dims[0],
                    depth=compact_dims[1],
                    height=compact_dims[2],
                    offset_sign=-1.0 if primary else 1.0,
                )
                wx, wy, wyaw = compact_rule["center"]
                slot.update({
                    "center_xy_m": [round(float(wx), 3), round(float(wy), 3)],
                    "yaw_deg": round(float(wyaw), 3),
                    "wall_anchor": compact_rule["side"],
                    "dimensions_hint_m": [round(float(v), 3) for v in compact_dims],
                    "procedural_kind": "wardrobe_compact",
                    "relation": "compact_wardrobe_reselected_to_solid_wall_after_keepout_retry",
                })
            except Exception:
                pass
            center0 = tuple(float(v) for v in slot.get("center_xy_m", [cx, cy]))
            yaw0 = float(slot.get("yaw_deg", 0.0))
            side0 = str(slot.get("wall_anchor", ""))
            retry_centers = [center0]
            if side0 in {"E", "W"}:
                retry_centers += [(center0[0], max(y0 + 0.62, center0[1] - 0.34)), (center0[0], min(y1 - 0.62, center0[1] + 0.34))]
            elif side0 in {"N", "S"}:
                retry_centers += [(max(x0 + 0.62, center0[0] - 0.34), center0[1]), (min(x1 - 0.62, center0[0] + 0.34), center0[1])]
            for idx, retry_center in enumerate(retry_centers, start=1):
                rec = self.place_procedural("wardrobe", room_id, "wardrobe_compact", retry_center, compact_dims, yaw=yaw0, suffix=f"fixed_wall_wardrobe_compact{idx}", clearance=0.012)
                if rec:
                    wardrobe = self.annotate_slot_entity(rec, slot)
                    wardrobe["item"]["layout_relation"] = "compact_wardrobe_back_against_wall_after_keepout_retry"
                    break
        vanity = None
        if primary and f"{room_id}_vanity" in self.slot_by_id:
            vanity = self.place_real_slot(
                f"{room_id}_vanity",
                role="desk",
                pool_key="bedroom_desk",
                suffix="real_bed_foot_vanity",
                clearance=0.012,
                optional=True,
                replaced_kind="vanity_table",
            )
            if not vanity:
                vanity = self.place_procedural_slot(
                    f"{room_id}_vanity",
                    role="desk",
                    kind="vanity_table",
                    suffix="fixed_bed_foot_vanity",
                    clearance=0.012,
                )
            if vanity:
                vanity["item"]["layout_relation"] = "vanity_table_at_bed_foot_wall"
        if primary and f"{room_id}_television" in self.slot_by_id:
            tv = self.place_real_slot_exact_center_v16_22(
                f"{room_id}_television",
                role="television",
                pool_key="television",
                suffix="real_bed_foot_wall_mounted_tv",
                base_z=1.18,
                supported_by=(vanity or {}).get("entity_id"),
                clearance=0.0,
                replaced_kind="television",
            )
            if not tv:
                tv = self.place_procedural_slot(
                    f"{room_id}_television",
                    role="television",
                    kind="television",
                    suffix="fixed_bed_foot_wall_mounted_tv",
                    base_z=1.18,
                    supported_by=(vanity or {}).get("entity_id"),
                    clearance=0.0,
                )
            if not tv and not STRICT_REAL_ASSET_COVERAGE_ENABLED:
                slot = self.slot_by_id.get(f"{room_id}_television", {})
                dims_hint = slot.get("dimensions_hint_m") or (1.12, 0.08, 0.64)
                dims_tuple = tuple(float(v) for v in dims_hint)
                center = tuple(float(v) for v in slot.get("center_xy_m", [cx, cy]))
                yaw = float(slot.get("yaw_deg", 0.0))
                item = self.procedural_item("television", dims_tuple)
                box = base.box_from(center, item, yaw, clearance=0.0)
                tv = self.add_entity(
                    item,
                    room_id,
                    "television",
                    center,
                    yaw,
                    suffix="fixed_bed_foot_wall_mounted_tv_bypass",
                    base_z=1.18,
                    supported_by=(vanity or {}).get("entity_id"),
                    placement_box=box,
                    pool_key="television",
                )
                tv["item"]["contract_yaw_deg"] = yaw
                tv["item"]["wall_mounted_collision_bypass_v16_21p"] = True
                tv = self.annotate_slot_entity(tv, slot) or tv
            if tv:
                tv["item"]["layout_relation"] = "wall_mounted_tv_at_bed_foot"
        # Nightstands are optional and are added only where the bed's measured box leaves enough side clearance.
        side_records = []
        if bed and primary:
            bb = bed["box"]
            bed_side = str(bed["item"].get("wall_anchor", ""))
            if bed_side in {"N", "S"}:
                left_clear = bb[0] - x0
                right_clear = x1 - bb[2]
                if left_clear >= 0.48:
                    side_records.append(self.place_bedside_table_at_head_wall(room_id, bed, "W", suffix="real_left_nightstand", clearance=0.005, gap=0.07))
                if right_clear >= 0.48:
                    side_records.append(self.place_bedside_table_at_head_wall(room_id, bed, "E", suffix="real_right_nightstand", clearance=0.005, gap=0.07))
            else:
                low_clear = bb[1] - y0
                high_clear = y1 - bb[3]
                if low_clear >= 0.48:
                    side_records.append(self.place_bedside_table_at_head_wall(room_id, bed, "S", suffix="real_low_nightstand", clearance=0.005, gap=0.07))
                if high_clear >= 0.48:
                    side_records.append(self.place_bedside_table_at_head_wall(room_id, bed, "N", suffix="real_high_nightstand", clearance=0.005, gap=0.07))
        for idx, rec in enumerate([r for r in side_records if r][:2]):
            # Use a verified table-lamp asset when available; otherwise prefer a
            # controlled procedural bedside lamp over a misleading small object.
            if rec:
                lamp = self.place_real_on_support("lamp", room_id, rec, pool_key="table_lamp", suffix=f"real_bedside_lamp{idx+1}", local_offset=(0.0, 0.0), clearance=0.002, replaced_kind="bedside_lamp")
                if not lamp:
                    lamp = self.place_procedural_on_support(
                        "lamp",
                        room_id,
                        rec,
                        "bedside_lamp",
                        suffix=f"fixed_bedside_lamp{idx+1}",
                        local_offset=(0.0, 0.0),
                        dims=(0.18, 0.18, 0.42),
                        clearance=0.002,
                    )
                    if lamp:
                        lamp["item"]["v16_16_bedside_lamp_binding"] = "procedural_after_strict_table_lamp_filter"
        if area >= 10.5:
            self.place_rug(room_id, [(cx, cy)], suffix="bedroom")
        if area >= 11.0 and primary:
            self.optional_place("plant", room_id, 0, [(x1 - 0.55, y0 + 0.55), (x0 + 0.55, y0 + 0.55)], clearance=0.05)
        if not primary:
            current_desk_side = str(self.slot_by_id.get(f"{room_id}_desk", {}).get("wall_anchor") or "")
            self.reselect_guest_desk_slot_from_actual_bed(room_id, bed, preferred_side=current_desk_side)
            desk_missing_start = len(self.missing)
            desk_slot = self.slot_by_id.get(f"{room_id}_desk", {})
            desk_kind = str(desk_slot.get("procedural_kind") or "bedroom_desk")
            desk_suffix = "fixed_compact_wall_desk" if desk_kind == "bedroom_desk_compact" else "fixed_wall_desk"
            desk = self.place_real_slot(
                f"{room_id}_desk",
                role="desk",
                pool_key="bedroom_desk",
                suffix=desk_suffix.replace("fixed_", "real_", 1),
                clearance=0.012,
                optional=True,
                replaced_kind=desk_kind,
            )
            if not desk:
                desk = self.place_procedural_slot(f"{room_id}_desk", role="desk", kind=desk_kind, suffix=desk_suffix, clearance=0.012)
            if not desk:
                del self.missing[desk_missing_start:]
                desk = self.place_compact_guest_desk_fallback(room_id, bed, preferred_side=current_desk_side)
            if not desk:
                self.semantic_warnings.append({"kind": "optional_guest_desk_not_placed_after_clearance_filter", "room_id": room_id})
            else:
                desk_clearance_failure = self.guest_desk_front_clearance_blocked_v16_21p(room_id, desk, bed)
                if desk_clearance_failure:
                    self.remove_entity_v16_11(str(desk.get("entity_id")), room_id)
                    self.semantic_warnings.append({
                        **desk_clearance_failure,
                        "kind": "remove_optional_guest_desk_front_clearance_blocked_after_projection",
                        "removed_entity_id": desk.get("entity_id"),
                    })
                    desk = None
                    desk = self.place_compact_guest_desk_fallback(room_id, bed, preferred_side=current_desk_side)
                    if desk:
                        desk["item"]["compact_retry_after_front_clearance_removal_v16_88"] = {
                            "removed_entity_id": desk_clearance_failure.get("entity_id"),
                            "blocked_by_role": desk_clearance_failure.get("blocked_by_role"),
                            "reason": "full_real_desk_failed_post_projection_front_clearance",
                        }
            bookcase_missing_start = len(self.missing)
            bookcase = self.place_certified_slot(f"{room_id}_bookcase", role="cabinet", suffix="certified_wall_bookcase", clearance=0.018, optional=True)
            if not bookcase:
                bookcase = self.place_real_slot(f"{room_id}_bookcase", role="cabinet", pool_key="cabinet", suffix="real_wall_bookcase", clearance=0.018, optional=True, replaced_kind="bookcase")
            if not bookcase:
                del self.missing[bookcase_missing_start:]
                bookcase = self.place_secondary_storage_clear_of_guest_desk_v16_21p(
                    room_id,
                    f"{room_id}_bookcase",
                    role="cabinet",
                    kind="bookcase",
                    compact_kind="bookcase",
                    compact_dims=(0.52, 0.26, 1.45),
                    desk=desk,
                    suffix="fixed_compact_wall_bookcase",
                )
            if not bookcase:
                self.semantic_warnings.append({"kind": "secondary_bookcase_not_placed_after_clearance_filter", "room_id": room_id})
            guest_wardrobe_missing_start = len(self.missing)
            guest_wardrobe = self.place_real_slot(f"{room_id}_wardrobe", role="wardrobe", pool_key="wardrobe", suffix="real_secondary_wall_wardrobe", clearance=0.018, optional=True, replaced_kind="wardrobe")
            if not guest_wardrobe:
                guest_wardrobe = self.place_procedural_slot(f"{room_id}_wardrobe", role="wardrobe", kind="wardrobe", suffix="fixed_secondary_wall_wardrobe", clearance=0.018)
            if guest_wardrobe and desk and self.guest_desk_front_clearance_blocked_v16_21p(room_id, desk, bed):
                self.remove_entity_v16_11(str(guest_wardrobe.get("entity_id")), room_id)
                guest_wardrobe = None
            if not guest_wardrobe:
                del self.missing[guest_wardrobe_missing_start:]
                guest_wardrobe = self.place_secondary_storage_clear_of_guest_desk_v16_21p(
                    room_id,
                    f"{room_id}_wardrobe",
                    role="wardrobe",
                    kind="wardrobe",
                    compact_kind="wardrobe_compact",
                    compact_dims=FIXED_ASSET_DIMS["guest_wardrobe_compact"],
                    desk=desk,
                    suffix="fixed_secondary_compact_wall_wardrobe",
                )
            if not guest_wardrobe and bookcase:
                del self.missing[guest_wardrobe_missing_start:]
                self.remove_entity_v16_11(str(bookcase.get("entity_id")), room_id)
                self.placement_warnings.append({
                    "kind": "remove_optional_bookcase_to_fit_required_guest_wardrobe_v16_88",
                    "room_id": room_id,
                    "removed_entity_id": bookcase.get("entity_id"),
                    "reason": "required_secondary_bedroom_storage_priority",
                })
                bookcase = None
                guest_wardrobe = self.place_secondary_storage_clear_of_guest_desk_v16_21p(
                    room_id,
                    f"{room_id}_wardrobe",
                    role="wardrobe",
                    kind="wardrobe",
                    compact_kind="wardrobe_compact",
                    compact_dims=FIXED_ASSET_DIMS["guest_wardrobe_compact"],
                    desk=desk,
                    suffix="fixed_secondary_compact_wall_wardrobe_after_bookcase_removal",
                )
                if guest_wardrobe:
                    guest_wardrobe["item"]["required_storage_displaced_optional_bookcase_v16_88"] = True
            if not guest_wardrobe:
                self.semantic_warnings.append({"kind": "secondary_wardrobe_not_placed_after_clearance_filter", "room_id": room_id})
            if desk:
                self.place_desk_chair(room_id, desk)
                # No hanging/table lamp asset on the desk in V14. Add only book/cup tabletop detail.
                self.place_book_on_support(room_id, desk, suffix="desk_book", local_offset=(0.16, 0.03))
                self.place_real_on_support("cup", room_id, desk, pool_key="cup", suffix="desk_cup", local_offset=(-0.12, 0.0), clearance=0.0, replaced_kind="table_cup")


    def build(self) -> tuple[list[dict[str, Any]], list[str], list[dict[str, Any]]]:
        k = base.room_by_id(self.plan, "kitchen")
        d = base.room_by_id(self.plan, "dining")
        bath = base.room_by_id(self.plan, "bath")
        l = base.room_by_id(self.plan, "living")
        ba = base.room_by_id(self.plan, "balcony")
        kx0, ky0, kx1, ky1 = b(k)
        dx0, dy0, dx1, dy1 = b(d)
        bx0, by0, bx1, by1 = b(bath)
        lx0, ly0, lx1, ly1 = b(l)
        bax0, bay0, bax1, bay1 = b(ba)
        kc = c(k); dc = c(d); lc = c(l); bac = c(ba)
        kw, kd = dims(k)
        lw, ld = dims(l)

        # Kitchen: generate a semantically correct counter run first. The previous
        # global sink/oven/cabinet pools mixed bathroom basins, rice cookers and filing
        # cabinets into kitchens; V8 keeps the kitchen system procedural and auditable.
        kitchen_counter = self.place_kitchen_group("kitchen")
        if not self.place_real_slot("kitchen_refrigerator", role="refrigerator", pool_key="upright_refrigerator", suffix="real_fridge_wallface", clearance=0.018, optional=True, replaced_kind="refrigerator"):
            self.place_procedural_slot("kitchen_refrigerator", role="refrigerator", kind="refrigerator", suffix="fixed_fridge_wallface", clearance=0.035)
        if kitchen_counter:
            self.place_real_on_support("cup", "kitchen", kitchen_counter, pool_key="cup", suffix="counter_bowl", local_offset=(-0.18, 0.06), clearance=0.0, replaced_kind="small_bowl")
            self.place_real_on_support("vase", "kitchen", kitchen_counter, pool_key="vase", suffix="counter_decor", local_offset=(0.18, -0.06), clearance=0.0, replaced_kind="small_bowl")

        # Dining: table location comes from the V9 2D contract; chairs remain relative to the table.
        # V15.3: dining uses the fixed slot-size table. Library dining assets can
        # be 1.8-1.9 m long while the RPLAN dining bay is only ~2.3 m wide, which
        # pushes chairs through exterior walls.
        table = self.place_real_slot("dining_table", role="dining_table", pool_key="dining_table_real", suffix="real_dining_table", clearance=0.018, optional=True, replaced_kind="dining_table")
        if not table:
            table = self.place_procedural("dining_table", "dining", "dining_table", dc, (1.05, 0.70, 0.74), yaw=0.0, suffix="compact_fixed_dining_table", clearance=0.02)
        if table:
            dining_area = max(0.0, (dx1 - dx0) * (dy1 - dy0))
            max_chairs = 4 if dining_area >= 8.0 else 2
            placed_chairs = self.place_dining_chairs("dining", table, max_chairs=max_chairs)
            seat_count = len(placed_chairs)
            for spec in compact_dining_tableware_plan(seat_count):
                self.place_procedural_on_support(
                    str(spec["role"]),
                    "dining",
                    table,
                    str(spec["kind"]),
                    suffix=str(spec["suffix"]),
                    local_offset=tuple(spec["local_offset"]),  # type: ignore[arg-type]
                    dims=tuple(spec["dims"]),  # type: ignore[arg-type]
                    clearance=0.0,
                )
            self.place_procedural_on_support("vase", "dining", table, "small_bowl", suffix="centerpiece_bowl", local_offset=(0.0, 0.0), dims=(0.13, 0.09, 0.08), clearance=0.0)
        self.place_rug("dining", [dc], suffix="dining")

        # Bathroom: fixed procedural fixtures keep their wall side/front side
        # aligned to the slot. The scan toilet/sink axes read as off-wall in
        # inspection views even when their metadata box passed.
        bath_toilet = self.place_real_slot("bath_toilet", role="toilet", pool_key="toilet", suffix="real_toilet_wallface", clearance=0.018, optional=True, replaced_kind="toilet")
        if not bath_toilet:
            bath_toilet = self.place_procedural_slot("bath_toilet", role="toilet", kind="toilet", suffix="fixed_toilet_wallface", clearance=0.025)
        bath_room_short_side = min(max(0.0, bx1 - bx0), max(0.0, by1 - by0))
        if bath_room_short_side < 1.85:
            bath_sink = self.place_real_slot_exact_center_v16_22(
                "bath_sink",
                role="sink",
                pool_key="bath_sink",
                suffix="real_bath_sink_wallface",
                clearance=0.010,
                replaced_kind="bath_sink",
            )
        else:
            bath_sink = self.place_real_slot("bath_sink", role="sink", pool_key="bath_sink", suffix="real_bath_sink_wallface", clearance=0.018, optional=True, replaced_kind="bath_sink")
        if not bath_sink:
            bath_sink = self.place_procedural_slot_exact_center_v16_22("bath_sink", role="sink", kind="bath_sink", suffix="fixed_bath_sink_wallface", clearance=0.0)
        if "bath_bathtub" in self.slot_by_id:
            wet_missing_len = len(self.missing)
            tub = self.place_real_slot_exact_center_v16_22(
                "bath_bathtub",
                role="bathtub",
                pool_key="bathtub",
                suffix="real_bathtub",
                clearance=0.018,
                replaced_kind="bathtub",
            )
            if tub is None:
                tub = self.place_procedural_slot("bath_bathtub", role="bathtub", kind="bathtub", suffix="fixed_bathtub", clearance=0.0)
            if tub is None:
                tub = self.place_compact_wet_fixture_slot("bath_bathtub")
            if tub is not None:
                del self.missing[wet_missing_len:]
        else:
            wet_missing_len = len(self.missing)
            shower = self.place_real_slot_exact_center_v16_22(
                "bath_shower",
                role="shower",
                pool_key="shower",
                suffix="real_shower",
                clearance=0.018,
                replaced_kind="shower_stall",
            )
            if shower is None:
                shower = self.place_procedural_slot_exact_center_v16_22("bath_shower", role="shower", kind="shower_stall", suffix="fixed_shower", clearance=0.0)
            if shower is None and "bath_shower" in self.slot_by_id:
                miss_len = len(self.missing)
                slot = self.slot_by_id["bath_shower"]
                dims_hint = tuple(float(v) for v in (slot.get("dimensions_hint_m") or [0.74, 0.74, 1.85]))
                shower = self.place_procedural("shower", "bath", "shower_stall", tuple(float(v) for v in slot["center_xy_m"]), dims_hint, yaw=float(slot.get("yaw_deg", 0.0)), suffix="compact_fixed_shower", clearance=0.0)
                if shower:
                    shower = self.annotate_slot_entity(shower, slot)
                    del self.missing[miss_len:]
            if shower is None:
                shower = self.place_compact_wet_fixture_slot("bath_shower")
            if shower is not None:
                del self.missing[wet_missing_len:]
        bath_mirror = self.place_real_slot("bath_mirror", role="mirror", pool_key="mirror", suffix="real_mirror", base_z=1.05, supported_by=(bath_sink or {}).get("entity_id"), clearance=0.0, optional=False, prefer_certified=False, replaced_kind="mirror")
        if not bath_mirror:
            if not STRICT_REAL_ASSET_COVERAGE_ENABLED:
                bath_mirror = self.place_procedural_slot_exact_center_v16_22(
                    "bath_mirror",
                    role="mirror",
                    kind="mirror",
                    suffix="fixed_wall_mirror",
                    base_z=1.05,
                    supported_by=(bath_sink or {}).get("entity_id"),
                    clearance=0.0,
                )
                if bath_mirror:
                    bath_mirror["item"]["layout_relation"] = "bath_mirror_above_sink"
        bath_counter_detail = self.place_procedural_on_support(
            "cup",
            "bath",
            bath_sink,
            "bath_counter_bottle",
            suffix="fixed_bath_counter_bottle",
            local_offset=(0.10, 0.02),
            dims=(0.08, 0.08, 0.16),
            clearance=0.0,
        )
        if bath_counter_detail:
            bath_counter_detail["item"]["layout_relation"] = "small_bath_counter_detail_on_vanity_sink"

        self.bedroom("master", primary=True)

        # Living: V9 uses a 2D media-group contract first, then enriches around it.
        self.place_real_slot("living_rug", role="rug", pool_key="rug", suffix="real_living_rug", clearance=0.0, optional=True, replaced_kind="rug") or self.place_procedural_slot("living_rug", role="rug", kind="rug", suffix="fixed_living_rug", clearance=0.0)
        media = self.place_real_slot("living_media_console", role="cabinet", pool_key="media_console", suffix="real_media_console", clearance=0.018, optional=True, replaced_kind="media_console")
        sofa = self.place_real_slot("living_sofa", role="sofa", pool_key="sofa", suffix="real_sofa", clearance=0.035, optional=True, replaced_kind="sofa")
        coffee = None
        living_area = max(0.0, (lx1 - lx0) * (ly1 - ly0))
        if not sofa:
            slot = self.slot_by_id.get("living_sofa")
            if slot:
                sofa = self.place_procedural("sofa", "living", "sofa", tuple(float(v) for v in slot["center_xy_m"]), (1.45, 0.70, 0.78), yaw=float(slot.get("yaw_deg", 0.0)), suffix="compact_fixed_sofa", clearance=0.02)
        if not media:
            slot = self.slot_by_id.get("living_media_console")
            if slot:
                media_dims_hint = tuple(float(v) for v in (slot.get("dimensions_hint_m") or COMPACT_MEDIA_CONSOLE_DIMS))
                media = self.place_wall_flush_procedural_slot(
                    "living_media_console",
                    role="cabinet",
                    kind="media_console",
                    dims=media_dims_hint,
                    suffix="compact_fixed_media_console",
                    clearance=0.0,
                )
        self.recenter_slot_between_entities("living_coffee_table", "living", sofa, media)
        coffee = self.place_real_slot("living_coffee_table", role="coffee_table", pool_key="coffee_table", suffix="real_low_coffee_table", clearance=0.018, optional=True, replaced_kind="coffee_table")
        if not coffee:
            coffee = self.place_real_coffee_table_gap_slot_v16_58("living_coffee_table", sofa=sofa, media=media)
        if not coffee:
            miss_len = len(self.missing)
            coffee = self.place_astra_coffee_table_slot("living_coffee_table")
            if coffee:
                del self.missing[miss_len:]
        if not coffee:
            if sofa and media:
                sc = sofa["item"]["center_xy_m"]; mc = media["item"]["center_xy_m"]
                coffee_pref = [((float(sc[0]) + float(mc[0])) / 2.0, (float(sc[1]) + float(mc[1])) / 2.0), lc]
            else:
                coffee_pref = [lc]
            miss_len = len(self.missing)
            coffee = self.place_procedural("coffee_table", "living", "coffee_table", coffee_pref[0], (0.82, 0.50, 0.42), yaw=0.0, suffix="procedural_low_coffee_table", clearance=0.02)
            if not coffee:
                coffee = self.place_procedural("coffee_table", "living", "coffee_table", coffee_pref[0], (0.58, 0.38, 0.38), yaw=0.0, suffix="compact_procedural_low_coffee_table", clearance=0.0)
            if coffee:
                slot = self.slot_by_id.get("living_coffee_table")
                if slot:
                    coffee = self.annotate_slot_entity(coffee, slot)
                del self.missing[miss_len:]
        if living_area >= 14.0:
            self.optional_place("side_table", "living", 0, [(lx1 - 0.75, ly0 + 0.85), (lx1 - 0.75, ly1 - 0.9), (lx0 + 0.75, ly1 - 0.9)], clearance=0.06)
            self.placement_warnings.append({"kind": "optional_floor_lamp_skipped_to_avoid_sofa_overlap", "room_id": "living"})
        # V14.7: living plants are no longer optional random assets. They are
        # visible procedural potted plants, placed from corner candidates and audited.
        visible_plant_target = 2 if living_area >= 16.0 else 1
        visible_plant_candidates = [
            (lx0 + 0.58, ly0 + 0.58),
            (lx1 - 0.58, ly0 + 0.58),
            (lx0 + 0.58, ly1 - 0.58),
            (lx1 - 0.58, ly1 - 0.58),
            (lx0 + 1.05, ly0 + 0.58),
            (lx1 - 1.05, ly0 + 0.58),
            (lx0 + 0.58, ly1 - 1.05),
            (lx1 - 0.58, ly1 - 1.05),
        ]
        placed_visible_plants = 0
        for idx, plant_center in enumerate(visible_plant_candidates, start=1):
            if placed_visible_plants >= visible_plant_target:
                break
            missing_len = len(self.missing)
            rec = self.optional_place("plant", "living", 0.0, [plant_center], pool_key="plant", suffix=f"real_visible_living_plant_{idx}", clearance=0.018)
            if rec:
                self.mark_real_replacement(rec, "potted_plant_visible")
                rec["item"]["visual_requirement"] = "living_green_plant_visible_in_render"
                placed_visible_plants += 1
            else:
                del self.missing[missing_len:]
        if placed_visible_plants == 0 and coffee:
            miss_len = len(self.missing)
            rec = self.place_real_on_support("plant", "living", coffee, pool_key="plant", suffix="visible_tabletop_living_plant", local_offset=(0.22, 0.10), clearance=0.0, replaced_kind="potted_plant_visible")
            if rec:
                rec["item"]["visual_requirement"] = "living_green_plant_visible_in_render"
                placed_visible_plants += 1
                del self.missing[miss_len:]
        if placed_visible_plants == 0 and media:
            miss_len = len(self.missing)
            rec = self.place_real_on_support("plant", "living", media, pool_key="plant", suffix="visible_media_top_living_plant", local_offset=(0.52, 0.05), clearance=0.0, replaced_kind="potted_plant_visible")
            if rec:
                rec["item"]["visual_requirement"] = "living_green_plant_visible_in_render"
                placed_visible_plants += 1
                del self.missing[miss_len:]
        if placed_visible_plants == 0:
            self.missing.append("cannot_place_visible_living_plant")
        if media:
            tv = self.place_real_on_support("television", "living", media, pool_key="television", suffix="real_tv_panel", local_offset=(0.0, 0.035), clearance=0.0, replaced_kind="television")
            if tv:
                tv_slot = self.slot_by_id.get("living_television")
                if tv_slot:
                    tv = self.annotate_slot_entity(tv, tv_slot) or tv
                tv["item"]["wall_anchor"] = media["item"].get("wall_anchor")
                tv["item"]["placement_side"] = media["item"].get("wall_anchor")
                tv["item"]["layout_relation"] = "tv_panel_centered_on_media_console"
            elif "living_television" in self.slot_by_id:
                self.place_procedural_slot(
                    "living_television",
                    role="television",
                    kind="television",
                    suffix="fixed_tv_panel",
                    base_z=1.18,
                    supported_by=media["entity_id"],
                    clearance=0.0,
                )
        if coffee:
            self.place_book_on_support("living", coffee, suffix="coffee_book", local_offset=(-0.16, 0.03))
            self.place_real_on_support("cup", "living", coffee, pool_key="cup", suffix="coffee_cup", local_offset=(0.16, -0.03), clearance=0.0, replaced_kind="table_cup")
            self.place_real_on_support("vase", "living", coffee, pool_key="vase", suffix="coffee_vase", local_offset=(0.02, 0.14), clearance=0.0, replaced_kind="small_bowl")

        self.bedroom("guest", primary=False)

        balcony_area = max(0.0, (bax1 - bax0) * (bay1 - bay0))
        balcony_short_side = min(max(0.0, bax1 - bax0), max(0.0, bay1 - bay0))
        balcony_is_passage = balcony_short_side < NARROW_BALCONY_SHORT_SIDE_M
        patio_table = None
        if not balcony_is_passage:
            patio_table = self.optional_place("side_table", "balcony", 0, [bac], clearance=0.06)
        if (not balcony_is_passage) and balcony_area >= 3.2:
            self.optional_place("armchair", "balcony", 90, [(bac[0] - 0.75, bac[1])], pool_key="armchair", suffix="real_balcony_armchair", clearance=0.03)
        if not self.place_slot("balcony_plant", clearance=0.03, optional=True):
            self.place("plant", "balcony", 0, [(bax0 + 0.42, bay0 + 0.42), (bax0 + 0.42, bay1 - 0.42), (bax1 - 0.42, bay1 - 0.42), (bax1 - 0.42, bay0 + 0.42), bac], clearance=0.03)
        if balcony_area >= 3.8:
            self.optional_place("plant", "balcony", 0, [(bax1 - 0.45, bay1 - 0.45), (bax1 - 0.45, bay0 + 0.45)], clearance=0.05)
        if patio_table:
            self.place_real_on_support("cup", "balcony", patio_table, pool_key="cup", suffix="patio_cup", local_offset=(0.0, 0.0), clearance=0.0, replaced_kind="table_cup")
        return self.entities, self.missing, self.placement_warnings

    def validate_layout(self) -> dict[str, Any]:
        door_blockers = []
        for room_id, items in self.occupied.items():
            for occ in items:
                role = occ["role"]
                if role in FLOOR_DECOR_ROLES or role in {"book", "cup", "vase"}:
                    continue
                for zone in self._door_zones.get(room_id, []):
                    ia = base.box_area(base.intersection(occ["box"], zone))
                    if ia > 0.045:
                        door_blockers.append({"room_id": room_id, "entity_id": occ["entity_id"], "role": role, "overlap_area_m2": round(ia, 3)})
        wall_relation_warnings = []
        for room_id, items in self.occupied.items():
            rb = b(base.room_by_id(self.plan, room_id))
            for occ in items:
                if occ["role"] not in {"bed", "wardrobe", "sofa", "cabinet", "desk"}:
                    continue
                bb = occ["box"]
                dist = min(abs(bb[0] - rb[0]), abs(bb[2] - rb[2]), abs(bb[1] - rb[1]), abs(bb[3] - rb[3]))
                if dist > 0.55:
                    wall_relation_warnings.append({"room_id": room_id, "entity_id": occ["entity_id"], "role": occ["role"], "nearest_wall_distance_m": round(dist, 3)})
        functional_overlaps = []
        for room_id, items in self.occupied.items():
            solid = [it for it in items if it["role"] not in FLOOR_DECOR_ROLES and it["role"] not in {"book", "cup", "vase", "lamp"}]
            for i, a in enumerate(solid):
                for bb in solid[i + 1:]:
                    if a["entity_id"] == bb["entity_id"]:
                        continue
                    if a["item"].get("supported_by_entity_id") == bb["entity_id"] or bb["item"].get("supported_by_entity_id") == a["entity_id"]:
                        continue
                    if functional_overlap_pair_allowed_v16_14(a, bb):
                        continue
                    inter = base.intersection(a["box"], bb["box"])
                    ia = base.box_area(inter)
                    if ia <= 0.025:
                        continue
                    ratio = ia / max(1e-6, min(base.box_area(a["box"]), base.box_area(bb["box"])))
                    if ratio > 0.08:
                        functional_overlaps.append({
                            "room_id": room_id,
                            "a": a["entity_id"],
                            "b": bb["entity_id"],
                            "roles": [a["role"], bb["role"]],
                            "overlap_area_m2": round(ia, 3),
                            "overlap_ratio_min_area": round(ratio, 3),
                        })
        group_warnings = []
        dining_items = self.occupied.get("dining", [])
        if not any(it["role"] == "dining_table" for it in dining_items):
            group_warnings.append({"room_id": "dining", "kind": "missing_dining_table"})
        dining_chair_items = [it for it in dining_items if it["role"] == "dining_chair"]
        if len(dining_chair_items) < 2:
            group_warnings.append({"room_id": "dining", "kind": "too_few_dining_chairs"})
        blocky_chairs = [
            it
            for it in dining_chair_items
            if it["item"].get("procedural_kind") in {"dining_chair", "desk_chair"}
            and not it["item"].get("slot_contract_fallback_reason")
        ]
        if blocky_chairs:
            group_warnings.append({"room_id": "dining", "kind": "dining_chair_still_procedural", "entity_ids": [it["entity_id"] for it in blocky_chairs]})
        table_items = [it for it in dining_items if it["role"] == "dining_table"]
        if table_items:
            table_id = table_items[0]["entity_id"]
            plate_count = sum(1 for it in dining_items if it["item"].get("supported_by_entity_id") == table_id and it["role"] in {"cup", "vase", "book"})
            if plate_count < 3:
                group_warnings.append({"room_id": "dining", "kind": "too_few_tableware_items_on_dining_table", "count": plate_count})
            tx, ty = table_items[0]["item"].get("center_xy_m", [0, 0])
            chair_quadrants = set()
            for ch in [it for it in dining_items if it["role"] == "dining_chair"]:
                cx0, cy0 = ch["item"].get("center_xy_m", [0, 0])
                dx_ch, dy_ch = float(cx0) - float(tx), float(cy0) - float(ty)
                chair_quadrants.add("EW" if abs(dx_ch) >= abs(dy_ch) else "NS")
            if len(chair_quadrants) < 1:
                group_warnings.append({"room_id": "dining", "kind": "dining_chairs_not_arranged_around_table"})
            for ch in [it for it in dining_items if it["role"] == "dining_chair"]:
                item = ch["item"]
                target = item.get("front_target_vector_xy")
                dot = item.get("orientation_dot_to_target")
                if not target or dot is None:
                    ccx, ccy = item.get("center_xy_m", [0.0, 0.0])
                    dx, dy = float(tx) - float(ccx), float(ty) - float(ccy)
                    dist = max(1e-6, math.hypot(dx, dy))
                    target = [dx / dist, dy / dist]
                    ang = math.radians(float(item.get("yaw_deg", 0.0)))
                    dot = (-math.sin(ang)) * target[0] + math.cos(ang) * target[1]
                if float(dot) < 0.72:
                    group_warnings.append({
                        "room_id": "dining",
                        "kind": "dining_chair_front_not_facing_table",
                        "entity_id": ch["entity_id"],
                        "orientation_dot_to_target": round(float(dot), 3),
                        "front_target_entity_id": item.get("front_target_entity_id", table_id),
                    })
                side = str(item.get("placement_side") or "")
                if side in {"N", "S", "E", "W"}:
                    required = float(item.get("rear_clearance_required_m", 0.45))
                    clear = chair_rear_clearance_box(ch["box"], side, required)
                    dining_room = base.room_by_id(self.plan, "dining")
                    if not box_inside_room(dining_room, clear, tol=0.02):
                        group_warnings.append({
                            "room_id": "dining",
                            "kind": "dining_chair_rear_clearance_outside_room",
                            "entity_id": ch["entity_id"],
                            "side": side,
                            "rear_clearance_required_m": round(required, 3),
                            "clearance_box": [round(v, 3) for v in clear],
                        })
        living_items = self.occupied.get("living", [])
        if not any(it["role"] == "sofa" for it in living_items):
            group_warnings.append({"room_id": "living", "kind": "missing_sofa"})
        if not any(it["role"] == "coffee_table" for it in living_items):
            group_warnings.append({"room_id": "living", "kind": "missing_coffee_table"})
        if not any(it["role"] in {"cabinet", "television"} for it in living_items):
            group_warnings.append({"room_id": "living", "kind": "missing_media_wall"})
        visible_living_plants = [it for it in living_items if it["role"] == "plant" and (it["item"].get("visual_requirement") == "living_green_plant_visible_in_render" or not it["item"].get("procedural_kind"))]
        if not visible_living_plants:
            group_warnings.append({"room_id": "living", "kind": "missing_visible_living_potted_plant"})
        living_access = access_sides(self.plan, "living", include_open=True)
        media_items = [it for it in living_items if it["item"].get("layout_slot_id") == "living_media_console" or it["item"].get("procedural_kind") == "media_console"]
        sofa_items = [it for it in living_items if it["role"] == "sofa"]
        coffee_items = [it for it in living_items if it["role"] == "coffee_table"]
        for media_it in media_items:
            side = str(media_it["item"].get("wall_anchor") or media_it["item"].get("placement_side") or "")
            if side in living_access:
                group_warnings.append({"room_id": "living", "kind": "media_console_on_open_or_access_side", "entity_id": media_it["entity_id"], "side": side, "access_sides": sorted(living_access), "media_anchor_selection_v16_15": media_it["item"].get("media_anchor_selection_v16_15")})
            if side in {"N", "S", "E", "W"} and box_overlaps_window_on_side(self.plan, "living", side, media_it["box"]):
                group_warnings.append({"room_id": "living", "kind": "media_console_overlaps_window_wall_segment", "entity_id": media_it["entity_id"], "side": side})
        if sofa_items and media_items and coffee_items:
            sc = sofa_items[0]["item"].get("center_xy_m", [0, 0])
            mc = media_items[0]["item"].get("center_xy_m", [0, 0])
            cc = coffee_items[0]["item"].get("center_xy_m", [0, 0])
            mid = ((float(sc[0]) + float(mc[0])) / 2.0, (float(sc[1]) + float(mc[1])) / 2.0)
            dist_mid = ((float(cc[0]) - mid[0]) ** 2 + (float(cc[1]) - mid[1]) ** 2) ** 0.5
            if not coffee_table_relation_ok_v16_21(
                (float(sc[0]), float(sc[1])),
                (float(mc[0]), float(mc[1])),
                (float(cc[0]), float(cc[1])),
            ):
                group_warnings.append({"room_id": "living", "kind": "coffee_table_not_between_sofa_and_media", "entity_id": coffee_items[0]["entity_id"], "distance_from_midpoint_m": round(dist_mid, 3)})
        kitchen_items = self.occupied.get("kitchen", [])
        required_kitchen = {
            "kitchen_counter": ("cabinet", "missing_kitchen_counter"),
            "kitchen_upper_cabinet": ("cabinet", "missing_kitchen_upper_cabinet"),
            "kitchen_sink": ("sink", "missing_kitchen_integrated_sink"),
            "cooktop": ("oven", "missing_kitchen_cooktop"),
            "range_hood": ("range_hood", "missing_kitchen_range_hood"),
        }
        for kind, (role, warning_kind) in required_kitchen.items():
            expected_slot = {
                "kitchen_counter": "kitchen_counter",
                "kitchen_upper_cabinet": "kitchen_upper_cabinet",
                "kitchen_sink": "kitchen_sink",
                "cooktop": "kitchen_cooktop",
                "range_hood": "kitchen_range_hood",
            }.get(kind)
            if not any(it["role"] == role and (it["item"].get("procedural_kind") == kind or it["item"].get("layout_slot_id") == expected_slot or it["item"].get("replaces_procedural_kind") == kind) for it in kitchen_items):
                group_warnings.append({"room_id": "kitchen", "kind": warning_kind})
        for room_id, room_items in self.occupied.items():
            open_sides = open_connection_sides(self.plan, room_id)
            for it in room_items:
                if it["role"] in {"bed", "wardrobe", "desk", "cabinet", "sink", "toilet", "shower", "bathtub"}:
                    side = str(it["item"].get("wall_anchor") or it["item"].get("placement_side") or "")
                    if side in open_sides:
                        group_warnings.append({"room_id": room_id, "kind": "wall_backed_item_on_open_connection_side", "entity_id": it["entity_id"], "role": it["role"], "side": side, "open_connection_sides": sorted(open_sides), "media_anchor_selection_v16_15": it["item"].get("media_anchor_selection_v16_15")})
                if it["role"] == "sink" and room_id not in {"kitchen", "bath"}:
                    group_warnings.append({"room_id": room_id, "kind": "sink_in_wrong_room", "entity_id": it["entity_id"]})
                if it["role"] == "sink" and room_id == "kitchen" and it["item"].get("procedural_kind") != "kitchen_sink" and it["item"].get("layout_slot_id") != "kitchen_sink" and it["item"].get("replaces_procedural_kind") != "kitchen_sink":
                    group_warnings.append({"room_id": "kitchen", "kind": "kitchen_sink_not_integrated_counter_sink", "entity_id": it["entity_id"]})
                if it["role"] == "sink" and room_id == "bath" and it["item"].get("procedural_kind") != "bath_sink" and it["item"].get("layout_slot_id") != "bath_sink" and it["item"].get("asset_certified_role") != "sink":
                    group_warnings.append({"room_id": "bath", "kind": "bath_sink_not_bathroom_vanity", "entity_id": it["entity_id"]})
        if not any(it["role"] == "refrigerator" and (is_upright_fridge(it["item"]) or it["item"].get("procedural_kind") == "refrigerator") for it in kitchen_items):
            group_warnings.append({"room_id": "kitchen", "kind": "missing_upright_refrigerator"})
        bath_items = self.occupied.get("bath", [])
        bath_room = base.room_by_id(self.plan, "bath")
        if any(it["role"] == "bathtub" for it in bath_items) and not bath_allows_bathtub(bath_room):
            group_warnings.append({"room_id": "bath", "kind": "bathtub_selected_for_too_small_bathroom"})
        if not any(it["role"] in {"bathtub", "shower"} for it in bath_items):
            group_warnings.append({"room_id": "bath", "kind": "missing_bath_wet_fixture"})
        bath_access_sides = access_sides(self.plan, "bath", include_open=True)
        for it in bath_items:
            if it["role"] in {"toilet", "sink", "shower", "bathtub"}:
                side = str(it["item"].get("wall_anchor") or it["item"].get("placement_side") or "")
                if side in bath_access_sides:
                    group_warnings.append({"room_id": "bath", "kind": "bath_fixture_on_door_access_side", "entity_id": it["entity_id"], "role": it["role"], "side": side, "access_sides": sorted(bath_access_sides)})
        for rid, primary in [("master", True), ("guest", False)]:
            room = base.room_by_id(self.plan, rid)
            rw, rd = dims(room)
            entrances = access_sides(self.plan, rid, include_open=True)
            room_items = self.occupied.get(rid, [])
            bed_items = [it for it in room_items if it["role"] == "bed"]
            def has_room_item(role: str, *, slot_id: str | None = None, procedural_kind: str | None = None) -> bool:
                for candidate in room_items:
                    if candidate["role"] != role:
                        continue
                    item = candidate["item"]
                    if slot_id and item.get("layout_slot_id") == slot_id:
                        return True
                    if procedural_kind and (
                        item.get("procedural_kind") == procedural_kind
                        or item.get("replaces_procedural_kind") == procedural_kind
                    ):
                        return True
                    if not slot_id and not procedural_kind:
                        return True
                return False

            if not bed_items:
                group_warnings.append({"room_id": rid, "kind": "missing_bed"})
            if primary:
                if not has_room_item("wardrobe", slot_id="master_wardrobe", procedural_kind="wardrobe"):
                    group_warnings.append({"room_id": rid, "kind": "missing_master_wardrobe"})
                if not has_room_item("desk", slot_id="master_vanity", procedural_kind="vanity_table"):
                    group_warnings.append({"room_id": rid, "kind": "missing_master_vanity"})
                if not has_room_item("television", slot_id="master_television", procedural_kind="television"):
                    group_warnings.append({"room_id": rid, "kind": "missing_master_bed_foot_tv"})
            else:
                if not has_room_item("desk", slot_id="guest_desk", procedural_kind="bedroom_desk"):
                    group_warnings.append({"room_id": rid, "kind": "missing_secondary_desk"})
                if not has_room_item("dining_chair", slot_id="guest_desk_chair", procedural_kind="desk_chair"):
                    group_warnings.append({"room_id": rid, "kind": "missing_secondary_desk_chair"})
                if not has_room_item("cabinet", slot_id="guest_bookcase", procedural_kind="bookcase"):
                    group_warnings.append({"room_id": rid, "kind": "missing_secondary_bookcase"})
                if not has_room_item("wardrobe", slot_id="guest_wardrobe", procedural_kind="wardrobe"):
                    group_warnings.append({"room_id": rid, "kind": "missing_secondary_wardrobe"})
            for bed in bed_items:
                side = str(bed["item"].get("wall_anchor", ""))
                bb = bed["box"]
                parallel = rw if side in {"N", "S"} else rd
                perp = rd if side in {"N", "S"} else rw
                bed_parallel = (bb[2] - bb[0]) if side in {"N", "S"} else (bb[3] - bb[1])
                bed_perp = (bb[3] - bb[1]) if side in {"N", "S"} else (bb[2] - bb[0])
                if side in entrances:
                    group_warnings.append({"room_id": rid, "kind": "bed_headboard_on_access_side", "side": side, "access_sides": sorted(entrances)})
                if OPPOSITE_SIDE.get(side) in entrances:
                    group_warnings.append({"room_id": rid, "kind": "bed_front_faces_access_side", "side": side, "front_side": OPPOSITE_SIDE.get(side), "access_sides": sorted(entrances)})
                if side in low_window_sides(self.plan, rid):
                    group_warnings.append({"room_id": rid, "kind": "bed_headboard_against_low_window_side", "side": side, "entity_id": bed["entity_id"]})
                if bed_perp / max(0.01, perp) > 0.78 or bed_parallel / max(0.01, parallel) > 0.76:
                    group_warnings.append({"room_id": rid, "kind": "bed_too_large_for_room_span", "side": side, "bed_parallel_ratio": round(bed_parallel/max(0.01, parallel), 3), "bed_depth_ratio": round(bed_perp/max(0.01, perp), 3)})
            for it in room_items:
                if it["role"] in {"wardrobe", "desk", "cabinet"}:
                    dist = self.nearest_wall_distance(rid, it["box"])
                    if dist > 0.18:
                        group_warnings.append({"room_id": rid, "kind": "fixed_wall_furniture_not_against_wall", "entity_id": it["entity_id"], "role": it["role"], "nearest_wall_distance_m": round(dist, 3)})
                if it["role"] == "desk":
                    if it["item"].get("procedural_kind") == "vanity_table" or it["item"].get("layout_slot_id") == f"{rid}_vanity":
                        continue
                    side = str(it["item"].get("wall_anchor") or it["item"].get("placement_side") or "")
                    if side in {"N", "S", "E", "W"}:
                        clear = desk_front_clearance_box_from_box(it["box"], side, MIN_DESK_FRONT_CLEARANCE_M)
                        rx0, ry0, rx1, ry1 = b(room)
                        if clear[0] < rx0 - 0.02 or clear[1] < ry0 - 0.02 or clear[2] > rx1 + 0.02 or clear[3] > ry1 + 0.02:
                            group_warnings.append({"room_id": rid, "kind": "desk_front_clearance_outside_room", "entity_id": it["entity_id"], "clearance_box": [round(v, 3) for v in clear]})
                        chair_in_front = False
                        for other in room_items:
                            if other["role"] == "dining_chair":
                                cb = other["box"]
                                ccx, ccy = (cb[0] + cb[2]) / 2.0, (cb[1] + cb[3]) / 2.0
                                if clear[0] - 0.02 <= ccx <= clear[2] + 0.02 and clear[1] - 0.02 <= ccy <= clear[3] + 0.02:
                                    chair_in_front = True
                                continue
                            if other["entity_id"] == it["entity_id"] or other["role"] in FLOOR_DECOR_ROLES | {"book", "cup", "vase", "lamp"}:
                                continue
                            ia = base.box_area(base.intersection(clear, other["box"]))
                            if ia > 0.025:
                                group_warnings.append({"room_id": rid, "kind": "desk_front_clearance_blocked", "entity_id": it["entity_id"], "blocked_by": other["entity_id"], "blocked_role": other["role"], "overlap_area_m2": round(ia, 3), "clearance_box": [round(v, 3) for v in clear]})
                        if not chair_in_front:
                            group_warnings.append({"room_id": rid, "kind": "desk_chair_not_in_front_clearance", "entity_id": it["entity_id"], "clearance_box": [round(v, 3) for v in clear]})
        # Master-bedroom balcony must not be sealed by a solid wall when geometrically adjacent.
        for adj in self.plan.get("topology_adjacencies", []):
            ids = set(adj.get("room_ids", []))
            types = set(adj.get("room_types", []))
            if "balcony" in types and "master_bedroom" in types and not adj.get("open_connection"):
                if master_balcony_seal_allowed_v16_21p(self.plan, adj):
                    continue
                group_warnings.append({"room_id": "master", "kind": "master_balcony_connection_is_not_open", "adjacency": sorted(ids)})
        windows = self.plan.get("windows", [])
        if not windows:
            group_warnings.append({"room_id": "apartment", "kind": "missing_exterior_windows"})
        for rid in ["master", "guest"]:
            if (any(r.get("room_id") == rid for r in self.plan.get("rooms", [])) and not any(w.get("room_id") == rid for w in windows)
                    and rid not in self.plan.get('bed_head_window_contract',{}).get('intentional_windowless_rooms',[])):
                group_warnings.append({"room_id": rid, "kind": "bedroom_missing_exterior_window"})
        if any(r.get("room_id") == "kitchen" for r in self.plan.get("rooms", [])) and not any(w.get("room_id") == "kitchen" for w in windows):
            group_warnings.append({"room_id": "kitchen", "kind": "kitchen_missing_exterior_window"})
        if any(r.get("room_id") == "living" for r in self.plan.get("rooms", [])) and not any(w.get("room_id") == "living" for w in windows):
            group_warnings.append({"room_id": "living", "kind": "living_missing_exterior_window"})
        if not any(w.get("room_id") in {"living", "dining", "balcony"} for w in windows):
            group_warnings.append({"room_id": "public", "kind": "public_space_missing_exterior_window_or_balcony_glazing"})
        balcony_room = base.room_by_id(self.plan, "balcony")
        if balcony_room:
            bw, bd = dims(balcony_room)
            if min(bw, bd) < NARROW_BALCONY_SHORT_SIDE_M:
                for it in self.occupied.get("balcony", []):
                    if it["role"] in {"armchair", "side_table", "coffee_table", "dining_chair"}:
                        group_warnings.append({"room_id": "balcony", "kind": "narrow_balcony_circulation_blocked_by_furniture", "entity_id": it["entity_id"], "role": it["role"], "balcony_short_side_m": round(min(bw, bd), 3)})
        # Refrigerator front clearance must stay inside the kitchen and must not overlap the counter run.
        kroom = base.room_by_id(self.plan, "kitchen")
        kx0, ky0, kx1, ky1 = b(kroom)
        for fr in [it for it in kitchen_items if it["role"] == "refrigerator"]:
            side = str(fr["item"].get("wall_anchor", ""))
            center = tuple(float(v) for v in fr["item"].get("center_xy_m", [0.0, 0.0]))
            dims_item = tuple(float(v) for v in fr["item"].get("dimensions_m", FIXED_ASSET_DIMS["refrigerator"]))
            clear = fridge_clearance_box(kroom, center, side, dims_item)
            if clear[0] < kx0 - 0.02 or clear[2] > kx1 + 0.02 or clear[1] < ky0 - 0.02 or clear[3] > ky1 + 0.02:
                group_warnings.append({"room_id": "kitchen", "kind": "refrigerator_front_clearance_outside_room", "entity_id": fr["entity_id"], "clearance_box": [round(v, 3) for v in clear]})
            for other in kitchen_items:
                if other["entity_id"] == fr["entity_id"] or other["role"] in {"book", "cup", "vase"}:
                    continue
                ia = base.box_area(base.intersection(clear, other["box"]))
                if ia > 0.025:
                    group_warnings.append({"room_id": "kitchen", "kind": "refrigerator_front_clearance_blocked", "entity_id": fr["entity_id"], "blocked_by": other["entity_id"], "overlap_area_m2": round(ia, 3)})
        group_warnings.extend(functional_room_bundle_warnings_v16_22(_v16_13_builder_snapshot(self)))
        slot_adherence_warnings = []
        for room_id, items in self.occupied.items():
            for occ in items:
                slot_id = occ["item"].get("layout_slot_id")
                if not slot_id or slot_id not in self.slot_by_id:
                    continue
                slot = self.slot_by_id[slot_id]
                sc = slot.get("center_xy_m") or [0.0, 0.0]
                ec = occ["item"].get("center_xy_m") or [0.0, 0.0]
                dist = ((float(sc[0]) - float(ec[0])) ** 2 + (float(sc[1]) - float(ec[1])) ** 2) ** 0.5
                yaw = float(occ["item"].get("contract_yaw_deg", occ["item"].get("yaw_deg", 0.0)))
                syaw = float(slot.get("yaw_deg", yaw))
                yaw_diff = abs(((yaw - syaw + 180.0) % 360.0) - 180.0)
                wall_flush_projected = bool(occ["item"].get("wall_flush_projection"))
                center_limit = public_group_slot_center_limit_v16_21(
                    role=str(occ["role"]),
                    slot_id=str(slot_id),
                    layout_relation=str(occ["item"].get("layout_relation") or ""),
                    wall_flush_projected=wall_flush_projected,
                )
                if dist > center_limit or (occ["role"] in WALL_ANCHORED_ROLES and yaw_diff > 35.0):
                    slot_adherence_warnings.append({
                        "entity_id": occ["entity_id"],
                        "room_id": room_id,
                        "role": occ["role"],
                        "slot_id": slot_id,
                        "center_deviation_m": round(dist, 3),
                        "yaw_deviation_deg": round(yaw_diff, 2),
                        "wall_flush_projected": wall_flush_projected,
                        "center_limit_m": center_limit,
                    })
        hard_group_warnings = [w for w in group_warnings if is_hard_semantic_group_warning_v16_15(w)]
        return {
            "door_blocker_count": len(door_blockers),
            "door_blockers": door_blockers,
            "wall_relation_warning_count": len(wall_relation_warnings),
            "wall_relation_warnings": wall_relation_warnings,
            "functional_overlap_count": len(functional_overlaps),
            "functional_overlaps": functional_overlaps,
            "semantic_group_warning_count": len(group_warnings),
            "semantic_group_warnings": group_warnings,
            "hard_semantic_group_warning_count": len(hard_group_warnings),
            "hard_semantic_group_warnings": hard_group_warnings,
            "slot_adherence_warning_count": len(slot_adherence_warnings),
            "slot_adherence_warnings": slot_adherence_warnings,
            "passed": len(door_blockers) == 0 and len(functional_overlaps) == 0 and len(hard_group_warnings) == 0 and len(slot_adherence_warnings) == 0,
        }



def compact_room_summary_v16(plan: dict[str, Any]) -> list[dict[str, Any]]:
    out = []
    for room in plan.get("rooms", []):
        x0, y0, x1, y1 = b(room)
        out.append({"room_id": room.get("room_id"), "room_type": room.get("room_type"), "bounds_m": [round(x0, 3), round(y0, 3), round(x1, 3), round(y1, 3)], "size_m": [round(x1 - x0, 3), round(y1 - y0, 3)], "area_m2": round(max(0.0, (x1 - x0) * (y1 - y0)), 3)})
    return out


def fallback_task_plan_v16(natural_task: str, plan: dict[str, Any], *, reason: str) -> dict[str, Any]:
    return {
        "schema": "robohousegen.astra_global_plan.v16",
        "source": "deterministic_task_plan_fallback",
        "status": reason,
        "TaskSpec": {
            "natural_language_task": natural_task,
            "robot_task": "fetch_and_place_cup_from_kitchen_to_dining_table",
            "robot_start_region": "living",
            "goal": "Move one cup from the kitchen counter to the dining table.",
            "actions": [
                {"name": "navigate", "from": "living", "to": "kitchen"},
                {"name": "grasp", "target": "kitchen_cup_or_bowl", "support": "kitchen_counter"},
                {"name": "navigate", "from": "kitchen", "to": "dining"},
                {"name": "place", "target": "kitchen_cup_or_bowl", "support": "dining_table"},
            ],
            "success_conditions": ["cup entity is on dining_table support", "robot path from living to kitchen to dining is topologically connected", "target object has a grasp anchor and destination has a placement anchor"],
        },
        "SpatialPlan": {
            "rooms": compact_room_summary_v16(plan),
            "route_rooms": ["living", "kitchen", "dining"],
            "required_connectivity": [["living", "kitchen"], ["kitchen", "dining"], ["living", "bath"], ["living", "master"], ["living", "guest"]],
            "semantic_regions": {"living": ["robot_start", "sofa_tv_area"], "kitchen": ["wash_prep_cook_run", "pickup_counter"], "dining": ["placement_table"], "bath": ["toilet_sink_shower_group"]},
        },
        "AssetRequirements": {
            "required_roles": ["cabinet", "sink", "oven", "refrigerator", "dining_table", "dining_chair", "cup", "sofa", "coffee_table", "television", "bed", "wardrobe", "toilet", "shower"],
            "interactive_assets": [{"role": "cup", "room_id": "kitchen", "required_anchor": "grasp"}, {"role": "dining_table", "room_id": "dining", "required_anchor": "place_on_top"}, {"role": "cabinet", "room_id": "kitchen", "required_anchor": "counter_workspace"}],
        },
    }


def call_astra_task_plan_v16(natural_task: str, plan: dict[str, Any]) -> dict[str, Any]:
    if os.environ.get("RHG_USE_ASTRA_TASK_PLAN", "1") != "1":
        return fallback_task_plan_v16(natural_task, plan, reason="api_disabled")
    api_key = os.environ.get("OPENAI_API_KEY")
    base_url = os.environ.get("OPENAI_BASE_URL") or os.environ.get("OPENAI_API_BASE")
    if not api_key or not base_url:
        return fallback_task_plan_v16(natural_task, plan, reason="missing_api_env")
    model = os.environ.get("RHG_ASTRA_MODEL", "gpt-6-astra")
    prompt = {"instruction": "Return only valid JSON. Plan a robot simulation apartment episode before geometry compilation. Keep the plan executable by a deterministic RPLAN fixed-shell backend. Do not invent impossible room sizes or portals.", "natural_language_task": natural_task, "available_rooms": compact_room_summary_v16(plan), "required_schema": {"TaskSpec": {"robot_task": "string", "goal": "string", "actions": "list", "success_conditions": "list"}, "SpatialPlan": {"route_rooms": "list", "semantic_regions": "object", "required_connectivity": "list"}, "AssetRequirements": {"required_roles": "list", "interactive_assets": "list"}}}
    body = json.dumps({"model": model, "messages": [{"role": "system", "content": "You are Astra as a global planner for robot benchmark scene generation. Output only compact valid JSON."}, {"role": "user", "content": json.dumps(prompt, ensure_ascii=False)}], "temperature": 0.1, "response_format": {"type": "json_object"}}).encode("utf-8")
    cached = read_astra_cache("task_plan", body)
    if cached is not None:
        return cached
    req = urllib.request.Request(base_url.rstrip("/") + "/chat/completions", data=body, headers={"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"}, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=float(os.environ.get("RHG_ASTRA_TIMEOUT_S", "45"))) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        plan_obj = json.loads(data["choices"][0]["message"]["content"])
        if not isinstance(plan_obj, dict):
            raise ValueError("Astra task plan is not an object")
        plan_obj.setdefault("schema", "robohousegen.astra_global_plan.v16")
        plan_obj.setdefault("source", "gpt6_astra_global_task_plan_v16")
        plan_obj.setdefault("status", "api_ok")
        plan_obj["model"] = model
        write_astra_cache("task_plan", body, plan_obj)
        return plan_obj
    except Exception as exc:
        fallback = fallback_task_plan_v16(natural_task, plan, reason="api_failed")
        fallback["api_error"] = f"{type(exc).__name__}: {exc}"
        fallback["model"] = model
        return fallback


def entity_by_role_room_v16(entities: list[dict[str, Any]], role: str, room_id: str | None = None) -> dict[str, Any] | None:
    for ent in entities:
        if ent.get("role") == role and (room_id is None or ent.get("room_id") == room_id):
            return ent
    return None


def interaction_anchor_v16(ent: dict[str, Any] | None, kind: str) -> dict[str, Any] | None:
    if not ent:
        return None
    center = ent.get("center_xy_m") or [0.0, 0.0]
    dims = ent.get("dimensions_m") or [0.4, 0.4, 0.4]
    z = float(ent.get("base_z_m", 0.0)) + float(dims[2])
    return {"anchor_id": f"{ent.get('entity_id')}::{kind}", "entity_id": ent.get("entity_id"), "kind": kind, "room_id": ent.get("room_id"), "position_xyz_m": [round(float(center[0]), 3), round(float(center[1]), 3), round(max(0.05, z), 3)], "yaw_deg": round(float(ent.get("yaw_deg", 0.0)), 3)}


def task_pickup_cup_v16(entities: list[dict[str, Any]]) -> dict[str, Any] | None:
    if os.environ.get('RHG_TASK_BINDING_POLICY', 'strict') == 'legacy_coordinates':
        return entity_by_role_room_v16(entities, 'cup', 'kitchen') or entity_by_role_room_v16(entities, 'cup')
    candidates = []
    for entity in entities:
        role = entity.get('binding_semantic_key') or entity.get('role')
        description = ' '.join(str(entity.get(k,'')) for k in
                               ('entity_id','layout_slot_id','asset_pool_key','semantic_tabletop_kind_v16_98')).lower()
        if role == 'cup' and entity.get('room_id') == 'kitchen' and not any(term in description for term in ('plate','bowl','bottle')):
            candidates.append(entity)
    # Missing/ambiguous kitchen cups remain unresolved until joint task
    # compilation. Never bind the first arbitrary "cup" slot in another room.
    return candidates[0] if len(candidates) == 1 else None


def normalize_asset_role_v16(role: Any) -> str | None:
    raw = str(role).strip().lower()
    aliases = {
        "base_cabinets": "cabinet",
        "kitchen_counter": "cabinet",
        "kitchen_countertop": "cabinet",
        "countertop": "cabinet",
        "cabinetry": "cabinet",
        "dining_chairs": "dining_chair",
        "chair": "dining_chair",
        "bed_master": "bed",
        "bed_guest": "bed",
        "master_bed": "bed",
        "guest_bed": "bed",
        "tv": "television",
        "media_console": "cabinet",
        "sofa_couch": "sofa",
        "living_sofa": "sofa",
        "living_coffee_table": "coffee_table",
        "living_tv": "television",
        "living_television": "television",
        "kitchen_storage": "cabinet",
        "bath_sink": "sink",
        "bath_toilet": "toilet",
        "bath_shower": "shower",
        "bath_bathtub": "bathtub",
        "washbasin": "sink",
        "wash_basin": "sink",
        "basin": "sink",
        "vanity": "sink",
        "bathroom_vanity": "sink",
        "bath_fixtures": "bathroom_fixture_bundle",
        "bathroom_fixtures": "bathroom_fixture_bundle",
        "bathroom_fixture": "bathroom_fixture_bundle",
        "bathroom_sink": "sink",
        "shower_stall": "shower",
        "fridge": "refrigerator",
        "balcony_chair": "armchair",
        "robot": None,
        "navigation_path": None,
    }
    if raw in aliases:
        return aliases[raw]
    for prefix in ("bath_", "bathroom_", "living_", "kitchen_", "master_", "guest_"):
        if raw.startswith(prefix):
            stripped = raw[len(prefix):]
            if stripped in aliases:
                return aliases[stripped]
            if stripped in {"sink", "toilet", "shower", "bathtub", "coffee_table", "television", "sofa", "bed", "wardrobe", "desk", "refrigerator", "oven", "cabinet", "countertop"}:
                return aliases.get(stripped, stripped)
    if "bath" in raw and "fixture" in raw:
        return "bathroom_fixture_bundle"
    if "sofa" in raw or "couch" in raw:
        return "sofa"
    if "bed" in raw:
        return "bed"
    if "wardrobe" in raw or "closet" in raw:
        return "wardrobe"
    if "toilet" in raw:
        return "toilet"
    if "washbasin" in raw or "basin" in raw or "sink" in raw or "vanity" in raw:
        return "sink"
    if "shower" in raw:
        return "shower"
    if "bathtub" in raw or "tub" in raw:
        return "bathtub"
    if "coffee" in raw and "table" in raw:
        return "coffee_table"
    if "television" in raw or raw == "tv" or raw.endswith("_tv"):
        return "television"
    if "dining" in raw and "chair" in raw:
        return "dining_chair"
    if "counter" in raw or "storage" in raw or "cabinet" in raw:
        return "cabinet"
    if raw.endswith("s"):
        singular = raw[:-1]
        known = {"cup", "sink", "oven", "refrigerator", "dining_table", "dining_chair", "sofa", "coffee_table", "television", "bed", "wardrobe", "toilet", "shower", "cabinet"}
        if singular in known:
            return singular
    return raw


def validate_task_contract_v16(task_contract: dict[str, Any], plan: dict[str, Any], entities: list[dict[str, Any]], layout_validation: dict[str, Any]) -> dict[str, Any]:
    required_rooms = {"living", "kitchen", "dining", "bath", "master", "guest"}
    room_ids = {str(r.get("room_id")) for r in plan.get("rooms", [])}
    raw_roles = list(task_contract.get("AssetRequirements", {}).get("required_roles", []))
    normalized_from_astra = []
    ignored_roles = []
    for raw in raw_roles:
        mapped = normalize_asset_role_v16(raw)
        if mapped is None:
            ignored_roles.append(str(raw))
        elif mapped == "bathroom_fixture_bundle":
            normalized_from_astra.extend(["toilet", "sink", "shower"])
        else:
            normalized_from_astra.append(mapped)
    task_core_roles = {"cabinet", "sink", "oven", "refrigerator", "dining_table", "dining_chair", "cup", "sofa", "coffee_table", "television", "bed", "wardrobe", "toilet", "shower"}
    optional_visual_roles = {"armchair", "side_table", "lamp", "plant", "nightstand", "book", "rug"}
    required_roles = (set(normalized_from_astra) | task_core_roles) - optional_visual_roles
    role_set = {str(e.get("role")) for e in entities}
    checks = []
    missing_rooms = sorted(required_rooms - room_ids)
    checks.append({"name": "required_rooms_present", "passed": not missing_rooms, "missing": missing_rooms})
    satisfied_roles = set(role_set)
    if "bathtub" in role_set:
        satisfied_roles.add("shower")
    missing_roles = sorted(required_roles - satisfied_roles)
    checks.append({"name": "required_asset_roles_present", "passed": not missing_roles, "missing": missing_roles, "raw_astra_roles": raw_roles, "normalized_roles": sorted(required_roles), "ignored_non_scene_roles": ignored_roles})
    cup = task_pickup_cup_v16(entities)
    table = entity_by_role_room_v16(entities, "dining_table", "dining")
    checks.append({"name": "pickup_cup_bound", "passed": cup is not None, "entity_id": cup.get("entity_id") if cup else None})
    checks.append({"name": "place_table_bound", "passed": table is not None, "entity_id": table.get("entity_id") if table else None})
    checks.append({"name": "layout_validation_passed", "passed": bool(layout_validation.get("passed")), "semantic_warning_count": layout_validation.get("semantic_group_warning_count", 0), "slot_warning_count": layout_validation.get("slot_adherence_warning_count", 0)})
    deferred = {'pickup_cup_bound','place_table_bound'} if os.environ.get('RHG_BUILD_LAYOUT_SHELL') == '1' else set()
    hard_failed = [c for c in checks if not c.get("passed") and c['name'] not in deferred]
    return {"schema": "robohousegen.structured_contract_validation.v16", "passed": not hard_failed, "checks": checks, "hard_failed_count": len(hard_failed),
            'task_binding_status':'deferred_to_joint_task_compilation' if deferred else ('consistent' if cup and table else 'unresolved')}


def compact_scene_manifest_entity_v16_101(e: dict[str, Any]) -> dict[str, Any]:
    keys = [
        "entity_id",
        "role",
        "room_id",
        "asset_id",
        "category",
        "source",
        "suffix",
        "procedural_kind",
        "supported_by_entity_id",
        "support_relation",
        "replaces_procedural_kind",
        "semantic_tabletop_kind_v16_98",
        "asset_pool_key",
        "center_xy_m",
        "dimensions_m",
        "yaw_deg",
        "layout_slot_id",
        "wall_anchor",
        "layout_relation",
    ]
    return {key: e.get(key) for key in keys}


def build_scene_manifest_v16(manifest: dict[str, Any]) -> dict[str, Any]:
    entities = manifest.get("entities", [])
    plan = manifest.get("floor_plan", {})
    interactive = []
    for ent in entities:
        if ent.get("role") in {"cup", "dining_table", "cabinet", "sink", "oven", "refrigerator", "toilet", "shower", "bed", "sofa", "television"}:
            kind = "place_on_top" if ent.get("role") in {"dining_table", "cabinet"} else "grasp" if ent.get("role") == "cup" else "semantic_pose"
            anchor = interaction_anchor_v16(ent, kind)
            if anchor:
                interactive.append(anchor)
    return {"schema": "robohousegen.SceneManifest.v16", "scene_id": manifest.get("scene_id"), "chain_version": CHAIN_VERSION, "natural_language_task": manifest.get("natural_language_task"), "floor_plan_source": plan.get("rplan_source_file"), "rooms": compact_room_summary_v16(plan), "portals": (manifest.get("metric_layout_contract") or {}).get("portals", []), "windows": (manifest.get("metric_layout_contract") or {}).get("windows", []), "bed_head_window_contract": plan.get('bed_head_window_contract',{}), "wall_thickness_m": (manifest.get("metric_layout_contract") or {}).get("wall_thickness_m", 0.20), "entity_count": len(entities), "entities": [compact_scene_manifest_entity_v16_101(e) for e in entities], "interaction_anchors": interactive, "validation": {"room_completeness": manifest.get("room_completeness"), "layout_validation": manifest.get("layout_validation"), "structured_contract_validation": manifest.get("structured_contract_validation_v16"), "house_consistency": manifest.get("house_consistency_v16_11"), "public_function_group": manifest.get("public_function_group_v16_13"), "asset_posterior_validation": manifest.get("asset_posterior_validation_v16_13"), "unified_layout_quality": manifest.get("v16_13_layout_quality")}}


def build_benchmark_episode_v16(manifest: dict[str, Any]) -> dict[str, Any]:
    entities = manifest.get("entities", [])
    cup = task_pickup_cup_v16(entities)
    table = entity_by_role_room_v16(entities, "dining_table", "dining")
    living = base.room_by_id(manifest.get("floor_plan", {}), "living")
    start = c(living) if living else (0.0, 0.0)
    return {"schema": "robohousegen.BenchmarkEpisode.v16", "episode_id": f"{manifest.get('scene_id')}__fetch_cup_to_dining", "scene_id": manifest.get("scene_id"), "task_spec": (manifest.get("task_contract_v16") or {}).get("TaskSpec", {}), "robot": {"type": os.environ.get("RHG_ROBOT_TYPE", "mobile_manipulator_generic"), "start_pose_xyyaw_m_rad": [round(float(start[0]), 3), round(float(start[1]), 3), 0.0], "start_room_id": "living"}, "bindings": {"pickup_object": interaction_anchor_v16(cup, "grasp"), "placement_target": interaction_anchor_v16(table, "place_on_top")}, "route_room_sequence": ["living", "kitchen", "dining"], "success_conditions": (manifest.get("task_contract_v16") or {}).get("TaskSpec", {}).get("success_conditions", []), "deterministic_validation_ref": "structured_contract_validation_v16"}


def relax_guest_wardrobe_completeness_v16_1f(completeness: dict[str, Any]) -> dict[str, Any]:
    """Compatibility hook retained, but secondary-bedroom storage is required."""
    completeness["passed"] = all(bool(room.get("passed")) for room in completeness.get("rooms", []))
    return completeness


def _house_consistency_room_area_v16_11(room: dict[str, Any]) -> float:
    try:
        w, d = dims(room)
    except Exception:
        return 0.0
    return max(0.0, w * d)


def _house_consistency_score_from_penalties_v16_11(penalties: list[float], *, default: float = 0.85) -> float:
    if not penalties:
        return round(default * 10.0, 3)
    avg = sum(max(0.0, min(1.0, float(p))) for p in penalties) / max(1, len(penalties))
    return round(max(0.0, 1.0 - avg) * 10.0, 3)


def _house_consistency_room_pair_keys_v16_11(plan: dict[str, Any]) -> set[frozenset[str]]:
    rooms = {str(room.get("room_id")): str(room.get("room_type", room.get("room_id", ""))) for room in plan.get("rooms", [])}
    pairs: set[frozenset[str]] = set()
    for adj in plan.get("topology_adjacencies", []):
        room_ids = [str(item) for item in adj.get("room_ids", []) if item is not None]
        room_types = [str(item) for item in adj.get("room_types", []) if item is not None]
        if len(room_ids) >= 2:
            pairs.add(frozenset(room_ids[:2]))
            inferred_types = [rooms.get(room_ids[0], room_ids[0]), rooms.get(room_ids[1], room_ids[1])]
            pairs.add(frozenset(inferred_types))
        if len(room_types) >= 2:
            pairs.add(frozenset(room_types[:2]))
    for door in plan.get("doors", []):
        room_ids = [str(item) for item in door.get("room_ids", []) if item is not None]
        if len(room_ids) >= 2:
            pairs.add(frozenset(room_ids[:2]))
            pairs.add(frozenset([rooms.get(room_ids[0], room_ids[0]), rooms.get(room_ids[1], room_ids[1])]))
    return pairs


def compute_house_consistency_report_v16_11(manifest: dict[str, Any]) -> dict[str, Any]:
    """Audit whole-home consistency after roomwise placement, without joint global repair."""
    plan = manifest.get("floor_plan", {}) or {}
    rooms = manifest_rooms_by_id(manifest)
    entities = [ent for ent in manifest.get("entities", []) if isinstance(ent, dict)]
    layout_validation = manifest.get("layout_validation", {}) or {}
    checks: list[dict[str, Any]] = []
    issue_samples: list[dict[str, Any]] = []

    door_count = len(plan.get("doors", []) or [])
    door_blockers = layout_validation.get("door_blockers", []) or []
    blocker_penalty = min(1.0, len(door_blockers) / max(1, door_count))
    portal_score = round(max(0.0, 1.0 - blocker_penalty) * 10.0, 3)
    if door_blockers:
        issue_samples.extend({"kind": "door_blocker", **item} for item in door_blockers[:5] if isinstance(item, dict))
    checks.append({
        "name": "portal_clearance",
        "passed": portal_score >= 7.5,
        "score": portal_score,
        "door_count": door_count,
        "door_blocker_count": len(door_blockers),
    })

    entities_by_room: defaultdict[str, list[dict[str, Any]]] = defaultdict(list)
    for ent in entities:
        entities_by_room[str(ent.get("room_id", ""))].append(ent)

    density_penalties: list[float] = []
    room_density_samples: list[dict[str, Any]] = []
    density_targets = {
        "living_room": (0.06, 0.42),
        "dining_room": (0.05, 0.46),
        "kitchen": (0.08, 0.58),
        "bathroom": (0.08, 0.58),
        "master_bedroom": (0.08, 0.48),
        "guest_bedroom": (0.06, 0.46),
        "bedroom": (0.08, 0.48),
    }
    ignored_density_roles = FLOOR_DECOR_ROLES | {"book", "cup", "vase", "lamp", "mirror"}
    for room_id, room in rooms.items():
        area = _house_consistency_room_area_v16_11(room)
        if area <= 0.01:
            continue
        solid_area = 0.0
        for ent in entities_by_room.get(room_id, []):
            if str(ent.get("role", "")) in ignored_density_roles:
                continue
            dims_xyz = ent.get("dimensions_m") or []
            if len(dims_xyz) >= 2:
                solid_area += max(0.0, float(dims_xyz[0]) * float(dims_xyz[1]))
        density = solid_area / max(0.01, area)
        room_type = str(room.get("room_type", room_id))
        lo, hi = density_targets.get(room_type, (0.04, 0.52))
        if density < lo:
            penalty = min(1.0, (lo - density) / max(0.01, lo))
        elif density > hi:
            penalty = min(1.0, (density - hi) / max(0.01, hi))
        else:
            penalty = 0.0
        density_penalties.append(penalty)
        sample = {
            "room_id": room_id,
            "room_type": room_type,
            "solid_furniture_density": round(density, 4),
            "target_range": [lo, hi],
            "penalty": round(penalty, 4),
        }
        room_density_samples.append(sample)
        if penalty > 0.35 and len(issue_samples) < 10:
            issue_samples.append({"kind": "room_density_out_of_range", **sample})
    density_score = _house_consistency_score_from_penalties_v16_11(density_penalties)
    checks.append({
        "name": "density_balance",
        "passed": density_score >= 7.0,
        "score": density_score,
        "room_samples": room_density_samples[:12],
    })

    scale_penalties: list[float] = []
    for ent in entities:
        room = rooms.get(str(ent.get("room_id", "")))
        dims_xyz = ent.get("dimensions_m") or []
        if not room or len(dims_xyz) < 2:
            continue
        rw, rd = dims(room)
        short_side = max(0.01, min(rw, rd))
        room_area = max(0.01, rw * rd)
        footprint_area = max(0.0, float(dims_xyz[0]) * float(dims_xyz[1]))
        long_side_ratio = max(float(dims_xyz[0]), float(dims_xyz[1])) / short_side
        area_ratio = footprint_area / room_area
        penalty = 0.0
        if long_side_ratio > 0.82:
            penalty += min(1.0, (long_side_ratio - 0.82) / 0.35)
        if area_ratio > 0.38:
            penalty += min(1.0, (area_ratio - 0.38) / 0.30)
        penalty = min(1.0, penalty)
        scale_penalties.append(penalty)
        if penalty > 0.25 and len(issue_samples) < 10:
            issue_samples.append({
                "kind": "asset_scale_outlier",
                "entity_id": ent.get("entity_id"),
                "role": ent.get("role"),
                "room_id": ent.get("room_id"),
                "long_side_ratio": round(long_side_ratio, 4),
                "area_ratio": round(area_ratio, 4),
                "penalty": round(penalty, 4),
            })
    scale_score = _house_consistency_score_from_penalties_v16_11(scale_penalties)
    checks.append({
        "name": "scale_consistency",
        "passed": scale_score >= 7.0,
        "score": scale_score,
        "entity_count_evaluated": len(scale_penalties),
    })

    present_room_types = {str(room.get("room_type", room.get("room_id", ""))) for room in rooms.values()}
    adjacency_pairs = _house_consistency_room_pair_keys_v16_11(plan)
    expected_pairs = [
        ("living_room", "dining_room"),
        ("dining_room", "kitchen"),
    ]
    adjacency_penalties: list[float] = []
    missing_expected_adjacencies: list[list[str]] = []
    for a, bb in expected_pairs:
        if a not in present_room_types or bb not in present_room_types:
            continue
        if frozenset([a, bb]) in adjacency_pairs:
            adjacency_penalties.append(0.0)
        else:
            adjacency_penalties.append(0.45)
            missing_expected_adjacencies.append([a, bb])
    if len(rooms) > 1 and not adjacency_pairs:
        adjacency_penalties.append(0.7)
    adjacency_score = _house_consistency_score_from_penalties_v16_11(adjacency_penalties, default=0.8)
    checks.append({
        "name": "adjacency_readability",
        "passed": adjacency_score >= 7.0,
        "score": adjacency_score,
        "missing_expected_adjacencies": missing_expected_adjacencies,
        "adjacency_count": len(plan.get("topology_adjacencies", []) or []),
    })
    for pair in missing_expected_adjacencies[:4]:
        if len(issue_samples) < 10:
            issue_samples.append({"kind": "missing_expected_room_adjacency", "room_types": pair})

    style_values = []
    for key in ["style_target", "visual_style", "interior_style", "style_family"]:
        value = manifest.get(key)
        if value:
            style_values.append(str(value))
    for ent in entities:
        for key in ["style", "style_family", "asset_style"]:
            value = ent.get(key)
            if value:
                style_values.append(str(value))
    unique_style_values = sorted(set(style_values))
    if not unique_style_values:
        style_score = 8.5
        style_note = "No explicit per-asset style tags; style cohesion is deferred to render/VLM review."
    else:
        style_score = round(max(0.0, 1.0 - max(0, len(unique_style_values) - 2) * 0.12) * 10.0, 3)
        style_note = "Explicit style tags are checked for excessive fragmentation."
    checks.append({
        "name": "style_consistency",
        "passed": style_score >= 7.0,
        "score": style_score,
        "unique_style_value_count": len(unique_style_values),
        "note": style_note,
    })

    component_scores = {
        "portal_clearance": portal_score,
        "density_balance": density_score,
        "scale_consistency": scale_score,
        "adjacency_readability": adjacency_score,
        "style_consistency": style_score,
    }
    overall_score = round(sum(component_scores.values()) / max(1, len(component_scores)), 3)
    failed = [check for check in checks if not check.get("passed")]
    return {
        "schema": "robohousegen.house_consistency.v16_11",
        "scene_id": manifest.get("scene_id"),
        "method": "roomwise_optimization_with_house_consistency_check",
        "uses_joint_global_furniture_optimization": False,
        "score_scale": "0_to_10",
        "overall_score": overall_score,
        "passed": overall_score >= 7.0 and not failed,
        "component_scores": component_scores,
        "checks": checks,
        "issue_samples": issue_samples[:10],
    }


def build_constraint_first_layout_report(manifest: dict[str, Any], builder: LayoutBuilderV8) -> dict[str, Any]:
    loss_report = compute_residential_constraint_first_loss_report(manifest)
    decisions = list(getattr(builder, "constraint_first_decisions", []))
    return {
        "schema": "robohousegen.constraint_first_layout.v16_10",
        "enabled": USE_CONSTRAINT_FIRST_LAYOUT,
        "method": "constraint_first_residential_layout_generation",
        "phases": [
            {"index": 1, "name": "logic_encoding", "status": "encoded", "description": "Expert residential design knowledge is categorized as Global, Position, Distance, Alignment, and Rotation constraints."},
            {"index": 2, "name": "room_function_group_constraint_instantiation", "status": "instantiated", "description": "Scene-specific rooms, soft functional slot proposals, assets, walls, targets, and thresholds instantiate concrete room/function-group loss functions."},
            {"index": 3, "name": "search_and_optimization", "status": "executed", "description": "Candidate asset poses are scored during placement and lower-loss valid poses are tried first."},
            {"index": 4, "name": "final_presentation", "status": "ready", "description": "The completed manifest carries final loss totals and placement-decision evidence for rendering and VLM review."},
        ],
        "loss_report": loss_report,
        "placement_decision_count": len(decisions),
        "placement_decision_samples": decisions[:48],
    }


def _recompute_layout_validation_pass_v16_14(layout_validation: dict[str, Any]) -> dict[str, Any]:
    layout_validation["door_blocker_count"] = len(layout_validation.get("door_blockers") or [])
    layout_validation["functional_overlap_count"] = len(layout_validation.get("functional_overlaps") or [])
    layout_validation["hard_semantic_group_warning_count"] = len(layout_validation.get("hard_semantic_group_warnings") or [])
    layout_validation["slot_adherence_warning_count"] = len(layout_validation.get("slot_adherence_warnings") or [])
    layout_validation["passed"] = (
        layout_validation["door_blocker_count"] == 0
        and layout_validation["functional_overlap_count"] == 0
        and layout_validation["hard_semantic_group_warning_count"] == 0
        and layout_validation["slot_adherence_warning_count"] == 0
    )
    return layout_validation


def repair_wall_flush_slot_adherence_v16_14(manifest: dict[str, Any]) -> dict[str, Any]:
    """Post-manifest form of the v16.14 slot sync, used by tests and repair tools."""
    repaired = copy.deepcopy(manifest)
    layout_validation = repaired.get("layout_validation") or {}
    warnings = list(layout_validation.get("slot_adherence_warnings") or [])
    entities_by_id = {
        str(entity.get("entity_id")): entity
        for entity in repaired.get("entities", [])
        if entity.get("entity_id") is not None
    }
    slots_by_id = {
        str(slot.get("slot_id")): slot
        for slot in repaired.get("furniture_layout_slots", [])
        if slot.get("slot_id") is not None
    }
    kept_warnings: list[dict[str, Any]] = []
    changed_slots: list[dict[str, Any]] = []
    for warning in warnings:
        entity_id = str(warning.get("entity_id") or "")
        slot_id = str(warning.get("slot_id") or "")
        entity = entities_by_id.get(entity_id)
        slot = slots_by_id.get(slot_id)
        projection = (entity or {}).get("wall_flush_projection") or {}
        projected = projection.get("projected_center_xy_m") or (entity or {}).get("center_xy_m")
        if not warning.get("wall_flush_projected") or entity is None or slot is None or not projected or len(projected) < 2:
            kept_warnings.append(warning)
            continue
        old_center = slot.get("center_xy_m") or [0.0, 0.0]
        new_center = [round(float(projected[0]), 3), round(float(projected[1]), 3)]
        yaw = round(float(entity.get("contract_yaw_deg", entity.get("yaw_deg", slot.get("yaw_deg", 0.0)))), 3)
        slot["center_xy_m"] = new_center
        slot["yaw_deg"] = yaw
        slot["roomwise_repair_v16_14"] = "sync_wall_flush_slot_to_real_asset_pose"
        slot["wall_flush_projection_synchronized"] = True
        changed_slots.append({
            "kind": "sync_wall_flush_slot_to_real_asset_pose",
            "entity_id": entity_id,
            "slot_id": slot_id,
            "role": entity.get("role"),
            "room_id": entity.get("room_id"),
            "old_center_xy_m": [round(float(old_center[0]), 3), round(float(old_center[1]), 3)],
            "new_center_xy_m": new_center,
            "new_yaw_deg": yaw,
        })
    layout_validation["slot_adherence_warnings"] = kept_warnings
    repaired["layout_validation"] = _recompute_layout_validation_pass_v16_14(layout_validation)
    repaired["roomwise_strong_optimization_v16_14"] = {
        "schema": "robohousegen.roomwise_strong_optimization.v16_14",
        "enabled": USE_ROOMWISE_STRONG_OPT,
        "method": "sync_real_asset_wall_flush_slots_before_validation",
        "changed_slot_count": len(changed_slots),
        "changed_slots": changed_slots,
    }
    if HOUSE_LEVEL_CHECKER_ENABLED:
        repaired["house_level_checker_v16_14"] = compute_house_level_checker_v16_14(repaired)
    return repaired


def compute_house_level_checker_v16_14(manifest: dict[str, Any]) -> dict[str, Any]:
    room_completeness = manifest.get("room_completeness") or {}
    layout_validation = manifest.get("layout_validation") or {}
    house_consistency = manifest.get("house_consistency_v16_11") or {}
    public_group = manifest.get("public_function_group_v16_13") or {}
    asset_posterior = manifest.get("asset_posterior_validation_v16_13") or {}
    real_asset_coverage = manifest.get("real_asset_coverage_v16_15") or {}
    checks: dict[str, Any] = {
        "layout_validation": {
            "passed": bool(layout_validation.get("passed")),
            "door_blocker_count": int(layout_validation.get("door_blocker_count", 0) or 0),
            "functional_overlap_count": int(layout_validation.get("functional_overlap_count", 0) or 0),
            "hard_semantic_group_warning_count": int(layout_validation.get("hard_semantic_group_warning_count", 0) or 0),
            "slot_adherence_warning_count": int(layout_validation.get("slot_adherence_warning_count", 0) or 0),
        },
        "house_consistency": {
            "passed": bool(house_consistency.get("passed", True)),
            "overall_score": house_consistency.get("overall_score"),
        },
        "public_function_group": {
            "passed": bool(public_group.get("passed", True)),
            "weighted_total": public_group.get("weighted_total"),
            "hard_failures": public_group.get("hard_failures") or [],
        },
        "asset_posterior_validation": {
            "passed": bool(asset_posterior.get("passed", True)),
            "weighted_total": asset_posterior.get("weighted_total"),
            "hard_failures": asset_posterior.get("hard_failures") or [],
        },
        "real_asset_coverage_v16_15": {
            "enabled": bool(real_asset_coverage.get("enabled", STRICT_REAL_ASSET_COVERAGE_ENABLED)),
            "passed": bool(real_asset_coverage.get("passed", True)),
            "real_required_ratio": real_asset_coverage.get("real_required_ratio"),
            "missing_critical_roles": real_asset_coverage.get("missing_critical_roles") or [],
            "procedural_critical_role_counts": real_asset_coverage.get("procedural_critical_role_counts") or {},
            "hard_failures": real_asset_coverage.get("hard_failures") or [],
        },
    }
    for room in room_completeness.get("rooms", []) or []:
        room_id = str(room.get("room_id") or "")
        if not room_id:
            continue
        checks[room_id] = {
            "passed": bool(room.get("passed")),
            "missing_roles": list(room.get("missing_roles") or []),
            "present_roles": list(room.get("present_roles") or []),
        }
    hard_failures: list[str] = []
    if room_completeness and not bool(room_completeness.get("passed")):
        hard_failures.append("room_completeness")
    if layout_validation and not bool(layout_validation.get("passed")):
        hard_failures.append("layout_validation")
    if house_consistency and not bool(house_consistency.get("passed", True)):
        hard_failures.append("house_consistency")
    if public_group and not bool(public_group.get("passed", True)):
        hard_failures.append("public_function_group")
    if asset_posterior and not bool(asset_posterior.get("passed", True)):
        hard_failures.append("asset_posterior_validation")
    real_asset_coverage_enabled = bool(real_asset_coverage.get("enabled", STRICT_REAL_ASSET_COVERAGE_ENABLED))
    if real_asset_coverage and real_asset_coverage_enabled and not bool(real_asset_coverage.get("passed", True)):
        hard_failures.append("real_asset_coverage_v16_15")
    return {
        "schema": "robohousegen.house_level_checker.v16_14",
        "scene_id": manifest.get("scene_id"),
        "method": "house_level_constraints_and_checks_roomwise_optimizer_only",
        "uses_joint_global_furniture_optimization": False,
        "roomwise_optimizer_required": bool(hard_failures),
        "passed": not hard_failures,
        "hard_failures": hard_failures,
        "checks": checks,
        "note": "House level defines and checks constraints; main placement optimization remains roomwise, with only light cross-room consistency repair.",
    }


def refresh_v16_13_quality_reports(manifest: dict[str, Any]) -> dict[str, Any]:
    manifest["functional_room_richness_v16_21p"] = compute_functional_room_richness_report_v16_21p(manifest)
    manifest["public_function_group_v16_13"] = compute_public_function_group_report_v16_13(manifest)
    manifest["asset_posterior_validation_v16_13"] = compute_asset_posterior_validation_v16_13(manifest)
    manifest["real_asset_coverage_v16_15"] = compute_real_asset_coverage_v16_15(manifest)
    manifest["house_consistency_v16_11"] = compute_house_consistency_report_v16_11(manifest)
    manifest["v16_13_layout_quality"] = compute_unified_layout_quality_v16_13(manifest)
    manifest["slot_driven_asset_contract_report_v16_17"] = compute_slot_driven_asset_contract_report_v16_17(manifest)
    if HOUSE_LEVEL_CHECKER_ENABLED:
        manifest["house_level_checker_v16_14"] = compute_house_level_checker_v16_14(manifest)
    return manifest


def build_scene_once(scene_index: int, seed_plan: dict[str, Any], pools: dict[str, list[dict[str, Any]]], rng: random.Random, *, prepared_manifest: dict[str, Any] | None = None) -> dict[str, Any]:
    scene_id = f"fullhome_asset_v16_{scene_index:03d}"
    bed_slots = None
    if prepared_manifest is None:
        plan = add_plan_topology(normalize_master_guest_room_roles_v16_21p(seed_plan),include_windows=False)
        plan = apply_scene_envelope_contract_v16_21p(plan)
        base_plan_id = str(plan.get("plan_id", "rplan_constrained"))
        plan["plan_id"] = f"{base_plan_id}_scene_{scene_index:03d}_v16_task_contract"
    else:
        if prepared_manifest.get('scene_id') != scene_id or prepared_manifest.get('seed') != SEED + scene_index:
            raise ValueError('Prepared layout identity does not match this scene')
        plan = copy.deepcopy(prepared_manifest['floor_plan'])
        bed_slots = copy.deepcopy([slot for slot in prepared_manifest['furniture_layout_slots'] if slot.get('role') == 'bed'])
    builder = LayoutBuilderV8(scene_index, plan, pools, rng, bed_slots=bed_slots)
    entities, missing, warnings = builder.build()
    roomwise_repairs = builder.repair_roomwise_layout_v16_11()
    roomwise_repairs_v16_14 = builder.repair_roomwise_layout_v16_14()
    public_group_optimization = optimize_public_function_groups_v16_13(builder)
    entities = builder.entities
    builder.metric_layout_contract['windows'] = build_window_contract_v14(plan)
    warnings = builder.placement_warnings
    completeness = relax_guest_wardrobe_completeness_v16_1f(base.mod.room_completeness(plan, entities))
    layout_validation = builder.validate_layout()
    pre_refresh_functional = compute_functional_room_richness_report_v16_21p(
        {
            "scene_id": scene_id,
            "floor_plan": plan,
            "entities": entities,
        }
    )
    if (
        completeness.get("passed")
        and layout_validation.get("passed")
        and pre_refresh_functional.get("passed")
    ):
        missing = []
    else:
        missing = list(dict.fromkeys(missing))
        for issue in pre_refresh_functional.get("missing_required") or []:
            marker = f"functional_required:{issue.get('room_id')}:{issue.get('module')}"
            if marker not in missing:
                missing.append(marker)
    task_contract = call_astra_task_plan_v16(NATURAL_LANGUAGE_TASK, plan)
    structured_validation = validate_task_contract_v16(task_contract, plan, entities, layout_validation)
    manifest = {
        "schema": "robohousegen.task_contract_scene.v16",
        "scene_id": scene_id,
        "seed": SEED + scene_index,
        "chain_version": CHAIN_VERSION,
        "natural_language_task": NATURAL_LANGUAGE_TASK,
        "source": "RoboHouseGen V16 task-contract pilot + RPLAN fixed shell + Astra global planner + deterministic asset layout; wall_thickness_0.20m",
        "floor_plan": plan,
        "rplan_topology_filter_v16_12": plan.get("rplan_topology_filter_v16_12"),
        "metric_layout_contract": builder.metric_layout_contract,
        "furniture_layout_slots": builder.furniture_layout_slots,
        "functional_slot_proposal_v16_56": build_functional_slot_proposal_report_v16_56(plan, builder.furniture_layout_slots),
        "task_contract_v16": task_contract,
        "structured_contract_validation_v16": structured_validation,
        "entities": entities,
        "room_completeness": completeness,
        "layout_validation": layout_validation,
        "roomwise_repairs_v16_11": roomwise_repairs,
        "roomwise_repairs_v16_14": roomwise_repairs_v16_14,
        "roomwise_strong_optimization_v16_14": {
            "schema": "robohousegen.roomwise_strong_optimization.v16_14",
            "enabled": USE_ROOMWISE_STRONG_OPT,
            "method": "roomwise_constraint_loss_repairs_before_validation",
            "changed_slot_count": len([repair for repair in roomwise_repairs_v16_14 if repair.get("kind") == "sync_wall_flush_slot_to_real_asset_pose"]),
            "repair_count": len(roomwise_repairs_v16_14),
            "repairs": roomwise_repairs_v16_14,
        },
        "public_group_optimization_v16_13": public_group_optimization,
        "selection_missing": missing,
        "placement_warnings": warnings,
        "asset_selection_v16_101": builder.asset_selection_report_v16_101(),
        "style_target": "task_contract_pilot_fixed_shell_cutaway; deterministic functional furniture groups plus VLM feedback hooks",
    }
    if USE_CONSTRAINT_FIRST_LAYOUT:
        manifest["constraint_first_layout_v16_10"] = build_constraint_first_layout_report(manifest, builder)
    refresh_v16_13_quality_reports(manifest)
    manifest["scene_manifest_v16"] = build_scene_manifest_v16(manifest)
    manifest["benchmark_episode_v16"] = build_benchmark_episode_v16(manifest)
    return manifest


def retarget_scene_identity(manifest: dict[str, Any], scene_index: int) -> dict[str, Any]:
    manifest = copy.deepcopy(manifest)
    manifest["scene_id"] = f"fullhome_asset_v16_{scene_index:03d}"
    manifest["seed"] = SEED + scene_index
    refresh_v16_13_quality_reports(manifest)
    manifest["scene_manifest_v16"] = build_scene_manifest_v16(manifest)
    manifest["benchmark_episode_v16"] = build_benchmark_episode_v16(manifest)
    return manifest


def candidate_is_hard_valid(manifest: dict[str, Any]) -> bool:
    slot_contract = manifest.get("slot_driven_asset_contract_report_v16_17") or {"passed": True}
    return bool(manifest.get("room_completeness", {}).get("passed")) and bool(manifest.get("layout_validation", {}).get("passed")) and bool(manifest.get("structured_contract_validation_v16", {}).get("passed")) and bool(slot_contract.get("passed", True))


def attach_garden_constraint_score(manifest: dict[str, Any], *, candidate_index: int, candidate_scene_index: int) -> dict[str, Any]:
    manifest = copy.deepcopy(manifest)
    score = compute_garden_constraint_report(manifest)
    hard_penalty = 0.0 if candidate_is_hard_valid(manifest) else 10000.0
    orientation_penalty = float((score.get("quality_metrics") or {}).get("orientation_score_penalty", 0.0))
    score["hard_validation_penalty"] = hard_penalty
    score["orientation_score_penalty"] = round(orientation_penalty, 5)
    score["selection_weighted_total"] = round(float(score["weighted_total"]) + hard_penalty + orientation_penalty, 5)
    manifest["garden_constraint_optimization_v16_4"] = {
        "enabled": USE_GARDEN_CONSTRAINT_OPT,
        "candidate_index": candidate_index,
        "candidate_scene_index": candidate_scene_index,
        "candidate_count": GARDEN_OPT_CANDIDATES if USE_GARDEN_CONSTRAINT_OPT else 1,
        "selected_score": score,
    }
    return manifest


def build_scene(scene_index: int, seed_plan: dict[str, Any], pools: dict[str, list[dict[str, Any]]], rng: random.Random) -> dict[str, Any]:
    if USE_SINGLE_LAYOUT_GLOBAL_OPT:
        manifest = build_scene_once(scene_index, seed_plan, pools, rng)
        manifest = optimize_single_layout_manifest(manifest)
        refresh_v16_13_quality_reports(manifest)
        manifest["scene_manifest_v16"] = build_scene_manifest_v16(manifest)
        manifest["benchmark_episode_v16"] = build_benchmark_episode_v16(manifest)
        return manifest

    if not USE_GARDEN_CONSTRAINT_OPT or GARDEN_OPT_CANDIDATES <= 1:
        manifest = build_scene_once(scene_index, seed_plan, pools, rng)
        return attach_garden_constraint_score(manifest, candidate_index=0, candidate_scene_index=scene_index)

    candidates: list[dict[str, Any]] = []
    candidate_summaries: list[dict[str, Any]] = []
    for candidate_index in range(GARDEN_OPT_CANDIDATES):
        candidate_scene_index = scene_index + candidate_index * max(1, SCENE_COUNT)
        candidate_rng = random.Random(SEED + scene_index * 1009 + candidate_index * 9173)
        candidate = build_scene_once(candidate_scene_index, copy.deepcopy(seed_plan), pools, candidate_rng)
        candidate = attach_garden_constraint_score(candidate, candidate_index=candidate_index, candidate_scene_index=candidate_scene_index)
        selected_score = candidate["garden_constraint_optimization_v16_4"]["selected_score"]
        candidate_summaries.append({
            "candidate_index": candidate_index,
            "candidate_scene_index": candidate_scene_index,
            "scene_id": candidate.get("scene_id"),
            "room_completeness_passed": bool(candidate.get("room_completeness", {}).get("passed")),
            "layout_validation_passed": bool(candidate.get("layout_validation", {}).get("passed")),
            "structured_contract_passed": bool(candidate.get("structured_contract_validation_v16", {}).get("passed")),
            "weighted_total": selected_score.get("weighted_total"),
            "selection_weighted_total": selected_score.get("selection_weighted_total"),
            "hard_validation_penalty": selected_score.get("hard_validation_penalty"),
            "orientation_score_penalty": selected_score.get("orientation_score_penalty"),
            "quality_metrics": selected_score.get("quality_metrics"),
            "component_totals": selected_score.get("component_totals"),
        })
        candidates.append(candidate)
    selected = choose_lowest_loss_manifest(candidates)
    selected = retarget_scene_identity(selected, scene_index)
    opt = selected.setdefault("garden_constraint_optimization_v16_4", {})
    opt["enabled"] = True
    opt["candidate_count"] = GARDEN_OPT_CANDIDATES
    opt["candidate_summaries"] = candidate_summaries
    opt["selected_candidate_index"] = opt.get("candidate_index")
    return selected


def prepare_layout_asset_pools() -> tuple[dict[str, list[dict[str, Any]]], dict[str, Any]]:
    if PROCEDURAL_ALGORITHM_ONLY:
        return procedural_fallback_asset_pools(), {
            "enabled": False,
            "reason": "procedural_algorithm_only",
            "real_catalog_scan": False,
        }
    pools = load_asset_pools_v16_13()
    report = inject_room_conditioned_asset_pools_v16_20(pools)
    return apply_asset_semantic_contract_overlay_v16_17(pools), report


def enforce_procedural_baseline_contract(manifest: dict[str, Any]) -> None:
    # Late slot-specific replacements must not import source geometry into the
    # procedural baseline: the existing renderer builds the chosen slot extents.
    converted = 0
    for entity in manifest.get("entities", []):
        kind = str(entity.get("replaces_procedural_kind") or entity.get("procedural_kind") or entity.get("role") or "asset")
        if entity.get("runtime_path") or entity.get("canonical_path") or not entity.get("procedural_kind"):
            converted += 1
        entity["procedural_kind"] = kind
        entity["asset_id"] = "procedural:" + kind
        entity["source"] = "RoboHouseGenProcedural"
        entity["suffix"] = ".procedural"
        for key in ("runtime_path", "canonical_path", "asset_sha256", "runtime_sha256", "real_asset_binding", "canonical_transform"):
            entity.pop(key, None)
    manifest["procedural_baseline_contract"] = {
        "mode": "PROCEDURAL_ALGORITHM_ONLY",
        "converted_entity_count": converted,
        "entity_count": len(manifest.get("entities", [])),
        "preserved_layout_fields": ["dimensions_m", "center_xy_m", "base_z_m", "yaw_deg", "layout_slot_id", "supported_by"],
    }
    manifest["scene_manifest_v16"] = build_scene_manifest_v16(manifest)
    manifest["benchmark_episode_v16"] = build_benchmark_episode_v16(manifest)


def main() -> None:
    started = time.perf_counter()
    OUT_ROOT.mkdir(parents=True, exist_ok=True)
    BATCH_ASSET_USE_COUNTS_V16_101.clear()
    BATCH_ASSET_SELECTION_SCENES_V16_101.clear()
    rng = random.Random(SEED)
    seed_plans = load_seed_plans()
    pools_started = time.perf_counter()
    pools, room_conditioned_report = prepare_layout_asset_pools()
    room_conditioned_report["pool_prepare_elapsed_s"] = round(time.perf_counter() - pools_started, 6)
    pool_summary = {
        role: {
            "candidate_count": len(pool),
            "sources": sorted({str(item.get("source")) for item in pool}),
            "suffixes": sorted({str(item.get("suffix")) for item in pool}),
            "top_asset_ids": [item["asset_id"] for item in pool[:5]],
        }
        for role, pool in pools.items()
    }
    scene_reports = []
    optimizer_scene_reports = []
    all_entities: list[dict[str, Any]] = []
    for scene_index in range(SCENE_COUNT):
        manifest = build_scene(scene_index, seed_plans[scene_index], pools, rng)
        manifest['metric_layout_contract']['windows'] = build_window_contract_v14(manifest['floor_plan'])
        manifest['scene_manifest_v16'] = build_scene_manifest_v16(manifest)
        if PROCEDURAL_ALGORITHM_ONLY:
            enforce_procedural_baseline_contract(manifest)
        manifest["room_conditioned_asset_retrieval_v16_19"] = dict(room_conditioned_report)
        manifest["soft_furnishing_usage_v16_78"] = build_soft_furnishing_usage_report_v16_78(manifest.get("entities", []))
        scene_dir = OUT_ROOT / manifest["scene_id"]
        scene_dir.mkdir(parents=True, exist_ok=True)
        path = scene_dir / "composition_manifest.runtime.json"
        path.write_text(json.dumps(manifest, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        (scene_dir / "task_contract_v16.json").write_text(json.dumps(manifest.get("task_contract_v16", {}), indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        (scene_dir / "SceneManifest.v16.json").write_text(json.dumps(manifest.get("scene_manifest_v16", {}), indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        (scene_dir / "BenchmarkEpisode.v16.json").write_text(json.dumps(manifest.get("benchmark_episode_v16", {}), indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        all_entities.extend(manifest["entities"])
        opt_report = manifest.get("garden_constraint_optimization_v16_4") or {}
        single_opt_report = manifest.get("single_layout_global_optimization_v16_7") or {}
        house_consistency = manifest.get("house_consistency_v16_11") or {}
        optimizer_scene_reports.append({
            "scene_id": manifest["scene_id"],
            "enabled": bool(opt_report.get("enabled")),
            "candidate_count": opt_report.get("candidate_count"),
            "selected_candidate_index": opt_report.get("selected_candidate_index", opt_report.get("candidate_index")),
            "selected_score": opt_report.get("selected_score"),
            "candidate_summaries": opt_report.get("candidate_summaries", []),
            "single_layout_global_optimization_v16_7": single_opt_report,
            "house_consistency_v16_11": house_consistency,
            "public_group_optimization_v16_13": manifest.get("public_group_optimization_v16_13") or {},
            "v16_13_layout_quality": manifest.get("v16_13_layout_quality") or {},
            "real_asset_coverage_v16_15": manifest.get("real_asset_coverage_v16_15") or {},
            "slot_driven_asset_contract_report_v16_17": manifest.get("slot_driven_asset_contract_report_v16_17") or {},
            "room_conditioned_asset_retrieval_v16_19": manifest.get("room_conditioned_asset_retrieval_v16_19") or {},
            "soft_furnishing_usage_v16_78": manifest.get("soft_furnishing_usage_v16_78") or {},
            "functional_room_richness_v16_21p": manifest.get("functional_room_richness_v16_21p") or {},
            "roomwise_strong_optimization_v16_14": manifest.get("roomwise_strong_optimization_v16_14") or {},
            "house_level_checker_v16_14": manifest.get("house_level_checker_v16_14") or {},
        })
        scene_reports.append({
            "scene_id": manifest["scene_id"],
            "scene_dir": str(scene_dir),
            "manifest": str(path),
            "rplan_source_file": manifest["floor_plan"].get("rplan_source_file"),
            "rplan_topology_filter_score": ((manifest.get("rplan_topology_filter_v16_12") or {}).get("selected_score") or {}).get("score"),
            "rplan_topology_filter_selected_plan_id": (manifest.get("rplan_topology_filter_v16_12") or {}).get("selected_plan_id"),
            "rplan_topology_filter_selected_plan_index": (manifest.get("rplan_topology_filter_v16_12") or {}).get("selected_plan_index"),
            "entity_count": len(manifest["entities"]),
            "layout_slot_count": len(manifest.get("furniture_layout_slots", [])),
            "metric_portal_count": len((manifest.get("metric_layout_contract") or {}).get("portals", [])),
            "door_count": len(manifest["floor_plan"].get("doors", [])),
            "adjacency_count": len(manifest["floor_plan"].get("topology_adjacencies", [])),
            "room_completeness_passed": manifest["room_completeness"]["passed"],
            "layout_validation_passed": manifest["layout_validation"]["passed"],
            "structured_contract_passed": manifest.get("structured_contract_validation_v16", {}).get("passed"),
            "task_contract_status": manifest.get("task_contract_v16", {}).get("status"),
            "door_blocker_count": manifest["layout_validation"]["door_blocker_count"],
            "wall_relation_warning_count": manifest["layout_validation"]["wall_relation_warning_count"],
            "functional_overlap_count": manifest["layout_validation"].get("functional_overlap_count", 0),
            "semantic_group_warning_count": manifest["layout_validation"].get("semantic_group_warning_count", 0),
            "slot_adherence_warning_count": manifest["layout_validation"].get("slot_adherence_warning_count", 0),
            "garden_constraint_weighted_total": (opt_report.get("selected_score") or {}).get("weighted_total"),
            "garden_constraint_selection_total": (opt_report.get("selected_score") or {}).get("selection_weighted_total"),
            "single_layout_global_opt_enabled": bool(single_opt_report.get("enabled")),
            "single_layout_before_selection_total": (single_opt_report.get("before_score") or {}).get("selection_weighted_total"),
            "single_layout_after_selection_total": (single_opt_report.get("after_score") or {}).get("selection_weighted_total"),
            "single_layout_changed_entity_count": len(single_opt_report.get("changed_entities", [])) if isinstance(single_opt_report, dict) else 0,
            "house_consistency_score": house_consistency.get("overall_score"),
            "house_consistency_passed": house_consistency.get("passed"),
            "roomwise_repair_count_v16_11": len(manifest.get("roomwise_repairs_v16_11", [])),
            "roomwise_repair_count_v16_14": len(manifest.get("roomwise_repairs_v16_14", [])),
            "house_level_checker_v16_14": manifest.get("house_level_checker_v16_14") or {},
            "house_level_checker_passed": (manifest.get("house_level_checker_v16_14") or {}).get("passed"),
            "public_function_group_v16_13": manifest.get("public_function_group_v16_13") or {},
            "asset_posterior_validation_v16_13": manifest.get("asset_posterior_validation_v16_13") or {},
            "real_asset_coverage_v16_15": manifest.get("real_asset_coverage_v16_15") or {},
            "slot_driven_asset_contract_report_v16_17": manifest.get("slot_driven_asset_contract_report_v16_17") or {},
            "room_conditioned_asset_retrieval_v16_19": manifest.get("room_conditioned_asset_retrieval_v16_19") or {},
            "soft_furnishing_usage_v16_78": manifest.get("soft_furnishing_usage_v16_78") or {},
            "functional_room_richness_v16_21p": manifest.get("functional_room_richness_v16_21p") or {},
            "v16_13_layout_quality": manifest.get("v16_13_layout_quality") or {},
            "public_group_optimization_v16_13": manifest.get("public_group_optimization_v16_13") or {},
            "selection_missing": manifest["selection_missing"],
            "placement_warning_count": len(manifest.get("placement_warnings", [])),
        })
    by_role: defaultdict[str, list[str]] = defaultdict(list)
    for item in all_entities:
        by_role[item["role"]].append(item["asset_id"])
    reuse_summary = {
        role: {
            "placements": len(asset_ids),
            "unique_asset_ids": len(set(asset_ids)),
            "reuse_ratio_unique_over_placements": round(len(set(asset_ids)) / max(1, len(asset_ids)), 3),
        }
        for role, asset_ids in sorted(by_role.items())
    }
    soft_furnishing_usage_reports = [
        item.get("soft_furnishing_usage_v16_78") or {}
        for item in optimizer_scene_reports
    ]
    soft_furnishing_used_by_role: defaultdict[str, int] = defaultdict(int)
    soft_furnishing_used_by_module: defaultdict[str, int] = defaultdict(int)
    for usage in soft_furnishing_usage_reports:
        for role, count in (usage.get("used_by_role") or {}).items():
            soft_furnishing_used_by_role[str(role)] += int(count or 0)
        for module, count in (usage.get("used_by_module") or {}).items():
            soft_furnishing_used_by_module[str(module)] += int(count or 0)
    report = {
        "schema": "robohousegen.task_contract_selection_report.v16",
        "output_root": str(OUT_ROOT),
        "scene_count": SCENE_COUNT,
        "seed": SEED,
        "rplan_seed_file": str(RPLAN_SEEDS),
        "runtime_root": str(SHARED_RUNTIME_ROOT),
        "chain_version": CHAIN_VERSION,
        "natural_language_task": NATURAL_LANGUAGE_TASK,
        "asset_pool": {
            "source": ASSET_POOL_SOURCE,
            "fallback_allowed": ALLOW_PROCEDURAL_ASSET_FALLBACK,
            "strict_real_asset_coverage_v16_15": STRICT_REAL_ASSET_COVERAGE_ENABLED,
            "load_error": ASSET_POOL_LOAD_ERROR,
            "filter_report_v16_13b": ASSET_POOL_FILTER_REPORT,
            "soft_furnishing_overlay_v16_78": SOFT_FURNISHING_POOL_REPORT,
            "note": "procedural_fallback is for layout-chain smoke tests when the real asset index is unavailable; it is not a real-asset generation result.",
        },
        "soft_furnishing_usage_v16_78": {
            "schema": "robohousegen.soft_furnishing_usage_summary.v16_78",
            "scene_count": SCENE_COUNT,
            "used_count": sum(int((usage.get("used_count") or 0)) for usage in soft_furnishing_usage_reports),
            "used_by_role": dict(sorted(soft_furnishing_used_by_role.items())),
            "used_by_module": dict(sorted(soft_furnishing_used_by_module.items())),
            "passed": sum(int((usage.get("used_count") or 0)) for usage in soft_furnishing_usage_reports) > 0
            if SOFT_FURNISHING_POOL_REPORT.get("enabled")
            else None,
        },
        "room_conditioned_asset_retrieval_v16_19": room_conditioned_report,
        "real_asset_coverage_v16_15": {
            "enabled": STRICT_REAL_ASSET_COVERAGE_ENABLED,
            "required_roles": sorted(CRITICAL_REAL_ASSET_ROLES_V16_15),
            "passed_count": sum(
                1
                for item in optimizer_scene_reports
                if bool((item.get("real_asset_coverage_v16_15") or {}).get("passed"))
            ),
            "avg_real_required_ratio": round(
                sum(float((item.get("real_asset_coverage_v16_15") or {}).get("real_required_ratio", 0.0) or 0.0) for item in optimizer_scene_reports)
                / max(1, len(optimizer_scene_reports)),
                5,
            ),
            "missing_critical_roles": sorted({
                role
                for item in optimizer_scene_reports
                for role in ((item.get("real_asset_coverage_v16_15") or {}).get("missing_critical_roles") or [])
            }),
            "procedural_critical_roles": sorted({
                role
                for item in optimizer_scene_reports
                for role in ((item.get("real_asset_coverage_v16_15") or {}).get("procedural_critical_role_counts") or {}).keys()
            }),
        },
        "slot_driven_asset_contract_v16_17": {
            "enabled": SLOT_DRIVEN_ASSET_CONTRACT_ENABLED,
            "required_roles": sorted(SLOT_CONTRACT_CRITICAL_ROLES_V16_17),
            "passed_count": sum(
                1
                for item in optimizer_scene_reports
                if bool((item.get("slot_driven_asset_contract_report_v16_17") or {}).get("passed"))
            ),
            "critical_slots_total": sum(
                int((item.get("slot_driven_asset_contract_report_v16_17") or {}).get("critical_slots_total", 0) or 0)
                for item in optimizer_scene_reports
            ),
            "critical_slots_procedural_fallback": sum(
                int((item.get("slot_driven_asset_contract_report_v16_17") or {}).get("critical_slots_procedural_fallback", 0) or 0)
                for item in optimizer_scene_reports
            ),
            "forbidden_role_violation_count": sum(
                len((item.get("slot_driven_asset_contract_report_v16_17") or {}).get("forbidden_role_violations") or [])
                for item in optimizer_scene_reports
            ),
            "critical_slot_failures": sorted({
                failure
                for item in optimizer_scene_reports
                for failure in ((item.get("slot_driven_asset_contract_report_v16_17") or {}).get("critical_slot_failures") or [])
            }),
        },
        "rplan_topology_filter_v16_12": RPLAN_TOPOLOGY_FILTER_REPORT,
        "garden_constraint_opt": {
            "enabled": USE_GARDEN_CONSTRAINT_OPT,
            "candidate_count": GARDEN_OPT_CANDIDATES,
            "avg_weighted_total": round(sum(float((item.get("selected_score") or {}).get("weighted_total", 0.0)) for item in optimizer_scene_reports) / max(1, len(optimizer_scene_reports)), 5),
            "avg_selection_weighted_total": round(sum(float((item.get("selected_score") or {}).get("selection_weighted_total", 0.0)) for item in optimizer_scene_reports) / max(1, len(optimizer_scene_reports)), 5),
        },
        "single_layout_global_opt": {
            "enabled": USE_SINGLE_LAYOUT_GLOBAL_OPT,
            "candidate_count": 1,
            "avg_before_selection_weighted_total": round(sum(float(((item.get("single_layout_global_optimization_v16_7") or {}).get("before_score") or {}).get("selection_weighted_total", 0.0)) for item in optimizer_scene_reports) / max(1, len(optimizer_scene_reports)), 5),
            "avg_after_selection_weighted_total": round(sum(float(((item.get("single_layout_global_optimization_v16_7") or {}).get("after_score") or {}).get("selection_weighted_total", 0.0)) for item in optimizer_scene_reports) / max(1, len(optimizer_scene_reports)), 5),
            "changed_entity_total": sum(len((item.get("single_layout_global_optimization_v16_7") or {}).get("changed_entities", [])) for item in optimizer_scene_reports),
        },
        "house_consistency_v16_11": {
            "method": "roomwise_optimization_with_house_consistency_check",
            "uses_joint_global_furniture_optimization": False,
            "avg_overall_score": round(sum(float(((item.get("house_consistency_v16_11") or {}).get("overall_score", 0.0))) for item in optimizer_scene_reports) / max(1, len(optimizer_scene_reports)), 3),
            "passed_count": sum(1 for item in optimizer_scene_reports if bool((item.get("house_consistency_v16_11") or {}).get("passed"))),
        },
        "roomwise_strong_optimization_v16_14": {
            "enabled": USE_ROOMWISE_STRONG_OPT,
            "method": "single_room_constraint_optimization_with_house_level_check",
            "repair_total": sum(len((item.get("roomwise_strong_optimization_v16_14") or {}).get("repairs", [])) for item in optimizer_scene_reports),
            "changed_slot_total": sum(int((item.get("roomwise_strong_optimization_v16_14") or {}).get("changed_slot_count", 0) or 0) for item in optimizer_scene_reports),
        },
        "house_level_checker_v16_14": {
            "enabled": HOUSE_LEVEL_CHECKER_ENABLED,
            "uses_joint_global_furniture_optimization": False,
            "passed_count": sum(1 for item in optimizer_scene_reports if bool((item.get("house_level_checker_v16_14") or {}).get("passed"))),
            "hard_failures": sorted({
                failure
                for item in optimizer_scene_reports
                for failure in ((item.get("house_level_checker_v16_14") or {}).get("hard_failures") or [])
            }),
        },
        "public_group_optimization_v16_13": {
            "enabled": PUBLIC_GROUP_OPT_ENABLED,
            "max_passes": PUBLIC_GROUP_OPT_MAX_PASSES,
            "step_m": PUBLIC_GROUP_OPT_STEP_M,
            "changed_entity_total": sum(
                len((item.get("public_group_optimization_v16_13") or {}).get("changed_entities", []))
                for item in optimizer_scene_reports
            ),
            "improved_count": sum(
                1
                for item in optimizer_scene_reports
                if bool((item.get("public_group_optimization_v16_13") or {}).get("improved"))
            ),
        },
        "v16_13_layout_quality": {
            "avg_weighted_total": round(
                sum(float((item.get("v16_13_layout_quality") or {}).get("weighted_total", 0.0) or 0.0) for item in optimizer_scene_reports)
                / max(1, len(optimizer_scene_reports)),
                5,
            ),
            "passed_count": sum(
                1
                for item in optimizer_scene_reports
                if bool((item.get("v16_13_layout_quality") or {}).get("passed"))
            ),
        },
        "wall_thickness_m": base.mod.WALL_THICKNESS_M,
        "wall_height_m": SCENE_WALL_HEIGHT_M,
        "default_door_width_m": DOOR_WIDTH_M,
        "default_door_height_m": DOOR_HEIGHT_M,
        "ceiling_contract_v16_21p": build_ceiling_contract_v16_21p({}),
        "pool_summary": pool_summary,
        "scene_reports": scene_reports,
        "asset_reuse_summary": reuse_summary,
        "asset_selection_v16_101": {
            "schema": "robohousegen.asset_selection_batch_report.v16_101",
            "router_version": ASSET_SELECTION_ROUTER_VERSION_V16_101,
            "reuse_penalty": ASSET_REUSE_PENALTY_V16_101,
            "scenes": {str(k): v for k, v in sorted(BATCH_ASSET_SELECTION_SCENES_V16_101.items())},
            "batch_asset_use_counts": {f"{role}:{asset_id}": count for (role, asset_id), count in sorted(BATCH_ASSET_USE_COUNTS_V16_101.items())},
        },
        "elapsed_s": round(time.perf_counter() - started, 3),
    }
    (OUT_ROOT / "selection_report.json").write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    optimizer_report = {
        "schema": "robohousegen.gardendesigner_constraint_optimizer_report.v16_4",
        "output_root": str(OUT_ROOT),
        "enabled": USE_GARDEN_CONSTRAINT_OPT,
        "candidate_count": GARDEN_OPT_CANDIDATES,
        "single_layout_global_opt_enabled": USE_SINGLE_LAYOUT_GLOBAL_OPT,
        "rplan_topology_filter_v16_12": RPLAN_TOPOLOGY_FILTER_REPORT,
        "weights": dict(GARDEN_LOSS_WEIGHTS),
        "scenes": optimizer_scene_reports,
    }
    (OUT_ROOT / "layout_optimizer_report.json").write_text(json.dumps(optimizer_report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(json.dumps({
        "output_root": str(OUT_ROOT),
        "scene_count": SCENE_COUNT,
        "garden_constraint_opt": report["garden_constraint_opt"],
        "selection_elapsed_s": report["elapsed_s"],
        "passed_completeness": sum(1 for s in scene_reports if s["room_completeness_passed"]),
        "passed_layout_validation": sum(1 for s in scene_reports if s["layout_validation_passed"]),
        "passed_structured_contract": sum(1 for s in scene_reports if s.get("structured_contract_passed")),
        "real_asset_coverage_v16_15": report["real_asset_coverage_v16_15"],
        "total_entities": len(all_entities),
        "scene_reports": scene_reports,
        "pool_candidate_counts": {role: info["candidate_count"] for role, info in pool_summary.items()},
    }, indent=2, ensure_ascii=False), flush=True)


if __name__ == "__main__":
    main()
