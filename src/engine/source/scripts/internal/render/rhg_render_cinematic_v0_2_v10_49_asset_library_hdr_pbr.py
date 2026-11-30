#!/usr/bin/env python3
from __future__ import annotations
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[5]))
import rhg_paths

import argparse
import colorsys
import copy
import json
import math
import os
from pathlib import Path
from typing import Any, Mapping, Sequence


SCHEMA = "robohavengen.render.cinematic.v0_2"
BRANCH = "robohavengen_render_v0_2"
DEFAULT_ASSET_LIBRARY_ROOT = Path(os.environ.get("RHG_VISUAL_ASSET_ROOT", '${RHG_LIBRARY_ROOT}'))


def _asset_library_path(*parts: str) -> str:
    return str(DEFAULT_ASSET_LIBRARY_ROOT.joinpath(*parts))


ASSET_LIBRARY_HDRI_SUN_BLUE_SKY = _asset_library_path(
    "hdri",
    "sky_collection_20261004_234305",
    "05-高阶天空HDRI贴图",
    "1433 Sun Blue Sky",
    "1433 Sun Blue Sky.hdr",
)
ASSET_LIBRARY_BEIGE_WALL_002 = _asset_library_path(
    "materials",
    "polyhaven_gap_fill_20261005",
    "textures",
    "beige_wall_002",
)
ASSET_LIBRARY_BEIGE_WALL_001 = _asset_library_path(
    "materials",
    "polyhaven_gap_fill_20261005",
    "textures",
    "beige_wall_001",
)
ASSET_LIBRARY_WOOD_FLOORING_040 = _asset_library_path(
    "materials",
    "pbr_upload_20261005",
    "木纹",
    "WoodFlooring040",
    "4K",
)
ASSET_LIBRARY_WOOD_FINE_001 = _asset_library_path(
    "materials",
    "pbr_upload_20261005",
    "木纹",
    "WoodFine001",
    "3K",
)


DEFAULT_CONFIG: dict[str, Any] = {
    "schema": SCHEMA,
    "render_branch": BRANCH,
    "layout_generation": "disabled",
    "material_policy": {
        "preserve_source_materials": True,
        "enhance_structural_shell_materials": True,
        "cinematic_preview_material_response": True,
        "reference_reflection_response": True,
        "screen_material_guard": True,
        "screen_base_color": [0.018, 0.019, 0.018, 1.0],
        "screen_roughness": 0.30,
        "screen_specular_ior_level": 0.58,
        "preview_roughness_floor": 0.58,
        "preview_specular_ior_level_ceiling": 0.35,
        "reference_shell_material_tone": {
            "enabled": False,
            "roles": {},
        },
        "reflection_targets": {
            "wood_floor": {"roughness": 0.36, "specular_ior_level": 0.62, "coat_weight": 0.04, "coat_roughness": 0.38},
            "stone_or_marble": {"roughness": 0.24, "specular_ior_level": 0.72, "coat_weight": 0.10, "coat_roughness": 0.24},
            "glass": {"roughness": 0.08, "specular_ior_level": 0.80, "coat_weight": 0.12, "coat_roughness": 0.12},
            "cabinet_or_table": {"roughness": 0.44, "specular_ior_level": 0.54, "coat_weight": 0.03, "coat_roughness": 0.38},
            "metal_appliance": {"roughness": 0.28, "specular_ior_level": 0.70, "coat_weight": 0.06, "coat_roughness": 0.22},
        },
        "procedural_fallback_materials": "allowed_only_for_missing_assets",
        "unsupported_basisu": "blocked_without_conversion_report",
    },
    "pbr_material_pass": {
        "enabled": False,
        "scope": "disabled",
        "preserve_image_textures": True,
        "roles": {},
    },
    "render": {
        "engine": "CYCLES",
        "device": "GPU",
        "resolution_x": 1920,
        "resolution_y": 1080,
        "resolution_percentage": 100,
        "samples": 256,
        "preview_samples": 96,
        "denoise": True,
        "file_format": "PNG",
        "transparent": False,
    },
    "color_management": {
        "view_transform": "AgX",
        "look": "Medium High Contrast",
        "exposure": 0.0,
        "gamma": 1.0,
    },
    "lighting": {
        "world_color": [0.86, 0.84, 0.80],
        "world_strength": 0.38,
        "sun_energy": 1.6,
        "key_area_energy": 900.0,
        "fill_area_energy": 110.0,
        "camera_fill_energy": 32.0,
        "key_cast_shadow": True,
        "fill_cast_shadow": True,
        "camera_fill_cast_shadow": True,
        "softbox_size_m": 5.2,
        "camera_fill_size_m": 4.0,
        "studio_light_scale": 1.75,
    },
    "reference_lighting": {
        "enabled": True,
        "warm_track_lights_enabled": True,
        "warm_track_light_count": 2,
        "warm_track_light_energy": 55.0,
        "warm_track_light_size_m": 0.85,
        "warm_track_light_color": [1.0, 0.86, 0.68],
        "reflection_kicker_enabled": True,
        "reflection_kicker_energy": 70.0,
        "reflection_kicker_size_m": 1.25,
        "reflection_kicker_color": [1.0, 0.93, 0.82],
        "accent_cast_shadow": True,
    },
    "reference_photo_profile": {
        "enabled": False,
        "name": "cinematic_preview",
        "style_target": "material_preserving_clean_preview",
        "natural_light_model": "balanced_area_sun",
        "ceiling_height_m": 3.0,
        "ceiling_bounds_source": "room_bounds_xy_m",
        "ceiling_overhang_m": 0.06,
        "ceiling_thickness_m": 0.04,
        "ceiling_material": "reference_photo_warm_white_ceiling",
        "upper_background_enclosure_enabled": False,
        "upper_background_enclosure_bottom_z_m": 2.35,
        "upper_background_enclosure_thickness_m": 0.08,
        "upper_background_enclosure_material": "reference_photo_warm_upper_enclosure",
        "upper_background_enclosure_cast_shadow": False,
        "camera_facing_background_wall_enabled": False,
        "camera_facing_background_wall_bottom_z_m": 2.34,
        "camera_facing_background_wall_thickness_m": 0.06,
        "camera_facing_background_wall_material": "reference_photo_warm_background_wall",
        "camera_facing_background_wall_cast_shadow": False,
        "track_light_count": 2,
        "track_light_length_m": 3.4,
        "track_light_spacing_m": 1.25,
        "track_light_width_m": 0.045,
        "window_key_light_energy": 1150.0,
        "window_key_light_size_m": 3.2,
        "window_key_cast_shadow": True,
        "exterior_sun_area_enabled": True,
        "exterior_sun_area_energy": 700.0,
        "exterior_sun_area_size_m": 1.9,
        "exterior_sun_area_cast_shadow": True,
        "sun_patch_enabled": True,
        "sun_patch_energy": 2.8,
        "sun_patch_angle_rad": 0.055,
        "sun_patch_cast_shadow": True,
    },
    "environment": {
        "mode": "solid_world",
        "hdri_path": None,
        "hdri_strength": 0.70,
        "hdri_rotation_deg": 0.0,
        "show_hdri_background": False,
        "camera_background_color": [0.86, 0.84, 0.80],
        "camera_background_strength": 0.25,
    },
    "window_enhancement": {
        "enabled": True,
        "glass_color": [0.72, 0.82, 0.84, 0.42],
        "frame_color": [0.90, 0.90, 0.86, 1.0],
        "daylight_enabled": False,
        "daylight_area_energy": 260.0,
        "daylight_area_size_m": 2.4,
        "daylight_offset_m": 0.32,
        "daylight_cast_shadow": True,
        "backdrop_enabled": False,
        "backdrop_color": [0.62, 0.69, 0.62, 1.0],
        "backdrop_emission_strength": 0.28,
        "backdrop_offset_m": 0.10,
    },
    "camera": {
        "type": "PERSP",
        "height_m": 1.45,
        "target_height_m": 1.05,
        "lens_mm": 28,
        "sensor_width_mm": 32,
        "view_strategy": "room_level_horizontal_reference",
        "max_candidate_views": 5,
        "room_cutaway": True,
        "whole_home_overview_camera": "orthographic_isometric",
        "overview_wall_height_m": 1.05,
    },
    "outputs": {
        "room_level_preview": True,
        "whole_home_overview": True,
        "contact_sheet": True,
        "candidate_views": True,
        "qa_json": True,
    },
    "postprocess_color_grade": {
        "enabled": False,
        "saturation": 1.0,
        "contrast": 1.0,
        "warmth": 1.0,
    },
}


REFERENCE_PHOTO_PROFILE_ALIASES = {
    "reference_photo",
    "reference_photo_living",
    "reference_photo_living_v10",
    "v10_reference_photo",
}


REFERENCE_PHOTO_PBR_PROFILE_ALIASES = {
    "reference_photo_living_pbr",
    "reference_photo_pbr",
    "pbr_reference_photo",
    "reference_photo_living_pbr_v10_24",
    "photoreal_reference_photo",
}


REFERENCE_PHOTO_REALASSET_PROFILE_ALIASES = {
    "reference_photo_pbr_realasset",
    "realasset_reference_photo",
    "real_asset_reference_photo",
    "cvpr_realasset_reference_photo",
    "v10_44_realasset",
}

REFERENCE_PHOTO_REALASSET_ARCHVIZ_PROFILE_ALIASES = {
    "reference_photo_pbr_realasset_v10_45",
    "realasset_archviz_reference",
    "real_asset_archviz_reference",
    "cvpr_realasset_archviz",
    "v10_45_realasset",
}

REFERENCE_PHOTO_REALASSET_SUBTLE_FLOOR_PROFILE_ALIASES = {
    "reference_photo_pbr_realasset_v10_46",
    "realasset_archviz_subtle_floor",
    "real_asset_archviz_subtle_floor",
    "cvpr_realasset_archviz_subtle_floor",
    "v10_46_realasset",
}

REFERENCE_PHOTO_REALASSET_TEXTURED_FLOOR_PROFILE_ALIASES = {
    "reference_photo_pbr_realasset_v10_47",
    "realasset_archviz_textured_floor",
    "real_asset_archviz_textured_floor",
    "cvpr_realasset_archviz_textured_floor",
    "v10_47_realasset",
}

REFERENCE_PHOTO_REALASSET_LIGHT_FLOOR_PROFILE_ALIASES = {
    "reference_photo_pbr_realasset_v10_48",
    "realasset_archviz_light_floor",
    "real_asset_archviz_light_floor",
    "cvpr_realasset_archviz_light_floor",
    "v10_48_realasset",
}

REFERENCE_PHOTO_REALASSET_ASSET_LIBRARY_HDR_PROFILE_ALIASES = {
    "reference_photo_pbr_realasset_v10_49",
    "realasset_asset_library_hdr_pbr",
    "real_asset_asset_library_hdr_pbr",
    "cvpr_realasset_asset_library_hdr_pbr",
    "v10_49_realasset",
}


REFERENCE_PHOTO_PROFILE_OVERRIDES: dict[str, Any] = {
    "render": {
        "samples": 384,
        "preview_samples": 128,
    },
    "reference_photo_profile": {
        "enabled": True,
        "name": "reference_photo_living_v10",
        "style_target": "bright_warm_modern_interior_photo",
        "natural_light_model": "exterior_sun_portal_with_directional_sun",
        "ceiling_height_m": 3.0,
        "ceiling_bounds_source": "scene_bounds_xy_m",
        "ceiling_overhang_m": 3.0,
        "ceiling_thickness_m": 0.08,
        "ceiling_material": "reference_photo_warm_white_ceiling",
        "ceiling_base_color": [0.84, 0.79, 0.70, 1.0],
        "ceiling_roughness": 0.62,
        "ceiling_emission_strength": 0.12,
        "interior_shell_closure_enabled": True,
        "interior_shell_closure_bottom_z_m": 2.84,
        "interior_shell_closure_thickness_m": 0.06,
        "interior_shell_closure_scene_padding_m": 0.06,
        "interior_shell_closure_room_padding_m": 0.02,
        "interior_shell_closure_material": "reference_photo_warm_upper_closure",
        "interior_shell_closure_base_color": [0.82, 0.76, 0.66, 1.0],
        "interior_shell_closure_roughness": 0.66,
        "interior_shell_closure_emission_strength": 0.08,
        "upper_background_enclosure_enabled": False,
        "upper_background_enclosure_bottom_z_m": 2.34,
        "upper_background_enclosure_thickness_m": 0.08,
        "upper_background_enclosure_material": "reference_photo_warm_upper_enclosure",
        "upper_background_enclosure_cast_shadow": False,
        "camera_facing_background_wall_enabled": False,
        "camera_facing_background_wall_bottom_z_m": 2.34,
        "camera_facing_background_wall_thickness_m": 0.06,
        "camera_facing_background_wall_material": "reference_photo_warm_background_wall",
        "camera_facing_background_wall_cast_shadow": False,
        "track_light_count": 2,
        "track_light_length_m": 3.8,
        "track_light_spacing_m": 1.35,
        "track_light_width_m": 0.045,
        "window_key_light_energy": 500.0,
        "window_key_light_size_m": 2.7,
        "exterior_sun_area_enabled": True,
        "exterior_sun_area_energy": 700.0,
        "exterior_sun_area_size_m": 1.9,
        "exterior_sun_area_cast_shadow": True,
        "sun_patch_enabled": True,
        "sun_patch_energy": 3.0,
        "sun_patch_angle_rad": 0.04,
    },
    "camera": {
        "height_m": 1.28,
        "target_height_m": 1.24,
        "lens_mm": 20,
        "sensor_width_mm": 34,
        "room_cutaway": False,
        "view_strategy": "reference_photo_living_room_low_wide",
    },
    "lighting": {
        "world_color": [0.84, 0.80, 0.73],
        "world_strength": 0.07,
        "sun_energy": 1.45,
        "key_area_energy": 135.0,
        "fill_area_energy": 10.0,
        "camera_fill_energy": 1.5,
        "fill_cast_shadow": False,
        "camera_fill_cast_shadow": False,
        "softbox_size_m": 2.85,
        "camera_fill_size_m": 2.6,
        "studio_light_scale": 0.85,
    },
    "reference_lighting": {
        "warm_track_light_energy": 26.0,
        "reflection_kicker_energy": 38.0,
        "accent_cast_shadow": False,
    },
    "color_management": {
        "look": "Medium High Contrast",
        "exposure": -0.40,
    },
    "environment": {
        "hdri_strength": 0.32,
    },
    "window_enhancement": {
        "daylight_enabled": True,
        "daylight_area_energy": 260.0,
        "daylight_area_size_m": 2.0,
        "daylight_cast_shadow": False,
        "backdrop_enabled": True,
        "backdrop_color": [0.50, 0.60, 0.48, 1.0],
        "backdrop_emission_strength": 0.18,
        "backdrop_offset_m": 0.18,
    },
    "material_policy": {
        "preview_roughness_floor": 0.42,
        "preview_specular_ior_level_ceiling": 0.62,
        "reference_shell_material_tone": {
            "enabled": True,
            "roles": {
                "wall": {"base_color": [0.78, 0.72, 0.63, 1.0], "roughness": 0.62, "noise_scale": 36.0, "bump_strength": 0.010},
                "ceiling": {"base_color": [0.82, 0.77, 0.69, 1.0], "roughness": 0.64, "noise_scale": 30.0, "bump_strength": 0.008},
                "trim": {"base_color": [0.78, 0.68, 0.54, 1.0], "roughness": 0.44},
                "wood_floor": {"base_color": [0.58, 0.32, 0.16, 1.0], "highlight_color": [0.84, 0.54, 0.27, 1.0], "roughness": 0.34, "noise_scale": 55.0, "bump_strength": 0.018},
                "tile": {"base_color": [0.58, 0.56, 0.50, 1.0], "highlight_color": [0.76, 0.73, 0.65, 1.0], "roughness": 0.48, "noise_scale": 30.0, "bump_strength": 0.008},
                "rug": {"base_color": [0.52, 0.44, 0.36, 1.0], "roughness": 0.86, "noise_scale": 28.0, "bump_strength": 0.012},
            },
        },
        "reflection_targets": {
            "wood_floor": {"roughness": 0.24, "specular_ior_level": 0.74, "coat_weight": 0.08, "coat_roughness": 0.24},
            "glass": {"roughness": 0.04, "specular_ior_level": 0.84, "coat_weight": 0.12, "coat_roughness": 0.08},
            "cabinet_or_table": {"roughness": 0.32, "specular_ior_level": 0.62, "coat_weight": 0.06, "coat_roughness": 0.28},
            "metal_appliance": {"roughness": 0.22, "specular_ior_level": 0.76, "coat_weight": 0.08, "coat_roughness": 0.20},
        },
    },
    "postprocess_color_grade": {
        "enabled": True,
        "saturation": 1.42,
        "contrast": 1.08,
        "warmth": 1.04,
    },
}


REFERENCE_PHOTO_PBR_PROFILE_OVERRIDES: dict[str, Any] = {
    "reference_photo_profile": {
        "name": "reference_photo_pbr_v18_living_room_photoreal_benchmark",
        "two_point_perspective_enabled": True,
        "two_point_camera_shift_y": -0.12,
        "living_room_photoreal_benchmark_enabled": True,
        "living_room_photoreal_scope": "living_room_primary_benchmark_with_multi_room_outputs",
        "ceiling_bounds_source": "scene_bounds_xy_m",
        "ceiling_overhang_m": 4.0,
        "ceiling_thickness_m": 0.09,
        "ceiling_base_color": [0.78, 0.76, 0.70, 1.0],
        "ceiling_roughness": 0.62,
        "ceiling_emission_strength": 0.0,
        "interior_shell_closure_bottom_z_m": 2.18,
        "interior_shell_closure_base_color": [0.76, 0.74, 0.68, 1.0],
        "interior_shell_closure_roughness": 0.62,
        "interior_shell_closure_emission_strength": 0.0,
        "window_key_light_energy": 620.0,
        "window_key_light_size_m": 4.2,
        "window_key_light_color": [1.0, 0.95, 0.84],
        "exterior_sun_area_energy": 1180.0,
        "exterior_sun_area_size_m": 3.6,
        "exterior_sun_area_cast_shadow": True,
        "exterior_sun_area_color": [1.0, 0.94, 0.82],
        "sun_patch_energy": 4.25,
        "sun_patch_angle_rad": 0.020,
        "sun_patch_color": [1.0, 0.93, 0.80],
        "large_window_portal_enabled": True,
        "large_window_portal_visible_geometry": False,
        "large_window_portal_side": "west",
        "large_window_portal_glass_material": "reference_photo_large_window_soft_glass",
        "large_window_portal_frame_material": "reference_photo_large_window_matte_black_frame",
        "large_window_portal_backdrop_material": "reference_photo_large_window_soft_exterior",
        "large_window_portal_width_m": 2.7,
        "large_window_portal_height_m": 1.85,
        "large_window_portal_bottom_z_m": 0.56,
        "large_window_portal_thickness_m": 0.022,
        "large_window_portal_frame_width_m": 0.055,
        "large_window_portal_inset_m": 0.045,
        "large_window_portal_glass_color": [0.78, 0.88, 0.88, 0.36],
        "large_window_portal_frame_color": [0.028, 0.026, 0.022, 1.0],
        "large_window_portal_backdrop_color": [0.72, 0.82, 0.66, 1.0],
        "large_window_portal_backdrop_emission_strength": 0.42,
        "large_window_portal_light_energy": 690.0,
        "large_window_portal_light_size_m": 4.8,
        "large_window_portal_light_color": [1.0, 0.95, 0.84],
        "large_window_portal_light_cast_shadow": True,
        "bedroom_wallpaper_enabled": True,
        "bedroom_wallpaper_mode": "headboard_accent_wall",
        "bedroom_wallpaper_material": "reference_photo_bedroom_linen_wallpaper",
        "bedroom_wallpaper_bottom_z_m": 0.08,
        "bedroom_wallpaper_top_z_m": 2.78,
        "bedroom_wallpaper_thickness_m": 0.018,
        "bedroom_wallpaper_inset_m": 0.025,
        "bedroom_wallpaper_base_color": [0.70, 0.72, 0.70, 1.0],
        "bedroom_wallpaper_stripe_color": [0.56, 0.61, 0.61, 1.0],
        "bedroom_wallpaper_roughness": 0.74,
        "bedroom_wallpaper_bump_strength": 0.010,
        "bedroom_wallpaper_wave_scale": 7.0,
        "living_wall_styling_enabled": True,
        "living_wall_styling_mode": "media_wall_gallery",
        "living_wall_art_material": "reference_photo_living_wall_art_canvas",
        "living_wall_art_frame_material": "reference_photo_living_wall_art_frame",
        "living_wall_art_base_color": [0.82, 0.79, 0.70, 1.0],
        "living_wall_art_accent_color": [0.42, 0.48, 0.44, 1.0],
        "living_wall_art_frame_color": [0.08, 0.07, 0.06, 1.0],
        "living_wall_art_bottom_z_m": 1.32,
        "living_wall_art_height_m": 0.74,
        "living_wall_art_width_m": 0.58,
        "living_wall_art_thickness_m": 0.024,
        "ceiling_reveal_lines_enabled": True,
        "ceiling_reveal_line_material": "reference_photo_matte_black_ceiling_reveal",
        "ceiling_reveal_line_color": [0.025, 0.023, 0.020, 1.0],
        "ceiling_reveal_line_width_m": 0.028,
        "ceiling_reveal_line_depth_m": 0.018,
        "window_grazing_light_enabled": True,
        "window_grazing_light_energy": 690.0,
        "window_grazing_light_size_m": 3.9,
        "window_grazing_light_color": [1.0, 0.95, 0.84],
        "window_grazing_light_cast_shadow": True,
    },
    "lighting": {
        "world_strength": 0.0045,
        "key_area_energy": 24.0,
        "fill_area_energy": 0.18,
        "camera_fill_energy": 0.014,
    },
    "render": {
        "samples": 768,
        "preview_samples": 192,
    },
    "camera": {
        "lens_mm": 18,
    },
    "color_management": {
        "exposure": -1.18,
    },
    "window_enhancement": {
        "daylight_area_energy": 260.0,
        "daylight_area_size_m": 3.8,
        "daylight_cast_shadow": False,
        "backdrop_emission_strength": 0.20,
    },
    "postprocess_color_grade": {
        "enabled": True,
        "saturation": 1.08,
        "contrast": 1.18,
        "warmth": 1.0,
    },
    "outputs": {
        "room_views": True,
        "candidate_views": False,
    },
    "material_policy": {
        "screen_base_color": [0.006, 0.007, 0.006, 1.0],
        "screen_roughness": 0.12,
        "screen_specular_ior_level": 0.88,
        "screen_coat_weight": 0.22,
        "screen_coat_roughness": 0.12,
        "reflection_targets": {
            "wood_floor": {"roughness": 0.18, "specular_ior_level": 0.86, "coat_weight": 0.22, "coat_roughness": 0.14},
            "glass": {"roughness": 0.02, "specular_ior_level": 0.92, "coat_weight": 0.20, "coat_roughness": 0.04},
            "cabinet_or_table": {"roughness": 0.28, "specular_ior_level": 0.68, "coat_weight": 0.08, "coat_roughness": 0.22},
            "metal_appliance": {"roughness": 0.18, "specular_ior_level": 0.82, "coat_weight": 0.10, "coat_roughness": 0.16},
            "stone_or_marble": {"roughness": 0.18, "specular_ior_level": 0.78, "coat_weight": 0.14, "coat_roughness": 0.16},
        },
    },
    "pbr_material_pass": {
        "enabled": True,
        "scope": "structural_shell_and_hard_surfaces",
        "preserve_image_textures": True,
        "roles": {
            "wall": {
                "base_color": [0.66, 0.64, 0.59, 1.0],
                "highlight_color": [0.78, 0.76, 0.70, 1.0],
                "roughness": 0.66,
                "specular_ior_level": 0.42,
                "bump_strength": 0.018,
                "noise_scale": 72.0,
                "noise_detail": 6.0,
            },
            "ceiling": {
                "base_color": [0.72, 0.70, 0.65, 1.0],
                "highlight_color": [0.82, 0.80, 0.74, 1.0],
                "roughness": 0.64,
                "specular_ior_level": 0.40,
                "bump_strength": 0.012,
                "noise_scale": 38.0,
                "noise_detail": 5.0,
            },
            "trim": {
                "base_color": [0.78, 0.68, 0.54, 1.0],
                "roughness": 0.38,
                "specular_ior_level": 0.58,
                "coat_weight": 0.04,
                "coat_roughness": 0.30,
            },
            "wood_floor": {
                "base_color": [0.40, 0.24, 0.12, 1.0],
                "highlight_color": [0.82, 0.54, 0.28, 1.0],
                "roughness": 0.15,
                "specular_ior_level": 0.86,
                "coat_weight": 0.32,
                "coat_roughness": 0.14,
                "bump_strength": 0.042,
                "noise_scale": 144.0,
                "noise_detail": 12.0,
            },
            "tile": {
                "base_color": [0.52, 0.51, 0.46, 1.0],
                "highlight_color": [0.73, 0.71, 0.64, 1.0],
                "roughness": 0.38,
                "specular_ior_level": 0.62,
                "coat_weight": 0.04,
                "coat_roughness": 0.26,
                "bump_strength": 0.014,
                "noise_scale": 46.0,
                "noise_detail": 6.0,
            },
            "stone_or_marble": {
                "roughness": 0.20,
                "specular_ior_level": 0.76,
                "coat_weight": 0.12,
                "coat_roughness": 0.18,
            },
            "glass": {
                "roughness": 0.02,
                "specular_ior_level": 0.90,
                "coat_weight": 0.18,
                "coat_roughness": 0.04,
            },
            "cabinet_or_table": {
                "roughness": 0.30,
                "specular_ior_level": 0.66,
                "coat_weight": 0.08,
                "coat_roughness": 0.24,
            },
            "metal_appliance": {
                "roughness": 0.20,
                "specular_ior_level": 0.80,
                "coat_weight": 0.08,
                "coat_roughness": 0.18,
            },
        },
    },
}


REFERENCE_PHOTO_REALASSET_PROFILE_OVERRIDES: dict[str, Any] = {
    "reference_photo_profile": {
        "name": "reference_photo_pbr_realasset_v10_44",
        "style_target": "real_asset_archviz_preview_with_clean_materials",
        "window_key_light_energy": 720.0,
        "window_grazing_light_energy": 760.0,
        "exterior_sun_area_energy": 1320.0,
        "sun_patch_energy": 4.65,
        "sun_patch_angle_rad": 0.018,
    },
    "lighting": {
        "world_color": [0.84, 0.82, 0.76],
        "world_strength": 0.018,
        "fill_area_energy": 0.32,
        "camera_fill_energy": 0.018,
    },
    "color_management": {
        "exposure": -1.02,
        "look": "Medium High Contrast",
    },
    "environment": {
        "camera_background_color": [0.78, 0.78, 0.74],
        "camera_background_strength": 0.48,
    },
    "postprocess_color_grade": {
        "enabled": True,
        "saturation": 1.10,
        "contrast": 1.15,
        "warmth": 1.025,
    },
    "material_policy": {
        "real_asset_preview_material_sanitizer": {
            "enabled": True,
            "version": "v10_44_realasset_photoreal_preview",
            "preserve_tv_screen_black": True,
            "roles": {
                "kitchen:cabinet": {
                    "material_name": "v10_44_clean_oak_kitchen_cabinet",
                    "base_color": [0.68, 0.50, 0.32, 1.0],
                    "highlight_color": [0.86, 0.66, 0.42, 1.0],
                    "roughness": 0.34,
                    "specular_ior_level": 0.68,
                    "coat_weight": 0.10,
                    "coat_roughness": 0.22,
                    "noise_scale": 55.0,
                    "noise_detail": 9.0,
                    "bump_strength": 0.012,
                },
                "cabinet": {
                    "material_name": "v10_44_clean_light_wood_cabinet",
                    "base_color": [0.72, 0.56, 0.38, 1.0],
                    "highlight_color": [0.88, 0.72, 0.50, 1.0],
                    "roughness": 0.38,
                    "specular_ior_level": 0.62,
                    "coat_weight": 0.07,
                    "coat_roughness": 0.25,
                    "noise_scale": 42.0,
                    "noise_detail": 8.0,
                    "bump_strength": 0.010,
                },
                "wardrobe": {
                    "material_name": "v10_44_clean_wardrobe_oak",
                    "base_color": [0.62, 0.42, 0.25, 1.0],
                    "highlight_color": [0.82, 0.58, 0.34, 1.0],
                    "roughness": 0.40,
                    "specular_ior_level": 0.58,
                    "coat_weight": 0.06,
                    "coat_roughness": 0.28,
                    "noise_scale": 48.0,
                    "noise_detail": 8.0,
                    "bump_strength": 0.010,
                },
                "bed": {
                    "material_name": "v10_44_warm_linen_bed",
                    "base_color": [0.74, 0.73, 0.66, 1.0],
                    "highlight_color": [0.90, 0.88, 0.80, 1.0],
                    "roughness": 0.82,
                    "specular_ior_level": 0.28,
                    "coat_weight": 0.0,
                    "noise_scale": 34.0,
                    "noise_detail": 8.0,
                    "bump_strength": 0.018,
                },
                "sofa": {
                    "material_name": "v10_44_warm_linen_sofa",
                    "base_color": [0.70, 0.62, 0.54, 1.0],
                    "highlight_color": [0.88, 0.80, 0.70, 1.0],
                    "roughness": 0.78,
                    "specular_ior_level": 0.30,
                    "coat_weight": 0.0,
                    "noise_scale": 30.0,
                    "noise_detail": 8.0,
                    "bump_strength": 0.016,
                },
                "dining_table": {
                    "material_name": "v10_44_oak_dining_table",
                    "base_color": [0.70, 0.46, 0.24, 1.0],
                    "highlight_color": [0.90, 0.64, 0.34, 1.0],
                    "roughness": 0.32,
                    "specular_ior_level": 0.70,
                    "coat_weight": 0.10,
                    "coat_roughness": 0.18,
                    "noise_scale": 64.0,
                    "noise_detail": 9.0,
                    "bump_strength": 0.012,
                },
                "coffee_table": {
                    "material_name": "v10_44_oak_coffee_table",
                    "base_color": [0.66, 0.42, 0.23, 1.0],
                    "highlight_color": [0.84, 0.58, 0.34, 1.0],
                    "roughness": 0.30,
                    "specular_ior_level": 0.68,
                    "coat_weight": 0.10,
                    "coat_roughness": 0.18,
                    "noise_scale": 62.0,
                    "noise_detail": 9.0,
                    "bump_strength": 0.012,
                },
                "side_table": {
                    "material_name": "v10_44_oak_side_table",
                    "base_color": [0.66, 0.42, 0.23, 1.0],
                    "highlight_color": [0.84, 0.58, 0.34, 1.0],
                    "roughness": 0.32,
                    "specular_ior_level": 0.66,
                    "coat_weight": 0.08,
                    "coat_roughness": 0.20,
                    "noise_scale": 58.0,
                    "noise_detail": 8.0,
                    "bump_strength": 0.010,
                },
                "dining_chair": {
                    "material_name": "v10_44_warm_dining_chair",
                    "base_color": [0.62, 0.42, 0.25, 1.0],
                    "highlight_color": [0.80, 0.58, 0.34, 1.0],
                    "roughness": 0.42,
                    "specular_ior_level": 0.56,
                    "coat_weight": 0.04,
                    "coat_roughness": 0.28,
                    "noise_scale": 44.0,
                    "noise_detail": 7.0,
                    "bump_strength": 0.008,
                },
                "desk": {
                    "material_name": "v10_44_clean_oak_desk",
                    "base_color": [0.68, 0.46, 0.28, 1.0],
                    "highlight_color": [0.86, 0.64, 0.42, 1.0],
                    "roughness": 0.34,
                    "specular_ior_level": 0.64,
                    "coat_weight": 0.07,
                    "coat_roughness": 0.22,
                    "noise_scale": 52.0,
                    "noise_detail": 8.0,
                    "bump_strength": 0.010,
                },
            },
        },
    },
}


REFERENCE_PHOTO_REALASSET_ARCHVIZ_PROFILE_OVERRIDES: dict[str, Any] = {
    "reference_photo_profile": {
        "name": "reference_photo_pbr_realasset_v10_45",
        "style_target": "real_asset_archviz_reference_with_directional_window_light",
        "window_key_light_energy": 540.0,
        "window_key_light_size_m": 3.4,
        "window_grazing_light_energy": 460.0,
        "window_grazing_light_size_m": 3.1,
        "exterior_sun_area_energy": 1650.0,
        "exterior_sun_area_size_m": 2.35,
        "sun_patch_energy": 5.8,
        "sun_patch_angle_rad": 0.012,
        "large_window_portal_light_energy": 860.0,
        "large_window_portal_light_size_m": 3.7,
    },
    "lighting": {
        "world_strength": 0.0075,
        "fill_area_energy": 0.12,
        "camera_fill_energy": 0.008,
    },
    "color_management": {
        "exposure": -1.10,
        "look": "Medium High Contrast",
    },
    "environment": {
        "camera_background_strength": 0.30,
    },
    "postprocess_color_grade": {
        "enabled": True,
        "saturation": 1.13,
        "contrast": 1.22,
        "warmth": 1.015,
    },
    "material_policy": {
        "preview_roughness_floor": 0.34,
        "preview_specular_ior_level_ceiling": 0.72,
        "archviz_floor_grain": {
            "enabled": True,
            "version": "v10_45_archviz_floor_grain",
            "preserve_image_textures": True,
            "base_color": [0.48, 0.29, 0.14, 1.0],
            "highlight_color": [0.88, 0.58, 0.30, 1.0],
            "roughness": 0.18,
            "specular_ior_level": 0.86,
            "coat_weight": 0.26,
            "coat_roughness": 0.13,
            "wave_scale": 18.0,
            "wave_distortion": 7.0,
            "bump_strength": 0.026,
            "bump_distance": 0.035,
        },
        "reflection_targets": {
            "wood_floor": {"roughness": 0.16, "specular_ior_level": 0.88, "coat_weight": 0.28, "coat_roughness": 0.12},
            "glass": {"roughness": 0.016, "specular_ior_level": 0.94, "coat_weight": 0.22, "coat_roughness": 0.035},
            "cabinet_or_table": {"roughness": 0.24, "specular_ior_level": 0.76, "coat_weight": 0.16, "coat_roughness": 0.18},
            "metal_appliance": {"roughness": 0.16, "specular_ior_level": 0.84, "coat_weight": 0.12, "coat_roughness": 0.14},
            "stone_or_marble": {"roughness": 0.16, "specular_ior_level": 0.80, "coat_weight": 0.16, "coat_roughness": 0.14},
        },
        "real_asset_preview_material_sanitizer": {
            "enabled": True,
            "version": "v10_45_realasset_archviz_preview",
            "preserve_tv_screen_black": True,
            "roles": {
                "kitchen:cabinet": {
                    "material_name": "v10_45_archviz_oak_kitchen_cabinet",
                    "base_color": [0.52, 0.34, 0.19, 1.0],
                    "highlight_color": [0.82, 0.56, 0.31, 1.0],
                    "roughness": 0.28,
                    "specular_ior_level": 0.76,
                    "coat_weight": 0.16,
                    "coat_roughness": 0.16,
                    "noise_scale": 82.0,
                    "noise_detail": 12.0,
                    "bump_strength": 0.018,
                },
                "cabinet": {
                    "material_name": "v10_45_archviz_light_oak_cabinet",
                    "base_color": [0.60, 0.40, 0.23, 1.0],
                    "highlight_color": [0.86, 0.62, 0.37, 1.0],
                    "roughness": 0.30,
                    "specular_ior_level": 0.72,
                    "coat_weight": 0.14,
                    "coat_roughness": 0.18,
                    "noise_scale": 72.0,
                    "noise_detail": 11.0,
                    "bump_strength": 0.016,
                },
                "wardrobe": {
                    "material_name": "v10_45_archviz_oak_wardrobe",
                    "base_color": [0.54, 0.34, 0.19, 1.0],
                    "highlight_color": [0.82, 0.56, 0.32, 1.0],
                    "roughness": 0.31,
                    "specular_ior_level": 0.70,
                    "coat_weight": 0.13,
                    "coat_roughness": 0.18,
                    "noise_scale": 76.0,
                    "noise_detail": 11.0,
                    "bump_strength": 0.016,
                },
                "bed": {
                    "material_name": "v10_45_archviz_warm_linen_bed",
                    "base_color": [0.70, 0.69, 0.62, 1.0],
                    "highlight_color": [0.90, 0.88, 0.80, 1.0],
                    "roughness": 0.80,
                    "specular_ior_level": 0.30,
                    "coat_weight": 0.0,
                    "noise_scale": 54.0,
                    "noise_detail": 10.0,
                    "bump_strength": 0.020,
                },
                "sofa": {
                    "material_name": "v10_45_archviz_warm_linen_sofa",
                    "base_color": [0.66, 0.58, 0.49, 1.0],
                    "highlight_color": [0.88, 0.80, 0.70, 1.0],
                    "roughness": 0.76,
                    "specular_ior_level": 0.31,
                    "coat_weight": 0.0,
                    "noise_scale": 48.0,
                    "noise_detail": 10.0,
                    "bump_strength": 0.019,
                },
                "dining_table": {
                    "material_name": "v10_45_archviz_oak_dining_table",
                    "base_color": [0.55, 0.33, 0.17, 1.0],
                    "highlight_color": [0.86, 0.58, 0.31, 1.0],
                    "roughness": 0.25,
                    "specular_ior_level": 0.78,
                    "coat_weight": 0.18,
                    "coat_roughness": 0.14,
                    "noise_scale": 86.0,
                    "noise_detail": 12.0,
                    "bump_strength": 0.016,
                },
                "coffee_table": {
                    "material_name": "v10_45_archviz_oak_coffee_table",
                    "base_color": [0.50, 0.30, 0.16, 1.0],
                    "highlight_color": [0.82, 0.54, 0.30, 1.0],
                    "roughness": 0.24,
                    "specular_ior_level": 0.76,
                    "coat_weight": 0.18,
                    "coat_roughness": 0.14,
                    "noise_scale": 84.0,
                    "noise_detail": 12.0,
                    "bump_strength": 0.016,
                },
                "side_table": {
                    "material_name": "v10_45_archviz_oak_side_table",
                    "base_color": [0.50, 0.31, 0.17, 1.0],
                    "highlight_color": [0.82, 0.55, 0.31, 1.0],
                    "roughness": 0.26,
                    "specular_ior_level": 0.74,
                    "coat_weight": 0.16,
                    "coat_roughness": 0.16,
                    "noise_scale": 78.0,
                    "noise_detail": 11.0,
                    "bump_strength": 0.014,
                },
                "dining_chair": {
                    "material_name": "v10_45_archviz_oak_dining_chair",
                    "base_color": [0.54, 0.34, 0.19, 1.0],
                    "highlight_color": [0.82, 0.56, 0.32, 1.0],
                    "roughness": 0.34,
                    "specular_ior_level": 0.66,
                    "coat_weight": 0.09,
                    "coat_roughness": 0.22,
                    "noise_scale": 62.0,
                    "noise_detail": 9.0,
                    "bump_strength": 0.012,
                },
                "desk": {
                    "material_name": "v10_45_archviz_oak_desk",
                    "base_color": [0.54, 0.34, 0.19, 1.0],
                    "highlight_color": [0.84, 0.58, 0.34, 1.0],
                    "roughness": 0.28,
                    "specular_ior_level": 0.72,
                    "coat_weight": 0.14,
                    "coat_roughness": 0.18,
                    "noise_scale": 78.0,
                    "noise_detail": 11.0,
                    "bump_strength": 0.014,
                },
            },
        },
    },
}


REFERENCE_PHOTO_REALASSET_SUBTLE_FLOOR_PROFILE_OVERRIDES: dict[str, Any] = {
    "reference_photo_profile": {
        "name": "reference_photo_pbr_realasset_v10_46",
        "style_target": "real_asset_archviz_reference_with_subtle_linear_wood_floor",
        "window_key_light_energy": 500.0,
        "window_grazing_light_energy": 420.0,
        "exterior_sun_area_energy": 1520.0,
        "exterior_sun_area_size_m": 2.45,
        "sun_patch_energy": 5.25,
        "sun_patch_angle_rad": 0.014,
    },
    "color_management": {
        "exposure": -1.08,
    },
    "postprocess_color_grade": {
        "saturation": 1.08,
        "contrast": 1.17,
        "warmth": 1.01,
    },
    "material_policy": {
        "archviz_floor_grain": {
            "enabled": True,
            "version": "v10_46_subtle_archviz_floor_grain",
            "preserve_image_textures": True,
            "base_color": [0.58, 0.40, 0.24, 1.0],
            "highlight_color": [0.73, 0.55, 0.35, 1.0],
            "roughness": 0.22,
            "specular_ior_level": 0.78,
            "coat_weight": 0.18,
            "coat_roughness": 0.18,
            "wave_scale": 8.0,
            "wave_distortion": 0.45,
            "bump_strength": 0.010,
            "bump_distance": 0.015,
        },
        "reflection_targets": {
            "wood_floor": {"roughness": 0.20, "specular_ior_level": 0.80, "coat_weight": 0.20, "coat_roughness": 0.17},
        },
    },
}


REFERENCE_PHOTO_REALASSET_TEXTURED_FLOOR_PROFILE_OVERRIDES: dict[str, Any] = {
    "reference_photo_profile": {
        "name": "reference_photo_pbr_realasset_v10_47",
        "style_target": "real_asset_archviz_reference_with_real_textured_wood_floor",
    },
    "material_policy": {
        "archviz_floor_grain": {
            "enabled": True,
            "version": "v10_47_textured_archviz_floor",
            "preserve_image_textures": False,
            "base_color_texture_path": '${RHG_INCOMING_ASSET_ROOT}/Lightwheel_OpenSource/Locomotion/2-StoryStaircase/textures/T_Floor001_BC.png',
            "texture_scale_xy": [2.0, 2.0],
            "use_wave_fallback": False,
            "roughness": 0.24,
            "specular_ior_level": 0.76,
            "coat_weight": 0.16,
            "coat_roughness": 0.18,
            "bump_strength": 0.003,
            "bump_distance": 0.006,
        },
    },
}


REFERENCE_PHOTO_REALASSET_LIGHT_FLOOR_PROFILE_OVERRIDES: dict[str, Any] = {
    "reference_photo_profile": {
        "name": "reference_photo_pbr_realasset_v10_48",
        "style_target": "real_asset_archviz_reference_with_light_real_wood_floor",
    },
    "color_management": {
        "exposure": -1.02,
    },
    "postprocess_color_grade": {
        "saturation": 1.06,
        "contrast": 1.15,
        "warmth": 1.0,
    },
    "material_policy": {
        "archviz_floor_grain": {
            "enabled": True,
            "version": "v10_48_light_textured_archviz_floor",
            "preserve_image_textures": False,
            "base_color_texture_path": '${RHG_INCOMING_ASSET_ROOT}/Lightwheel_OpenSource/Locomotion/Apartment/Materials/Textures/T_wood_floor_01_BC.png',
            "texture_scale_xy": [2.0, 2.0],
            "use_wave_fallback": False,
            "roughness": 0.30,
            "specular_ior_level": 0.70,
            "coat_weight": 0.10,
            "coat_roughness": 0.22,
            "bump_strength": 0.002,
            "bump_distance": 0.004,
        },
    },
}


REFERENCE_PHOTO_REALASSET_ASSET_LIBRARY_HDR_PROFILE_OVERRIDES: dict[str, Any] = {
    "reference_photo_profile": {
        "name": "reference_photo_pbr_realasset_v10_49",
        "style_target": "asset_library_hdr_pbr_reference_photoreal",
        "natural_light_model": "hdri_sun_window_reference",
        "window_key_light_energy": 470.0,
        "window_grazing_light_energy": 380.0,
        "exterior_sun_area_energy": 1850.0,
        "exterior_sun_area_size_m": 2.20,
        "sun_patch_energy": 4.90,
        "sun_patch_angle_rad": 0.011,
        "large_window_portal_light_energy": 720.0,
        "large_window_portal_light_size_m": 3.9,
    },
    "environment": {
        "mode": "hdri",
        "hdri_path": ASSET_LIBRARY_HDRI_SUN_BLUE_SKY,
        "hdri_strength": 0.28,
        "hdri_rotation_deg": 128.0,
        "show_hdri_background": False,
        "camera_background_strength": 0.18,
    },
    "lighting": {
        "world_strength": 0.004,
        "fill_area_energy": 0.08,
        "camera_fill_energy": 0.004,
    },
    "color_management": {
        "exposure": -0.94,
        "look": "Medium High Contrast",
    },
    "postprocess_color_grade": {
        "enabled": True,
        "saturation": 1.08,
        "contrast": 1.16,
        "warmth": 1.005,
    },
    "material_policy": {
        "asset_library_surface_materials": {
            "enabled": True,
            "version": "v10_49_asset_library_hdr_pbr",
            "preserve_image_textures": False,
            "roles": {
                "wall": {
                    "base_color_texture_path": str(Path(ASSET_LIBRARY_BEIGE_WALL_002) / "beige_wall_002_diff_4k.jpg"),
                    "normal_texture_path": str(Path(ASSET_LIBRARY_BEIGE_WALL_002) / "beige_wall_002_nor_gl_4k.jpg"),
                    "roughness_texture_path": str(Path(ASSET_LIBRARY_BEIGE_WALL_002) / "beige_wall_002_rough_4k.jpg"),
                    "displacement_texture_path": str(Path(ASSET_LIBRARY_BEIGE_WALL_002) / "beige_wall_002_disp_4k.jpg"),
                    "texture_scale_xy": [1.8, 1.8],
                    "roughness": 0.62,
                    "specular_ior_level": 0.42,
                    "normal_strength": 0.08,
                },
                "ceiling": {
                    "base_color_texture_path": str(Path(ASSET_LIBRARY_BEIGE_WALL_001) / "beige_wall_001_diff_4k.jpg"),
                    "normal_texture_path": str(Path(ASSET_LIBRARY_BEIGE_WALL_001) / "beige_wall_001_nor_gl_4k.jpg"),
                    "roughness_texture_path": str(Path(ASSET_LIBRARY_BEIGE_WALL_001) / "beige_wall_001_rough_4k.jpg"),
                    "displacement_texture_path": str(Path(ASSET_LIBRARY_BEIGE_WALL_001) / "beige_wall_001_disp_4k.jpg"),
                    "texture_scale_xy": [1.6, 1.6],
                    "roughness": 0.66,
                    "specular_ior_level": 0.38,
                    "normal_strength": 0.055,
                },
                "wood_floor": {
                    "base_color_texture_path": str(Path(ASSET_LIBRARY_WOOD_FLOORING_040) / "WoodFlooring040_COL_VAR1_4K.jpg"),
                    "normal_texture_path": str(Path(ASSET_LIBRARY_WOOD_FLOORING_040) / "WoodFlooring040_NRM_4K.jpg"),
                    "gloss_texture_path": str(Path(ASSET_LIBRARY_WOOD_FLOORING_040) / "WoodFlooring040_GLOSS_4K.jpg"),
                    "reflection_texture_path": str(Path(ASSET_LIBRARY_WOOD_FLOORING_040) / "WoodFlooring040_REFL_4K.jpg"),
                    "displacement_texture_path": str(Path(ASSET_LIBRARY_WOOD_FLOORING_040) / "WoodFlooring040_DISP_4K.jpg"),
                    "texture_scale_xy": [2.25, 2.25],
                    "roughness": 0.24,
                    "specular_ior_level": 0.78,
                    "coat_weight": 0.16,
                    "coat_roughness": 0.18,
                    "normal_strength": 0.045,
                },
                "trim": {
                    "base_color_texture_path": str(Path(ASSET_LIBRARY_WOOD_FINE_001) / "WoodFine001_ALBEDO_3K.jpg"),
                    "normal_texture_path": str(Path(ASSET_LIBRARY_WOOD_FINE_001) / "WoodFine001_NRM_3K.jpg"),
                    "gloss_texture_path": str(Path(ASSET_LIBRARY_WOOD_FINE_001) / "WoodFine001_GLOSS_3K.jpg"),
                    "reflection_texture_path": str(Path(ASSET_LIBRARY_WOOD_FINE_001) / "WoodFine001_REFL_3K.jpg"),
                    "texture_scale_xy": [1.4, 1.4],
                    "roughness": 0.30,
                    "specular_ior_level": 0.70,
                    "coat_weight": 0.10,
                    "coat_roughness": 0.22,
                    "normal_strength": 0.05,
                },
            },
        },
        "archviz_floor_grain": {
            "enabled": True,
            "version": "v10_49_asset_library_wood_floor",
            "preserve_image_textures": False,
            "base_color_texture_path": str(Path(ASSET_LIBRARY_WOOD_FLOORING_040) / "WoodFlooring040_COL_VAR1_4K.jpg"),
            "texture_scale_xy": [2.25, 2.25],
            "use_wave_fallback": False,
            "roughness": 0.24,
            "specular_ior_level": 0.78,
            "coat_weight": 0.16,
            "coat_roughness": 0.18,
            "bump_strength": 0.0015,
            "bump_distance": 0.003,
        },
    },
}


def _deep_update(base: dict[str, Any], overrides: Mapping[str, Any]) -> dict[str, Any]:
    for key, value in overrides.items():
        if isinstance(value, Mapping) and isinstance(base.get(key), dict):
            _deep_update(base[key], value)
        else:
            base[key] = value
    return base


def build_cinematic_render_config(
    overrides: Mapping[str, Any] | None = None,
    *,
    profile: str | None = None,
) -> dict[str, Any]:
    config = copy.deepcopy(DEFAULT_CONFIG)
    if profile:
        profile_key = str(profile).strip().lower()
        if (
            profile_key not in REFERENCE_PHOTO_PROFILE_ALIASES
            and profile_key not in REFERENCE_PHOTO_PBR_PROFILE_ALIASES
            and profile_key not in REFERENCE_PHOTO_REALASSET_PROFILE_ALIASES
            and profile_key not in REFERENCE_PHOTO_REALASSET_ARCHVIZ_PROFILE_ALIASES
            and profile_key not in REFERENCE_PHOTO_REALASSET_SUBTLE_FLOOR_PROFILE_ALIASES
            and profile_key not in REFERENCE_PHOTO_REALASSET_TEXTURED_FLOOR_PROFILE_ALIASES
            and profile_key not in REFERENCE_PHOTO_REALASSET_LIGHT_FLOOR_PROFILE_ALIASES
            and profile_key not in REFERENCE_PHOTO_REALASSET_ASSET_LIBRARY_HDR_PROFILE_ALIASES
        ):
            raise ValueError(f"Unsupported render profile: {profile}")
        _deep_update(config, copy.deepcopy(REFERENCE_PHOTO_PROFILE_OVERRIDES))
        if (
            profile_key in REFERENCE_PHOTO_PBR_PROFILE_ALIASES
            or profile_key in REFERENCE_PHOTO_REALASSET_PROFILE_ALIASES
            or profile_key in REFERENCE_PHOTO_REALASSET_ARCHVIZ_PROFILE_ALIASES
            or profile_key in REFERENCE_PHOTO_REALASSET_SUBTLE_FLOOR_PROFILE_ALIASES
            or profile_key in REFERENCE_PHOTO_REALASSET_TEXTURED_FLOOR_PROFILE_ALIASES
            or profile_key in REFERENCE_PHOTO_REALASSET_LIGHT_FLOOR_PROFILE_ALIASES
            or profile_key in REFERENCE_PHOTO_REALASSET_ASSET_LIBRARY_HDR_PROFILE_ALIASES
        ):
            _deep_update(config, copy.deepcopy(REFERENCE_PHOTO_PBR_PROFILE_OVERRIDES))
        if (
            profile_key in REFERENCE_PHOTO_REALASSET_PROFILE_ALIASES
            or profile_key in REFERENCE_PHOTO_REALASSET_ARCHVIZ_PROFILE_ALIASES
            or profile_key in REFERENCE_PHOTO_REALASSET_SUBTLE_FLOOR_PROFILE_ALIASES
            or profile_key in REFERENCE_PHOTO_REALASSET_TEXTURED_FLOOR_PROFILE_ALIASES
            or profile_key in REFERENCE_PHOTO_REALASSET_LIGHT_FLOOR_PROFILE_ALIASES
            or profile_key in REFERENCE_PHOTO_REALASSET_ASSET_LIBRARY_HDR_PROFILE_ALIASES
        ):
            _deep_update(config, copy.deepcopy(REFERENCE_PHOTO_REALASSET_PROFILE_OVERRIDES))
        if (
            profile_key in REFERENCE_PHOTO_REALASSET_ARCHVIZ_PROFILE_ALIASES
            or profile_key in REFERENCE_PHOTO_REALASSET_SUBTLE_FLOOR_PROFILE_ALIASES
            or profile_key in REFERENCE_PHOTO_REALASSET_TEXTURED_FLOOR_PROFILE_ALIASES
            or profile_key in REFERENCE_PHOTO_REALASSET_LIGHT_FLOOR_PROFILE_ALIASES
            or profile_key in REFERENCE_PHOTO_REALASSET_ASSET_LIBRARY_HDR_PROFILE_ALIASES
        ):
            _deep_update(config, copy.deepcopy(REFERENCE_PHOTO_REALASSET_ARCHVIZ_PROFILE_OVERRIDES))
        if profile_key in REFERENCE_PHOTO_REALASSET_SUBTLE_FLOOR_PROFILE_ALIASES or profile_key in REFERENCE_PHOTO_REALASSET_TEXTURED_FLOOR_PROFILE_ALIASES:
            _deep_update(config, copy.deepcopy(REFERENCE_PHOTO_REALASSET_SUBTLE_FLOOR_PROFILE_OVERRIDES))
        if profile_key in REFERENCE_PHOTO_REALASSET_TEXTURED_FLOOR_PROFILE_ALIASES:
            _deep_update(config, copy.deepcopy(REFERENCE_PHOTO_REALASSET_TEXTURED_FLOOR_PROFILE_OVERRIDES))
        if profile_key in REFERENCE_PHOTO_REALASSET_LIGHT_FLOOR_PROFILE_ALIASES or profile_key in REFERENCE_PHOTO_REALASSET_ASSET_LIBRARY_HDR_PROFILE_ALIASES:
            _deep_update(config, copy.deepcopy(REFERENCE_PHOTO_REALASSET_SUBTLE_FLOOR_PROFILE_OVERRIDES))
            _deep_update(config, copy.deepcopy(REFERENCE_PHOTO_REALASSET_TEXTURED_FLOOR_PROFILE_OVERRIDES))
            _deep_update(config, copy.deepcopy(REFERENCE_PHOTO_REALASSET_LIGHT_FLOOR_PROFILE_OVERRIDES))
        if profile_key in REFERENCE_PHOTO_REALASSET_ASSET_LIBRARY_HDR_PROFILE_ALIASES:
            _deep_update(config, copy.deepcopy(REFERENCE_PHOTO_REALASSET_ASSET_LIBRARY_HDR_PROFILE_OVERRIDES))
    if overrides:
        _deep_update(config, overrides)
    return rhg_paths.resolve(config)


def _csv_floats(values: Sequence[float]) -> str:
    return ",".join(f"{float(value):.4g}" for value in values)


def _clamp01(value: float) -> float:
    return max(0.0, min(1.0, float(value)))


def grade_rgb_pixel_for_reference_photo(rgb: Sequence[float], grade: Mapping[str, Any]) -> tuple[float, float, float]:
    r, g, b = [_clamp01(float(value)) for value in rgb[:3]]
    warmth = float(grade.get("warmth", 1.0))
    r = _clamp01(r * warmth)
    b = _clamp01(b / max(warmth, 1e-6))
    contrast = float(grade.get("contrast", 1.0))
    r = _clamp01((r - 0.5) * contrast + 0.5)
    g = _clamp01((g - 0.5) * contrast + 0.5)
    b = _clamp01((b - 0.5) * contrast + 0.5)
    h, s, v = colorsys.rgb_to_hsv(r, g, b)
    s = _clamp01(s * float(grade.get("saturation", 1.0)))
    return tuple(_clamp01(value) for value in colorsys.hsv_to_rgb(h, s, v))


def build_blender_env(
    base_env: Mapping[str, str] | None = None,
    config: Mapping[str, Any] | None = None,
) -> dict[str, str]:
    cfg = build_cinematic_render_config(config)
    env = dict(base_env or {})
    render = cfg["render"]
    color = cfg["color_management"]
    lighting = cfg["lighting"]
    environment = cfg["environment"]
    reference_lighting = cfg["reference_lighting"]
    reference_photo = cfg["reference_photo_profile"]
    material_policy = cfg["material_policy"]
    pbr_material_pass = cfg["pbr_material_pass"]
    env.update(
        {
            "RHG_RENDER_BRANCH": BRANCH,
            "RHG_CINEMATIC_RENDER_SCHEMA": SCHEMA,
            "RHG_PRESERVE_ASSET_MATERIALS": "1",
            "RHG_RENDER_ENGINE": str(render["engine"]),
            "RHG_RENDER_X": str(int(render["resolution_x"])),
            "RHG_RENDER_Y": str(int(render["resolution_y"])),
            "RHG_RENDER_SAMPLES": str(int(render["samples"])),
            "RHG_RENDER_EXPOSURE": str(float(color["exposure"])),
            "RHG_RENDER_GAMMA": str(float(color["gamma"])),
            "RHG_WORLD_COLOR": _csv_floats(lighting["world_color"]),
            "RHG_WORLD_STRENGTH": str(float(lighting["world_strength"])),
            "RHG_STUDIO_LIGHT_SCALE": str(float(lighting["studio_light_scale"])),
            "RHG_CYCLES_DENOISE": "1" if render["denoise"] else "0",
            "RHG_DIAGNOSTIC_VIEW_SET": "full",
            "RHG_ENVIRONMENT_MODE": str(environment["mode"]),
            "RHG_HDRI_PATH": str(environment["hdri_path"] or ""),
            "RHG_HDRI_STRENGTH": str(float(environment["hdri_strength"])),
            "RHG_HDRI_ROTATION_DEG": str(float(environment.get("hdri_rotation_deg", 0.0))),
            "RHG_SHOW_HDRI_BACKGROUND": "1" if environment["show_hdri_background"] else "0",
            "RHG_REFERENCE_LIGHTING_PROFILE": "1" if reference_lighting["enabled"] else "0",
            "RHG_REFERENCE_REFLECTION_RESPONSE": "1" if material_policy["reference_reflection_response"] else "0",
            "RHG_REFERENCE_PHOTO_PROFILE": "1" if reference_photo["enabled"] else "0",
            "RHG_REFERENCE_PHOTO_STYLE": str(reference_photo["style_target"]),
            "RHG_PBR_MATERIAL_PASS": "1" if pbr_material_pass["enabled"] else "0",
        }
    )
    return env


def load_json(path: Path | str) -> Any:
    return json.loads(Path(path).read_text(encoding="utf-8"))


def write_json(path: Path | str, data: Any) -> None:
    out = Path(path)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def _load_asset_candidates(path: Path | None) -> list[dict[str, Any]]:
    if path is None:
        return []
    data = load_json(path)
    if isinstance(data, list):
        return [dict(item) for item in data if isinstance(item, Mapping)]
    for key in ("candidates", "assets", "items"):
        items = data.get(key) if isinstance(data, Mapping) else None
        if isinstance(items, list):
            return [dict(item) for item in items if isinstance(item, Mapping)]
    return []


def _asset_policy_summary(
    asset_candidates: Sequence[Mapping[str, Any]],
    texture_audit: Mapping[str, Any] | None,
    asset_root: str | Path | None,
) -> dict[str, Any]:
    if not asset_candidates:
        return {
            "selected_asset_ids": [],
            "blocked_asset_ids": [],
            "selected": [],
            "blocked": [],
        }
    if texture_audit is None:
        return {
            "selected_asset_ids": [str(item.get("asset_id") or item.get("id") or item.get("asset_path")) for item in asset_candidates],
            "blocked_asset_ids": [],
            "selected": [dict(item) for item in asset_candidates],
            "blocked": [],
        }

    from rhg_real_asset_selection_texture_safe_v16_58 import select_texture_safe_candidates

    summary = select_texture_safe_candidates(asset_candidates, texture_audit, asset_root=asset_root)
    selected = summary["selected"]
    blocked = summary["blocked"]
    return {
        "selected_asset_ids": [str(item.get("asset_id") or item.get("id") or item.get("asset_path")) for item in selected],
        "blocked_asset_ids": [str(item.get("asset_id") or item.get("id") or item.get("asset_path")) for item in blocked],
        "selected": selected,
        "blocked": blocked,
        "summary": summary.get("summary", {}),
    }


def build_render_plan(
    input_path: Path | str,
    output_dir: Path | str,
    *,
    render_profile: str | None = None,
    texture_audit_path: Path | str | None = None,
    asset_root: str | Path | None = None,
    asset_candidates: Sequence[Mapping[str, Any]] | None = None,
    asset_candidates_path: Path | str | None = None,
    config_overrides: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    config = build_cinematic_render_config(config_overrides, profile=render_profile)
    texture_audit = load_json(texture_audit_path) if texture_audit_path else None
    candidates = list(asset_candidates or _load_asset_candidates(Path(asset_candidates_path) if asset_candidates_path else None))
    asset_policy = _asset_policy_summary(candidates, texture_audit, asset_root)
    scene_id = Path(input_path).stem if Path(input_path).suffix else Path(input_path).name
    out = Path(output_dir)
    return {
        "schema": SCHEMA,
        "render_branch": BRANCH,
        "layout_generation": "disabled",
        "input_path": str(Path(input_path)),
        "output_dir": str(out),
        "scene_id": scene_id,
        "render_profile": str(config.get("reference_photo_profile", {}).get("name", "cinematic_preview")),
        "config": config,
        "blender_env": build_blender_env(config=config),
        "asset_policy": asset_policy,
        "expected_outputs": {
            "room_level_preview": str(out / f"{scene_id}_cinematic_room.png"),
            "whole_home_overview": str(out / f"{scene_id}_cinematic_overview.png"),
            "qa_json": str(out / "render_qa_v0_2.json"),
        },
    }


def room_camera_spec(
    bounds_xy: tuple[float, float, float, float],
    room_type: str = "room",
    config: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    cfg = build_cinematic_render_config(config)["camera"]
    min_x, min_y, max_x, max_y = bounds_xy
    width = max(0.1, max_x - min_x)
    depth = max(0.1, max_y - min_y)
    center_x = (min_x + max_x) / 2.0
    center_y = (min_y + max_y) / 2.0
    offset = max(width, depth) * 0.55
    location = (center_x, min_y - offset, float(cfg["height_m"]))
    look_at = (center_x, center_y, float(cfg["target_height_m"]))
    return {
        "name": f"{room_type}_cinematic_room_level",
        "type": cfg["type"],
        "location": location,
        "look_at": look_at,
        "height_m": float(cfg["height_m"]),
        "target_height_m": float(cfg["target_height_m"]),
        "lens_mm": int(cfg["lens_mm"]),
        "sensor_width_mm": int(cfg["sensor_width_mm"]),
        "bounds_xy_m": [min_x, min_y, max_x, max_y],
    }


def find_scene_manifest_path(input_path: Path | str) -> Path | None:
    path = Path(input_path)
    candidates: list[Path] = []
    if path.is_dir():
        candidates.append(path / "SceneManifest.v16.json")
        candidates.extend(sorted(path.glob("fullhome_asset_*/SceneManifest.v16.json")))
    else:
        candidates.append(path.parent / "SceneManifest.v16.json")
    for candidate in candidates:
        if candidate.exists():
            return candidate
    return None


def find_composition_manifest_path(input_path: Path | str) -> Path | None:
    path = Path(input_path)
    candidates: list[Path] = []
    if path.is_dir():
        candidates.append(path / "composition_manifest.runtime.json")
        candidates.extend(sorted(path.glob("fullhome_asset_*/composition_manifest.runtime.json")))
    else:
        candidates.append(path.parent / "composition_manifest.runtime.json")
    for candidate in candidates:
        if candidate.exists():
            return candidate
    return None


def _room_priority(room: Mapping[str, Any]) -> tuple[int, float]:
    text = f"{room.get('room_id', '')} {room.get('room_type', '')}".lower()
    priorities = [
        ("living", 0),
        ("master", 1),
        ("bedroom", 2),
        ("dining", 3),
        ("kitchen", 4),
        ("bath", 5),
    ]
    priority = 99
    for token, value in priorities:
        if token in text:
            priority = value
            break
    bounds = room.get("bounds_m") or []
    area = 0.0
    if isinstance(bounds, list) and len(bounds) >= 4:
        try:
            area = max(0.0, float(bounds[2]) - float(bounds[0])) * max(0.0, float(bounds[3]) - float(bounds[1]))
        except (TypeError, ValueError):
            area = 0.0
    return priority, -area


def select_reference_room_from_manifest(manifest: Mapping[str, Any]) -> dict[str, Any] | None:
    valid = valid_rooms_from_manifest(manifest)
    if not valid:
        return None
    return valid[0]


def valid_rooms_from_manifest(manifest: Mapping[str, Any]) -> list[dict[str, Any]]:
    rooms = [room for room in manifest.get("rooms", []) if isinstance(room, Mapping)]
    valid = []
    for room in rooms:
        bounds = room.get("bounds_m")
        if not isinstance(bounds, list) or len(bounds) < 4:
            continue
        try:
            min_x, min_y, max_x, max_y = [float(value) for value in bounds[:4]]
        except (TypeError, ValueError):
            continue
        if max_x <= min_x or max_y <= min_y:
            continue
        valid.append(dict(room))
    return sorted(valid, key=_room_priority)


def interior_room_camera_spec(room: Mapping[str, Any], config: Mapping[str, Any] | None = None) -> dict[str, Any]:
    cfg = build_cinematic_render_config(config)["camera"]
    min_x, min_y, max_x, max_y = [float(value) for value in room["bounds_m"][:4]]
    width = max_x - min_x
    depth = max_y - min_y
    center_x = (min_x + max_x) / 2.0
    center_y = (min_y + max_y) / 2.0
    margin = min(max(0.45, min(width, depth) * 0.18), max(0.45, min(width, depth) * 0.35))
    if width >= depth:
        location = (min_x + margin, center_y, float(cfg["height_m"]))
        look_at = (max_x - margin, center_y, float(cfg["target_height_m"]))
    else:
        location = (center_x, min_y + margin, float(cfg["height_m"]))
        look_at = (center_x, max_y - margin, float(cfg["target_height_m"]))
    room_id = str(room.get("room_id") or room.get("room_type") or "room")
    return {
        "name": f"{room_id}_cinematic_room_level",
        "room_id": room_id,
        "room_type": str(room.get("room_type") or ""),
        "type": cfg["type"],
        "location": location,
        "look_at": look_at,
        "height_m": float(cfg["height_m"]),
        "target_height_m": float(cfg["target_height_m"]),
        "lens_mm": int(cfg["lens_mm"]),
        "sensor_width_mm": int(cfg["sensor_width_mm"]),
        "bounds_xy_m": [min_x, min_y, max_x, max_y],
        "view_strategy": "room_axis_reference",
    }


def _entity_center_xy(entity: Mapping[str, Any]) -> tuple[float, float] | None:
    center = entity.get("center_xy_m")
    if not isinstance(center, list) or len(center) < 2:
        return None
    try:
        return float(center[0]), float(center[1])
    except (TypeError, ValueError):
        return None


def _weighted_group_center(entities: Sequence[Mapping[str, Any]], weights: Mapping[str, float]) -> tuple[float, float] | None:
    total = 0.0
    x_sum = 0.0
    y_sum = 0.0
    for entity in entities:
        role = str(entity.get("role") or "").lower()
        weight = float(weights.get(role, 0.0))
        center = _entity_center_xy(entity)
        if weight <= 0.0 or center is None:
            continue
        x_sum += center[0] * weight
        y_sum += center[1] * weight
        total += weight
    if total <= 0.0:
        return None
    return x_sum / total, y_sum / total


def _important_living_centers_v0_2(entities: Sequence[Mapping[str, Any]]) -> list[tuple[float, float]]:
    important_roles = {"sofa", "coffee_table", "television", "cabinet"}
    centers: list[tuple[float, float]] = []
    for entity in entities:
        if str(entity.get("role") or "").lower() not in important_roles:
            continue
        center = _entity_center_xy(entity)
        if center is not None:
            centers.append(center)
    return centers


def _living_role_centers_v0_2(entities: Sequence[Mapping[str, Any]], roles: set[str]) -> list[tuple[float, float]]:
    centers: list[tuple[float, float]] = []
    for entity in entities:
        if str(entity.get("role") or "").lower() not in roles:
            continue
        center = _entity_center_xy(entity)
        if center is not None:
            centers.append(center)
    return centers


def _living_front_vectors_v0_2(
    entities: Sequence[Mapping[str, Any]],
    roles: set[str],
) -> list[tuple[tuple[float, float], tuple[float, float]]]:
    vectors: list[tuple[tuple[float, float], tuple[float, float]]] = []
    for entity in entities:
        if str(entity.get("role") or "").lower() not in roles:
            continue
        center = _entity_center_xy(entity)
        front = entity.get("world_front_vector_xy")
        if center is None or not isinstance(front, list) or len(front) < 2:
            continue
        try:
            fx = float(front[0])
            fy = float(front[1])
        except (TypeError, ValueError):
            continue
        length = math.hypot(fx, fy)
        if length <= 1e-6:
            continue
        vectors.append((center, (fx / length, fy / length)))
    return vectors


def _clamp(value: float, minimum: float, maximum: float) -> float:
    return min(max(float(value), float(minimum)), float(maximum))


def _distance_xy(a: tuple[float, float], b: tuple[float, float]) -> float:
    return math.hypot(float(a[0]) - float(b[0]), float(a[1]) - float(b[1]))


def _living_candidate_spec(
    *,
    room: Mapping[str, Any],
    candidate_name: str,
    location_xy: tuple[float, float],
    look_xy: tuple[float, float],
    lens_mm: int,
    config: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    cfg = build_cinematic_render_config(config)["camera"]
    room_id = str(room.get("room_id") or "")
    min_x, min_y, max_x, max_y = [float(value) for value in room["bounds_m"][:4]]
    return {
        "name": f"{room_id}_cinematic_room_level",
        "room_id": room_id,
        "room_type": str(room.get("room_type") or ""),
        "type": cfg["type"],
        "location": (float(location_xy[0]), float(location_xy[1]), float(cfg["height_m"])),
        "look_at": (float(look_xy[0]), float(look_xy[1]), float(cfg["target_height_m"])),
        "height_m": float(cfg["height_m"]),
        "target_height_m": float(cfg["target_height_m"]),
        "lens_mm": int(lens_mm),
        "sensor_width_mm": int(cfg["sensor_width_mm"]),
        "bounds_xy_m": [min_x, min_y, max_x, max_y],
        "view_strategy": f"living_furniture_group_{candidate_name}",
        "camera_candidate_name_v0_2": candidate_name,
    }


def _score_living_candidate(
    candidate: Mapping[str, Any],
    *,
    target_xy: tuple[float, float],
    important_centers: Sequence[tuple[float, float]],
    media_centers: Sequence[tuple[float, float]],
    sofa_front_vectors: Sequence[tuple[tuple[float, float], tuple[float, float]]],
) -> dict[str, Any]:
    location = candidate["location"]
    location_xy = (float(location[0]), float(location[1]))
    subject_distances = [_distance_xy(location_xy, center) for center in important_centers]
    min_subject_distance = min(subject_distances) if subject_distances else 0.0
    media_distances = [_distance_xy(location_xy, center) for center in media_centers]
    min_media_distance = min(media_distances) if media_distances else 99.0
    target_distance = _distance_xy(location_xy, target_xy)
    front_alignments = []
    for center, front in sofa_front_vectors:
        front_alignments.append((location_xy[0] - center[0]) * front[0] + (location_xy[1] - center[1]) * front[1])
    sofa_front_alignment = max(front_alignments) if front_alignments else 0.0
    distance_score = min(min_subject_distance, 2.4) * 2.4 + min(target_distance, 4.0) * 0.40
    foreground_penalty = max(0.0, 1.75 - min_subject_distance) * 8.0
    media_proximity_penalty = max(0.0, 2.0 - min_media_distance) * 4.0
    media_context_bonus = min(min_media_distance, 3.4) * 0.60 if media_centers else 0.0
    sofa_front_bonus = min(max(0.0, sofa_front_alignment), 3.0) * 0.35
    score = distance_score + media_context_bonus + sofa_front_bonus - foreground_penalty - media_proximity_penalty
    return {
        "candidate": str(candidate.get("camera_candidate_name_v0_2") or ""),
        "score": round(score, 4),
        "min_subject_distance_m": round(min_subject_distance, 4),
        "min_media_distance_m": round(min_media_distance, 4),
        "media_context_bonus": round(media_context_bonus, 4),
        "sofa_front_alignment_m": round(sofa_front_alignment, 4),
        "target_distance_m": round(target_distance, 4),
        "location": [round(float(location[0]), 4), round(float(location[1]), 4), round(float(location[2]), 4)],
        "look_at": [round(float(value), 4) for value in candidate["look_at"]],
    }


def _rank_living_candidates(
    candidates: Sequence[dict[str, Any]],
    *,
    target_xy: tuple[float, float],
    important_centers: Sequence[tuple[float, float]],
    media_centers: Sequence[tuple[float, float]],
    sofa_front_vectors: Sequence[tuple[tuple[float, float], tuple[float, float]]],
) -> list[tuple[dict[str, Any], dict[str, Any]]]:
    scored = [
        (
            candidate,
            _score_living_candidate(
                candidate,
                target_xy=target_xy,
                important_centers=important_centers,
                media_centers=media_centers,
                sofa_front_vectors=sofa_front_vectors,
            ),
        )
        for candidate in candidates
    ]
    return sorted(scored, key=lambda item: float(item[1]["score"]), reverse=True)


def _select_reference_photo_living_candidate(
    ranked: Sequence[tuple[dict[str, Any], dict[str, Any]]],
) -> tuple[dict[str, Any], dict[str, Any], str]:
    eligible = [
        (candidate, score)
        for candidate, score in ranked
        if float(score.get("min_subject_distance_m", 0.0)) >= 1.20
    ]
    pool = eligible or list(ranked)
    if not pool:
        raise ValueError("No living camera candidates available")

    top_score = float(pool[0][1].get("score", 0.0))
    top_media_context_bonus = float(pool[0][1].get("media_context_bonus", 0.0))
    full_room_context_pool = [
        (candidate, score)
        for candidate, score in pool
        if float(score.get("sofa_front_alignment_m", 0.0)) >= 1.20
        and top_score - float(score.get("score", 0.0)) <= 0.35
        and float(score.get("media_context_bonus", 0.0)) >= top_media_context_bonus - 0.25
    ]
    if full_room_context_pool:
        selected, selected_score = full_room_context_pool[0]
        return selected, selected_score, "ranked_full_room_sofa_context_reference_photo"

    selected, selected_score = pool[0]
    return selected, selected_score, "ranked_media_group_reference_photo"


def living_furniture_group_camera_spec(
    room: Mapping[str, Any],
    entities: Sequence[Mapping[str, Any]],
    config: Mapping[str, Any] | None = None,
) -> dict[str, Any] | None:
    room_id = str(room.get("room_id") or "")
    room_entities = [entity for entity in entities if str(entity.get("room_id") or "") == room_id]
    if not room_entities:
        return None
    target = _weighted_group_center(
        room_entities,
        {
            "coffee_table": 3.0,
            "sofa": 2.0,
            "television": 1.5,
            "cabinet": 0.8,
            "plant": 0.25,
        },
    )
    if target is None:
        return None

    full_config = build_cinematic_render_config(config)
    cfg = full_config["camera"]
    photo_profile = full_config.get("reference_photo_profile", {})
    photo_enabled = bool(isinstance(photo_profile, Mapping) and photo_profile.get("enabled", False))
    min_x, min_y, max_x, max_y = [float(value) for value in room["bounds_m"][:4]]
    width = max_x - min_x
    depth = max_y - min_y
    margin = min(max(0.42, min(width, depth) * 0.16), 0.72)
    important_centers = _important_living_centers_v0_2(room_entities)
    media_centers = _living_role_centers_v0_2(room_entities, {"television", "cabinet"})
    sofa_front_vectors = _living_front_vectors_v0_2(room_entities, {"sofa"})
    if important_centers:
        group_min_x = min(point[0] for point in important_centers)
        group_max_x = max(point[0] for point in important_centers)
        group_min_y = min(point[1] for point in important_centers)
        group_max_y = max(point[1] for point in important_centers)
        group_width = group_max_x - group_min_x
        group_depth = group_max_y - group_min_y
        if group_width >= group_depth:
            target_x = _clamp(target[0], min_x + margin, max_x - margin)
            target_y = _clamp(target[1] + max(0.12, group_depth * 0.12), min_y + margin, max_y - margin)
            target_xy = (target_x, target_y)
            southwest_x = _clamp(target[0] - max(1.10, group_width * 0.40), min_x + margin, max_x - margin)
            candidates = [
                _living_candidate_spec(
                    room=room,
                    candidate_name="southwest_diagonal",
                    location_xy=(southwest_x, min_y + margin),
                    look_xy=target_xy,
                    lens_mm=min(int(cfg["lens_mm"]), 24),
                    config=full_config,
                ),
                _living_candidate_spec(
                    room=room,
                    candidate_name="northwest_wide",
                    location_xy=(min_x + margin, max_y - margin),
                    look_xy=target_xy,
                    lens_mm=min(int(cfg["lens_mm"]), 22),
                    config=full_config,
                ),
                _living_candidate_spec(
                    room=room,
                    candidate_name="north_center_wide",
                    location_xy=(target_x, max_y - margin),
                    look_xy=target_xy,
                    lens_mm=min(int(cfg["lens_mm"]), 22),
                    config=full_config,
                ),
                _living_candidate_spec(
                    room=room,
                    candidate_name="south_center_wide",
                    location_xy=(target_x, min_y + margin),
                    look_xy=target_xy,
                    lens_mm=min(int(cfg["lens_mm"]), 22),
                    config=full_config,
                ),
                _living_candidate_spec(
                    room=room,
                    candidate_name="southeast_wide",
                    location_xy=(max_x - margin, min_y + margin),
                    look_xy=target_xy,
                    lens_mm=min(int(cfg["lens_mm"]), 22),
                    config=full_config,
                ),
            ]
            ranked = _rank_living_candidates(
                candidates,
                target_xy=target_xy,
                important_centers=important_centers,
                media_centers=media_centers,
                sofa_front_vectors=sofa_front_vectors,
            )
            photo_selection_reason = None
            if photo_enabled:
                selected, selected_score, photo_selection_reason = _select_reference_photo_living_candidate(ranked)
            else:
                selected, selected_score = ranked[0]
            if photo_enabled:
                selected["render_profile"] = str(photo_profile.get("name") or "reference_photo_living_v10")
                selected["view_strategy"] = f"reference_photo_living_{selected_score['candidate']}"
            selected["camera_candidates_v0_2"] = [
                {
                    **candidate,
                    "camera_candidate_score_v0_2": score,
                }
                for candidate, score in ranked
            ]
            selected["camera_candidate_evidence_v0_2"] = {
                "selected_candidate": selected_score["candidate"],
                "selected_score": selected_score["score"],
                "selected_min_subject_distance_m": selected_score["min_subject_distance_m"],
                "selected_sofa_front_alignment_m": selected_score["sofa_front_alignment_m"],
                "important_center_count": len(important_centers),
                "group_span_xy_m": [round(group_width, 4), round(group_depth, 4)],
                "reason": "sofa_tv_media_group_spans_x_axis",
                "candidate_rankings": [score for _, score in ranked],
            }
            if photo_enabled:
                selected["camera_candidate_evidence_v0_2"]["profile"] = str(
                    photo_profile.get("name") or "reference_photo_living_v10"
                )
                selected["camera_candidate_evidence_v0_2"]["photo_selection_reason"] = str(photo_selection_reason)
            return selected
    target_x = min(max(target[0], min_x + margin), max_x - margin)
    target_y = min(max(target[1], min_y + margin), max_y - margin)
    location = (target_x, min_y + margin, float(cfg["height_m"]))
    look_at = (target_x, target_y, float(cfg["target_height_m"]))
    fallback_spec = {
        "name": f"{room_id}_cinematic_room_level",
        "room_id": room_id,
        "room_type": str(room.get("room_type") or ""),
        "type": cfg["type"],
        "location": location,
        "look_at": look_at,
        "height_m": float(cfg["height_m"]),
        "target_height_m": float(cfg["target_height_m"]),
        "lens_mm": min(int(cfg["lens_mm"]), 24),
        "sensor_width_mm": int(cfg["sensor_width_mm"]),
        "bounds_xy_m": [min_x, min_y, max_x, max_y],
        "view_strategy": "living_furniture_group_south_view",
    }
    if photo_enabled:
        fallback_spec["render_profile"] = str(photo_profile.get("name") or "reference_photo_living_v10")
        fallback_spec["view_strategy"] = "reference_photo_living_south_view"
    return fallback_spec


def _room_view_role_weight(role: str) -> float:
    lowered = role.lower()
    weighted_tokens = [
        ("bed", 4.8),
        ("dining_table", 4.5),
        ("sofa", 4.2),
        ("television", 3.6),
        ("tv", 3.6),
        ("coffee_table", 3.2),
        ("kitchen_island", 3.0),
        ("sink", 2.8),
        ("oven", 2.6),
        ("range_hood", 2.6),
        ("toilet", 2.4),
        ("shower", 2.2),
        ("wardrobe", 2.0),
        ("cabinet", 1.8),
        ("desk", 1.8),
        ("refrigerator", 1.5),
        ("chair", 1.0),
        ("plant", 0.5),
        ("lamp", 0.4),
        ("book", 0.35),
    ]
    for token, weight in weighted_tokens:
        if token in lowered:
            return weight
    return 0.75


def _room_entities_for_room(
    composition_manifest: Mapping[str, Any] | None,
    room_id: str,
) -> list[Mapping[str, Any]]:
    if not isinstance(composition_manifest, Mapping):
        return []
    entities = composition_manifest.get("entities")
    if not isinstance(entities, list):
        return []
    return [
        entity
        for entity in entities
        if isinstance(entity, Mapping) and str(entity.get("room_id") or "") == room_id
    ]


def _room_bounds_xy(room: Mapping[str, Any]) -> tuple[float, float, float, float] | None:
    try:
        min_x, min_y, max_x, max_y = [float(value) for value in room["bounds_m"][:4]]
    except (TypeError, ValueError, KeyError):
        return None
    if max_x <= min_x or max_y <= min_y:
        return None
    return min_x, min_y, max_x, max_y


def _room_size_class_v10_43(bounds: tuple[float, float, float, float]) -> str:
    min_x, min_y, max_x, max_y = bounds
    width = max_x - min_x
    depth = max_y - min_y
    area = max(width, 0.0) * max(depth, 0.0)
    min_span = min(width, depth)
    if area <= 7.5 or min_span <= 2.45:
        return "small"
    if area <= 12.0 or min_span <= 3.0:
        return "compact"
    return "standard"


def _composition_margin_v10_43(bounds: tuple[float, float, float, float]) -> float:
    min_x, min_y, max_x, max_y = bounds
    min_span = min(max_x - min_x, max_y - min_y)
    return min(max(0.22, min_span * 0.085), 0.38)


def _composition_lens_mm_v10_43(room_type_text: str, bounds: tuple[float, float, float, float], base_lens_mm: int) -> int:
    size_class = _room_size_class_v10_43(bounds)
    text = room_type_text.lower()
    if "kitchen" in text or "bath" in text or "toilet" in text:
        return min(int(base_lens_mm), 12 if size_class == "small" else 13)
    if "living" in text:
        return min(int(base_lens_mm), 16)
    if "dining" in text:
        return min(int(base_lens_mm), 16 if size_class != "small" else 14)
    if "bedroom" in text or "master" in text or "guest" in text:
        return min(int(base_lens_mm), 15 if size_class == "small" else 16)
    return min(int(base_lens_mm), 16 if size_class != "small" else 14)


def _desired_context_distance_v10_43(room_type_text: str, bounds: tuple[float, float, float, float]) -> float:
    min_x, min_y, max_x, max_y = bounds
    width = max_x - min_x
    depth = max_y - min_y
    diagonal = math.hypot(width, depth)
    text = room_type_text.lower()
    if "living" in text:
        return min(2.35, max(1.85, diagonal * 0.46))
    if "bedroom" in text or "master" in text or "guest" in text:
        return min(2.05, max(1.70, diagonal * 0.38))
    if "dining" in text:
        return min(1.85, max(1.55, diagonal * 0.40))
    if "kitchen" in text or "bath" in text or "toilet" in text:
        return min(1.65, max(1.50, diagonal * 0.42))
    return min(1.85, max(1.45, diagonal * 0.36))


def _perimeter_camera_candidates_v10_43(
    bounds: tuple[float, float, float, float],
    margin: float,
) -> list[tuple[float, float]]:
    min_x, min_y, max_x, max_y = bounds
    xs = [min_x + margin, (min_x + max_x) / 2.0, max_x - margin]
    ys = [min_y + margin, (min_y + max_y) / 2.0, max_y - margin]
    candidates: list[tuple[float, float]] = []
    for x in xs:
        candidates.append((x, min_y + margin))
        candidates.append((x, max_y - margin))
    for y in ys:
        candidates.append((min_x + margin, y))
        candidates.append((max_x - margin, y))
    deduped: list[tuple[float, float]] = []
    seen: set[tuple[float, float]] = set()
    for x, y in candidates:
        key = (round(float(x), 4), round(float(y), 4))
        if key in seen:
            continue
        seen.add(key)
        deduped.append((float(x), float(y)))
    return deduped


def _apply_camera_composition_policy_v10_43(
    spec: Mapping[str, Any],
    room: Mapping[str, Any],
    entities: Sequence[Mapping[str, Any]],
    config: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    out = dict(spec)
    bounds = _room_bounds_xy(room)
    location = out.get("location")
    look_at = out.get("look_at")
    if bounds is None or not isinstance(location, Sequence) or not isinstance(look_at, Sequence):
        out["camera_composition_policy_v10_43"] = {"applied": False, "reason": "missing_bounds_or_camera"}
        return out
    if len(location) < 3 or len(look_at) < 3:
        out["camera_composition_policy_v10_43"] = {"applied": False, "reason": "invalid_camera_tuple"}
        return out
    room_type_text = f"{room.get('room_id', '')} {room.get('room_type', '')}"
    target_xy = (float(look_at[0]), float(look_at[1]))
    current_xy = (float(location[0]), float(location[1]))
    current_distance = _distance_xy(current_xy, target_xy)
    current_direction = _normalise_xy(
        (current_xy[0] - target_xy[0], current_xy[1] - target_xy[1]),
        (1.0, 0.0),
    )
    margin = _composition_margin_v10_43(bounds)
    desired_distance = _desired_context_distance_v10_43(room_type_text, bounds)
    room_size_class = _room_size_class_v10_43(bounds)
    service_room = any(token in room_type_text.lower() for token in ("kitchen", "bath", "toilet"))
    selected_reason = "perimeter_candidate_maximizes_subject_distance_and_preserves_view_direction"
    if service_room:
        selected_xy = current_xy
        selected_distance = current_distance
        selected_alignment = 1.0
        candidates = [selected_xy]
        selected_reason = "service_room_wide_lens_preserves_functional_view"
    else:
        candidates = _perimeter_camera_candidates_v10_43(bounds, margin)
        current_delta = (current_xy[0] - target_xy[0], current_xy[1] - target_xy[1])
        constrained_axes = [axis for axis, delta in enumerate(current_delta) if abs(delta) > 0.20]
        if constrained_axes:
            direction_preserving_candidates = [
                candidate
                for candidate in candidates
                if all((candidate[axis] - target_xy[axis]) * current_delta[axis] > 0.0 for axis in constrained_axes)
            ]
            if direction_preserving_candidates:
                candidates = direction_preserving_candidates
        room_center = ((bounds[0] + bounds[2]) / 2.0, (bounds[1] + bounds[3]) / 2.0)
        scored: list[tuple[float, tuple[float, float], float, float]] = []
        for candidate in candidates:
            distance = _distance_xy(candidate, target_xy)
            direction = _normalise_xy(
                (candidate[0] - target_xy[0], candidate[1] - target_xy[1]),
                current_direction,
            )
            alignment = direction[0] * current_direction[0] + direction[1] * current_direction[1]
            center_context = _distance_xy(candidate, room_center)
            score = distance * 4.0 + max(alignment, 0.0) * 0.9 - max(-alignment, 0.0) * 1.4
            score += min(center_context, 2.8) * 0.18
            if distance < desired_distance:
                score -= (desired_distance - distance) * 5.0
            scored.append((score, candidate, distance, alignment))
        if scored:
            _, selected_xy, selected_distance, selected_alignment = max(scored, key=lambda item: item[0])
        else:
            selected_xy = current_xy
            selected_distance = current_distance
            selected_alignment = 1.0
    base_lens = int(out.get("lens_mm") or build_cinematic_render_config(config)["camera"]["lens_mm"])
    selected_lens = _composition_lens_mm_v10_43(room_type_text, bounds, base_lens)
    moved = selected_distance > current_distance + 0.05
    widened = selected_lens < base_lens
    if moved:
        out["location"] = (float(selected_xy[0]), float(selected_xy[1]), float(location[2]))
    out["lens_mm"] = int(selected_lens)
    distance_after = _distance_xy(
        (float(out["location"][0]), float(out["location"][1])),
        target_xy,
    )
    out["camera_composition_policy_v10_43"] = {
        "applied": True,
        "version": "v10_43_camera_composition",
        "room_size_class": room_size_class,
        "room_type_text": room_type_text.strip(),
        "entity_count": len(entities),
        "margin_m": margin,
        "desired_min_distance_m": desired_distance,
        "distance_before_m": current_distance,
        "distance_after_m": distance_after,
        "lens_before_mm": base_lens,
        "lens_after_mm": int(selected_lens),
        "candidate_count": len(candidates),
        "selected_alignment_to_previous_view": selected_alignment,
        "selected_reason": selected_reason,
    }
    if moved or widened:
        out["composition_view_strategy_v10_43"] = f"{out.get('view_strategy', 'room_view')}_context_wide_v10_43"
    return out


def _entity_front_xy(entity: Mapping[str, Any]) -> tuple[float, float] | None:
    front = entity.get("world_front_vector_xy")
    if not isinstance(front, list) or len(front) < 2:
        return None
    try:
        fx = float(front[0])
        fy = float(front[1])
    except (TypeError, ValueError):
        return None
    length = math.hypot(fx, fy)
    if length <= 1e-6:
        return None
    return fx / length, fy / length


def _role_has_token(entity: Mapping[str, Any], tokens: set[str]) -> bool:
    role = str(entity.get("role") or entity.get("canonical_label") or entity.get("asset_label") or "").lower()
    return any(token in role for token in tokens)


def _entities_with_role_tokens(
    entities: Sequence[Mapping[str, Any]],
    tokens: set[str],
) -> list[Mapping[str, Any]]:
    return [entity for entity in entities if _role_has_token(entity, tokens) and _entity_center_xy(entity) is not None]


def _weighted_token_center(
    entities: Sequence[Mapping[str, Any]],
    token_weights: Mapping[str, float],
) -> tuple[float, float] | None:
    total = 0.0
    x_sum = 0.0
    y_sum = 0.0
    for entity in entities:
        role = str(entity.get("role") or entity.get("canonical_label") or entity.get("asset_label") or "").lower()
        weight = 0.0
        for token, token_weight in token_weights.items():
            if token in role:
                weight = max(weight, float(token_weight))
        center = _entity_center_xy(entity)
        if center is None or weight <= 0.0:
            continue
        x_sum += center[0] * weight
        y_sum += center[1] * weight
        total += weight
    if total <= 0.0:
        return None
    return x_sum / total, y_sum / total


def _weighted_token_front(
    entities: Sequence[Mapping[str, Any]],
    token_weights: Mapping[str, float],
) -> tuple[float, float] | None:
    total = 0.0
    x_sum = 0.0
    y_sum = 0.0
    for entity in entities:
        role = str(entity.get("role") or entity.get("canonical_label") or entity.get("asset_label") or "").lower()
        weight = 0.0
        for token, token_weight in token_weights.items():
            if token in role:
                weight = max(weight, float(token_weight))
        front = _entity_front_xy(entity)
        if front is None or weight <= 0.0:
            continue
        x_sum += front[0] * weight
        y_sum += front[1] * weight
        total += weight
    if total <= 0.0:
        return None
    length = math.hypot(x_sum, y_sum)
    if length <= 1e-6:
        return None
    return x_sum / length, y_sum / length


def _clamp_xy_to_room(
    xy: tuple[float, float],
    bounds: tuple[float, float, float, float],
    margin: float,
) -> tuple[float, float]:
    min_x, min_y, max_x, max_y = bounds
    effective_x_margin = min(float(margin), max(0.05, (max_x - min_x) * 0.45))
    effective_y_margin = min(float(margin), max(0.05, (max_y - min_y) * 0.45))
    return (
        _clamp(xy[0], min_x + effective_x_margin, max_x - effective_x_margin),
        _clamp(xy[1], min_y + effective_y_margin, max_y - effective_y_margin),
    )


def _corner_with_max_distance(
    target_xy: tuple[float, float],
    bounds: tuple[float, float, float, float],
    margin: float,
) -> tuple[float, float]:
    min_x, min_y, max_x, max_y = bounds
    corners = [
        (min_x + margin, min_y + margin),
        (min_x + margin, max_y - margin),
        (max_x - margin, min_y + margin),
        (max_x - margin, max_y - margin),
    ]
    return max(corners, key=lambda point: _distance_xy(point, target_xy))


def _room_type_camera_spec(
    *,
    room: Mapping[str, Any],
    cfg: Mapping[str, Any],
    bounds: tuple[float, float, float, float],
    location_xy: tuple[float, float],
    look_xy: tuple[float, float],
    lens_mm: int,
    view_strategy: str,
    focus_role: str,
    entity_count: int,
    target_height_m: float | None = None,
    small_room_wide_angle: bool = False,
) -> dict[str, Any]:
    room_id = str(room.get("room_id") or room.get("room_type") or "room")
    min_x, min_y, max_x, max_y = bounds
    return {
        "name": f"{room_id}_cinematic_room_level",
        "room_id": room_id,
        "room_type": str(room.get("room_type") or ""),
        "type": cfg["type"],
        "location": (float(location_xy[0]), float(location_xy[1]), float(cfg["height_m"])),
        "look_at": (
            float(look_xy[0]),
            float(look_xy[1]),
            float(target_height_m if target_height_m is not None else cfg["target_height_m"]),
        ),
        "height_m": float(cfg["height_m"]),
        "target_height_m": float(target_height_m if target_height_m is not None else cfg["target_height_m"]),
        "lens_mm": int(lens_mm),
        "sensor_width_mm": int(cfg["sensor_width_mm"]),
        "bounds_xy_m": [min_x, min_y, max_x, max_y],
        "view_strategy": view_strategy,
        "room_type_camera_evidence_v0_4": {
            "focus_role": focus_role,
            "entity_count": int(entity_count),
            "target_xy_m": [round(float(look_xy[0]), 4), round(float(look_xy[1]), 4)],
            "camera_xy_m": [round(float(location_xy[0]), 4), round(float(location_xy[1]), 4)],
            "small_room_wide_angle": bool(small_room_wide_angle),
        },
    }


def bedroom_bed_camera_spec(
    room: Mapping[str, Any],
    entities: Sequence[Mapping[str, Any]],
    config: Mapping[str, Any] | None = None,
) -> dict[str, Any] | None:
    bounds = _room_bounds_xy(room)
    bed_entities = _entities_with_role_tokens(entities, {"bed"})
    if bounds is None or not bed_entities:
        return None
    cfg = build_cinematic_render_config(config)["camera"]
    min_x, min_y, max_x, max_y = bounds
    width = max_x - min_x
    depth = max_y - min_y
    bed = bed_entities[0]
    center = _entity_center_xy(bed)
    if center is None:
        return None
    front = _entity_front_xy(bed)
    if front is None:
        front = (1.0, 0.0) if width >= depth else (0.0, 1.0)
    side = (-front[1], front[0])
    room_mid_y = (min_y + max_y) / 2.0
    room_mid_x = (min_x + max_x) / 2.0
    if abs(side[0]) > abs(side[1]):
        side_sign = -1.0 if center[0] >= room_mid_x else 1.0
    else:
        side_sign = -1.0 if center[1] >= room_mid_y else 1.0
    margin = min(max(0.55, min(width, depth) * 0.16), 0.82)
    target_xy = _clamp_xy_to_room(center, bounds, margin)
    front_distance = max(1.35, min(max(width, depth) * 0.38, 2.25))
    side_offset = max(0.95, min(min(width, depth) * 0.34, 1.55))
    location = (
        center[0] + front[0] * front_distance + side[0] * side_sign * side_offset,
        center[1] + front[1] * front_distance + side[1] * side_sign * side_offset,
    )
    location_xy = _clamp_xy_to_room(location, bounds, margin)
    if abs(location_xy[0] - target_xy[0]) < 0.50 and abs(location_xy[1] - target_xy[1]) < 0.95:
        alternate = (
            center[0] + front[0] * front_distance - side[0] * side_sign * side_offset,
            center[1] + front[1] * front_distance - side[1] * side_sign * side_offset,
        )
        location_xy = _clamp_xy_to_room(alternate, bounds, margin)
    return _room_type_camera_spec(
        room=room,
        cfg=cfg,
        bounds=bounds,
        location_xy=location_xy,
        look_xy=target_xy,
        lens_mm=min(int(cfg["lens_mm"]), 16),
        view_strategy="bedroom_bed_diagonal_reference",
        focus_role="bed",
        entity_count=len(entities),
        target_height_m=1.12,
        small_room_wide_angle=True,
    )


def kitchen_work_wall_camera_spec(
    room: Mapping[str, Any],
    entities: Sequence[Mapping[str, Any]],
    config: Mapping[str, Any] | None = None,
) -> dict[str, Any] | None:
    bounds = _room_bounds_xy(room)
    focus_entities = _entities_with_role_tokens(entities, {"cabinet", "sink", "oven", "range_hood", "stove"})
    if bounds is None or not focus_entities:
        return None
    cfg = build_cinematic_render_config(config)["camera"]
    min_x, min_y, max_x, max_y = bounds
    width = max_x - min_x
    depth = max_y - min_y
    target = _weighted_token_center(
        focus_entities,
        {"sink": 3.1, "oven": 2.5, "stove": 2.5, "cabinet": 1.4, "range_hood": 0.9},
    )
    if target is None:
        return None
    front = _weighted_token_front(
        focus_entities,
        {"sink": 3.1, "oven": 2.5, "stove": 2.5, "cabinet": 1.4, "range_hood": 0.9},
    )
    if front is None:
        front = (0.0, -1.0) if target[1] >= (min_y + max_y) / 2.0 else (0.0, 1.0)
    side = (-front[1], front[0])
    side_sign = -1.0 if target[0] >= (min_x + max_x) / 2.0 else 1.0
    margin = min(max(0.48, min(width, depth) * 0.16), 0.72)
    target_xy = _clamp_xy_to_room(target, bounds, margin)
    front_distance = max(1.25, min(max(width, depth) * 0.48, 2.0))
    side_offset = max(0.38, min(min(width, depth) * 0.22, 0.82))
    location_xy = _clamp_xy_to_room(
        (
            target[0] + front[0] * front_distance + side[0] * side_sign * side_offset,
            target[1] + front[1] * front_distance + side[1] * side_sign * side_offset,
        ),
        bounds,
        margin,
    )
    return _room_type_camera_spec(
        room=room,
        cfg=cfg,
        bounds=bounds,
        location_xy=location_xy,
        look_xy=target_xy,
        lens_mm=min(int(cfg["lens_mm"]), 14),
        view_strategy="kitchen_work_wall_diagonal_reference",
        focus_role="kitchen_work_wall",
        entity_count=len(entities),
        target_height_m=1.08,
        small_room_wide_angle=True,
    )


def dining_table_camera_spec(
    room: Mapping[str, Any],
    entities: Sequence[Mapping[str, Any]],
    config: Mapping[str, Any] | None = None,
) -> dict[str, Any] | None:
    bounds = _room_bounds_xy(room)
    table_entities = _entities_with_role_tokens(entities, {"dining_table"})
    if bounds is None or not table_entities:
        return None
    cfg = build_cinematic_render_config(config)["camera"]
    min_x, min_y, max_x, max_y = bounds
    width = max_x - min_x
    depth = max_y - min_y
    target = _entity_center_xy(table_entities[0])
    if target is None:
        return None
    front = _entity_front_xy(table_entities[0])
    if front is None:
        front = (0.0, 1.0) if depth >= width else (1.0, 0.0)
    side = (-front[1], front[0])
    side_sign = -1.0 if target[0] <= (min_x + max_x) / 2.0 else 1.0
    margin = min(max(0.52, min(width, depth) * 0.16), 0.76)
    target_xy = _clamp_xy_to_room(target, bounds, margin)
    front_distance = max(1.25, min(max(width, depth) * 0.46, 2.1))
    side_offset = max(0.65, min(min(width, depth) * 0.32, 1.1))
    location_xy = _clamp_xy_to_room(
        (
            target[0] + front[0] * front_distance + side[0] * side_sign * side_offset,
            target[1] + front[1] * front_distance + side[1] * side_sign * side_offset,
        ),
        bounds,
        margin,
    )
    return _room_type_camera_spec(
        room=room,
        cfg=cfg,
        bounds=bounds,
        location_xy=location_xy,
        look_xy=target_xy,
        lens_mm=min(int(cfg["lens_mm"]), 20),
        view_strategy="dining_table_diagonal_reference",
        focus_role="dining_table",
        entity_count=len(entities),
        target_height_m=1.05,
    )


def bathroom_fixture_camera_spec(
    room: Mapping[str, Any],
    entities: Sequence[Mapping[str, Any]],
    config: Mapping[str, Any] | None = None,
) -> dict[str, Any] | None:
    bounds = _room_bounds_xy(room)
    focus_entities = _entities_with_role_tokens(entities, {"sink", "toilet", "shower", "bathtub"})
    if bounds is None or not focus_entities:
        return None
    cfg = build_cinematic_render_config(config)["camera"]
    min_x, min_y, max_x, max_y = bounds
    width = max_x - min_x
    depth = max_y - min_y
    target = _weighted_token_center(
        focus_entities,
        {"sink": 2.8, "shower": 2.3, "bathtub": 2.3, "toilet": 1.7},
    )
    if target is None:
        return None
    margin = min(max(0.42, min(width, depth) * 0.16), 0.62)
    target_xy = _clamp_xy_to_room(target, bounds, margin)
    location_xy = _corner_with_max_distance(target_xy, bounds, margin)
    return _room_type_camera_spec(
        room=room,
        cfg=cfg,
        bounds=bounds,
        location_xy=location_xy,
        look_xy=target_xy,
        lens_mm=min(int(cfg["lens_mm"]), 14),
        view_strategy="bathroom_fixture_group_corner_reference",
        focus_role="bath_fixture_group",
        entity_count=len(entities),
        target_height_m=1.02,
        small_room_wide_angle=True,
    )


def room_type_camera_spec(
    room: Mapping[str, Any],
    entities: Sequence[Mapping[str, Any]],
    config: Mapping[str, Any] | None = None,
) -> dict[str, Any] | None:
    room_type_text = f"{room.get('room_id', '')} {room.get('room_type', '')}".lower()
    if "bedroom" in room_type_text or "master" in room_type_text or "guest" in room_type_text:
        return bedroom_bed_camera_spec(room, entities, config=config)
    if "kitchen" in room_type_text:
        return kitchen_work_wall_camera_spec(room, entities, config=config)
    if "dining" in room_type_text:
        return dining_table_camera_spec(room, entities, config=config)
    if "bath" in room_type_text or "toilet" in room_type_text:
        return bathroom_fixture_camera_spec(room, entities, config=config)
    return None


def asset_group_room_camera_spec(
    room: Mapping[str, Any],
    entities: Sequence[Mapping[str, Any]],
    config: Mapping[str, Any] | None = None,
) -> dict[str, Any] | None:
    if not entities:
        return None
    cfg = build_cinematic_render_config(config)["camera"]
    try:
        min_x, min_y, max_x, max_y = [float(value) for value in room["bounds_m"][:4]]
    except (TypeError, ValueError, KeyError):
        return None
    width = max_x - min_x
    depth = max_y - min_y
    if width <= 0.0 or depth <= 0.0:
        return None
    weighted_x = 0.0
    weighted_y = 0.0
    total_weight = 0.0
    front_x = 0.0
    front_y = 0.0
    front_weight = 0.0
    entity_count = 0
    for entity in entities:
        center = _entity_center_xy(entity)
        if center is None:
            continue
        role = str(entity.get("role") or "")
        weight = _room_view_role_weight(role)
        weighted_x += center[0] * weight
        weighted_y += center[1] * weight
        total_weight += weight
        entity_count += 1
        front = entity.get("world_front_vector_xy")
        if isinstance(front, list) and len(front) >= 2:
            try:
                fx = float(front[0])
                fy = float(front[1])
            except (TypeError, ValueError):
                continue
            length = math.hypot(fx, fy)
            if length > 1e-6:
                front_x += fx / length * weight
                front_y += fy / length * weight
                front_weight += weight
    if total_weight <= 0.0 or entity_count <= 0:
        return None
    target_x = _clamp(weighted_x / total_weight, min_x + 0.35, max_x - 0.35)
    target_y = _clamp(weighted_y / total_weight, min_y + 0.35, max_y - 0.35)
    front_source = "weighted_entity_front"
    if front_weight > 0.0 and math.hypot(front_x, front_y) > 1e-6:
        front_len = math.hypot(front_x, front_y)
        direction = (front_x / front_len, front_y / front_len)
    else:
        front_source = "room_diagonal_fallback"
        if width >= depth:
            direction = (1.0, 0.0)
        else:
            direction = (0.0, 1.0)
    margin = min(max(0.45, min(width, depth) * 0.16), 0.78)
    camera_distance = max(1.1, min(width, depth) * 0.46)
    location_x = _clamp(target_x + direction[0] * camera_distance, min_x + margin, max_x - margin)
    location_y = _clamp(target_y + direction[1] * camera_distance, min_y + margin, max_y - margin)
    if _distance_xy((location_x, location_y), (target_x, target_y)) < 0.85:
        fallback_x = max_x - margin if target_x <= (min_x + max_x) / 2.0 else min_x + margin
        fallback_y = max_y - margin if target_y <= (min_y + max_y) / 2.0 else min_y + margin
        location_x, location_y = fallback_x, fallback_y
        front_source = f"{front_source}_clamped_diagonal"
    room_id = str(room.get("room_id") or room.get("room_type") or "room")
    return {
        "name": f"{room_id}_cinematic_room_level",
        "room_id": room_id,
        "room_type": str(room.get("room_type") or ""),
        "type": cfg["type"],
        "location": (float(location_x), float(location_y), float(cfg["height_m"])),
        "look_at": (float(target_x), float(target_y), float(cfg["target_height_m"])),
        "height_m": float(cfg["height_m"]),
        "target_height_m": float(cfg["target_height_m"]),
        "lens_mm": min(int(cfg["lens_mm"]), 20),
        "sensor_width_mm": int(cfg["sensor_width_mm"]),
        "bounds_xy_m": [min_x, min_y, max_x, max_y],
        "view_strategy": "room_asset_group_reference",
        "asset_group_camera_evidence_v0_3": {
            "entity_count": entity_count,
            "target_xy_m": [round(target_x, 4), round(target_y, 4)],
            "front_vector_source": front_source,
            "view_direction_xy": [round(direction[0], 4), round(direction[1], 4)],
        },
    }


def apply_two_point_perspective_spec(
    spec: Mapping[str, Any],
    config: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    out = dict(spec)
    cfg = build_cinematic_render_config(config)
    profile = cfg.get("reference_photo_profile", {}) if isinstance(cfg.get("reference_photo_profile"), Mapping) else {}
    if not bool(profile.get("two_point_perspective_enabled", False)):
        return out
    if str(out.get("type") or "PERSP") != "PERSP":
        return out
    location = list(out.get("location", (0.0, 0.0, cfg["camera"]["height_m"])))
    look_at = list(out.get("look_at", (0.0, 0.0, location[2] if len(location) >= 3 else cfg["camera"]["height_m"])))
    if len(location) < 3 or len(look_at) < 3:
        return out
    camera_height = float(location[2])
    look_at[2] = camera_height
    out["location"] = (float(location[0]), float(location[1]), camera_height)
    out["look_at"] = (float(look_at[0]), float(look_at[1]), camera_height)
    out["target_height_m"] = camera_height
    out["two_point_perspective_v0_5"] = True
    out["projection_model_v0_5"] = "two_point_perspective"
    out["camera_shift_y"] = float(profile.get("two_point_camera_shift_y", -0.12))
    return out


def single_room_view_spec_from_manifests(
    room: Mapping[str, Any],
    composition_manifest: Mapping[str, Any] | None = None,
    config: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    room_type_text = f"{room.get('room_id', '')} {room.get('room_type', '')}".lower()
    spec: dict[str, Any] | None = None
    room_id = str(room.get("room_id") or "")
    room_entities = _room_entities_for_room(composition_manifest, room_id)
    if "living" in room_type_text and isinstance(composition_manifest, Mapping):
        entities = composition_manifest.get("entities")
        if isinstance(entities, list):
            spec = living_furniture_group_camera_spec(
                room,
                [entity for entity in entities if isinstance(entity, Mapping)],
                config=config,
            )
    if spec is None:
        spec = room_type_camera_spec(room, room_entities, config=config)
    if spec is None:
        spec = asset_group_room_camera_spec(
            room,
            room_entities,
            config=config,
        )
    if spec is None:
        spec = interior_room_camera_spec(room, config=config)
    spec = dict(spec)
    spec = _apply_camera_composition_policy_v10_43(spec, room, room_entities, config=config)
    spec.pop("camera_candidates_v0_2", None)
    spec["render_output_group_v0_3"] = "room_views"
    spec["view_strategy_v0_3"] = "one_angle_per_room"
    spec = apply_two_point_perspective_spec(spec, config=config)
    return spec


def room_view_specs_from_manifests(
    scene_manifest: Mapping[str, Any],
    composition_manifest: Mapping[str, Any] | None = None,
    config: Mapping[str, Any] | None = None,
) -> list[dict[str, Any]]:
    specs: list[dict[str, Any]] = []
    for index, room in enumerate(valid_rooms_from_manifest(scene_manifest), start=1):
        spec = single_room_view_spec_from_manifests(room, composition_manifest, config=config)
        room_id = str(spec.get("room_id") or room.get("room_id") or f"room_{index:02d}")
        room_type = str(spec.get("room_type") or room.get("room_type") or "room")
        spec["room_view_index_v0_3"] = index
        spec["room_view_name_v0_3"] = f"{index:02d}_{_safe_filename_token(room_id)}_{_safe_filename_token(room_type)}"
        spec["room_view_policy_v0_3"] = "render_one_representative_view_per_room"
        specs.append(spec)
    return specs


def reference_camera_spec_from_manifests(
    scene_manifest: Mapping[str, Any],
    composition_manifest: Mapping[str, Any] | None = None,
    config: Mapping[str, Any] | None = None,
) -> dict[str, Any] | None:
    room = select_reference_room_from_manifest(scene_manifest)
    if room is None:
        return None
    room_views = room_view_specs_from_manifests(scene_manifest, composition_manifest, config=config)
    room_type_text = f"{room.get('room_id', '')} {room.get('room_type', '')}".lower()
    spec: dict[str, Any] | None = None
    if "living" in room_type_text and isinstance(composition_manifest, Mapping):
        entities = composition_manifest.get("entities")
        if isinstance(entities, list):
            furniture_spec = living_furniture_group_camera_spec(
                room,
                [entity for entity in entities if isinstance(entity, Mapping)],
                config=config,
            )
            if furniture_spec is not None:
                spec = furniture_spec
    if spec is None:
        spec = interior_room_camera_spec(room, config=config)
    spec = dict(spec)
    primary_entities = _room_entities_for_room(composition_manifest, str(room.get("room_id") or ""))
    spec = _apply_camera_composition_policy_v10_43(spec, room, primary_entities, config=config)
    spec = apply_two_point_perspective_spec(spec, config=config)
    windows = scene_windows_v16_59_from_composition_manifest(composition_manifest)
    if windows:
        spec["scene_windows_v16_59"] = windows
    spec["room_view_specs_v0_3"] = room_views
    spec["room_view_policy_v0_3"] = "one_angle_per_room"
    return spec


def reference_camera_spec_from_manifest(
    manifest: Mapping[str, Any],
    config: Mapping[str, Any] | None = None,
) -> dict[str, Any] | None:
    return reference_camera_spec_from_manifests(manifest, config=config)


def _argv_after_blender_separator(argv: Sequence[str] | None = None) -> list[str]:
    args = list(os.sys.argv[1:] if argv is None else argv)
    if "--" in args:
        return args[args.index("--") + 1 :]
    return args


def _inside_blender() -> bool:
    try:
        import bpy  # type: ignore # noqa: F401
    except Exception:
        return False
    return True


def resolve_blender_scene_input_path(input_path: Path | str) -> Path | None:
    """Keep the release adapter's support for scene directories and manifests."""
    path = Path(input_path)
    if path.suffix.lower() == ".blend":
        return path
    if path.is_file() and path.suffix.lower() == ".json":
        path = path.parent
    if not path.is_dir():
        return None
    preferred = path / f"{path.name}.blend"
    if preferred.exists():
        return preferred
    blends = sorted(path.glob("*.blend"))
    return blends[0] if blends else None


def configure_cinematic_world(bpy_module: Any, config: Mapping[str, Any]) -> dict[str, Any]:
    scene = bpy_module.context.scene
    lighting = config["lighting"]
    environment = config.get("environment", {}) if isinstance(config.get("environment"), Mapping) else {}
    mode = str(environment.get("mode") or "solid_world")
    world = scene.world or bpy_module.data.worlds.new("RHG_CinematicWorld")
    scene.world = world
    world_color = tuple(float(v) for v in lighting["world_color"])
    world.color = world_color
    try:
        world.use_nodes = True
        nodes = world.node_tree.nodes
        links = world.node_tree.links
        background = nodes.get("Background")
        output = nodes.get("World Output")
        if background is not None:
            background.inputs["Color"].default_value = world_color + (1.0,)
            background.inputs["Strength"].default_value = float(lighting["world_strength"])
        if mode != "hdri":
            return {"mode": "solid_world", "applied": True, "hdri_path": None}
        hdri_path = environment.get("hdri_path")
        if not hdri_path:
            return {"mode": "hdri", "applied": False, "reason": "missing_hdri_path"}
        hdri = Path(str(hdri_path))
        if not hdri.is_file():
            return {"mode": "hdri", "applied": False, "reason": "hdri_not_found", "hdri_path": str(hdri)}
        if background is None or output is None:
            return {"mode": "hdri", "applied": False, "reason": "world_nodes_unavailable", "hdri_path": str(hdri)}
        environment_texture = nodes.new("ShaderNodeTexEnvironment")
        environment_texture.image = bpy_module.data.images.load(str(hdri), check_existing=True)
        hdri_rotation_deg = float(environment.get("hdri_rotation_deg", 0.0))
        if abs(hdri_rotation_deg) > 1e-6 and "Vector" in environment_texture.inputs:
            texcoord = nodes.new("ShaderNodeTexCoord")
            mapping = nodes.new("ShaderNodeMapping")
            try:
                mapping.inputs["Rotation"].default_value[2] = math.radians(hdri_rotation_deg)
            except Exception:
                pass
            texcoord_output = "Generated" if "Generated" in texcoord.outputs else "Object"
            links.new(texcoord.outputs[texcoord_output], mapping.inputs["Vector"])
            links.new(mapping.outputs["Vector"], environment_texture.inputs["Vector"])
        hdri_strength = float(environment.get("hdri_strength", 0.70))
        show_background = bool(environment.get("show_hdri_background", False))
        if show_background:
            links.new(environment_texture.outputs["Color"], background.inputs["Color"])
            background.inputs["Strength"].default_value = hdri_strength
        else:
            for link in list(output.inputs["Surface"].links):
                links.remove(link)
            hdri_background = nodes.new("ShaderNodeBackground")
            camera_background = nodes.new("ShaderNodeBackground")
            light_path = nodes.new("ShaderNodeLightPath")
            mix = nodes.new("ShaderNodeMixShader")
            camera_color = tuple(float(v) for v in environment.get("camera_background_color", world_color))
            links.new(environment_texture.outputs["Color"], hdri_background.inputs["Color"])
            hdri_background.inputs["Strength"].default_value = hdri_strength
            camera_background.inputs["Color"].default_value = camera_color + (1.0,)
            camera_background.inputs["Strength"].default_value = float(environment.get("camera_background_strength", 0.25))
            links.new(light_path.outputs["Is Camera Ray"], mix.inputs[0])
            links.new(hdri_background.outputs["Background"], mix.inputs[1])
            links.new(camera_background.outputs["Background"], mix.inputs[2])
            links.new(mix.outputs["Shader"], output.inputs["Surface"])
        return {
            "mode": "hdri",
            "applied": True,
            "hdri_path": str(hdri),
            "hdri_strength": hdri_strength,
            "hdri_rotation_deg": hdri_rotation_deg,
            "show_hdri_background": show_background,
        }
    except Exception as error:
        return {"mode": mode, "applied": False, "reason": type(error).__name__, "message": str(error)}


def configure_blender_scene(bpy_module: Any, config: Mapping[str, Any] | None = None) -> dict[str, Any]:
    cfg = build_cinematic_render_config(config)
    scene = bpy_module.context.scene
    render_cfg = cfg["render"]
    scene.render.resolution_x = int(render_cfg["resolution_x"])
    scene.render.resolution_y = int(render_cfg["resolution_y"])
    scene.render.resolution_percentage = int(render_cfg["resolution_percentage"])
    scene.render.image_settings.file_format = str(render_cfg["file_format"])
    try:
        engine_options = [item.identifier for item in scene.render.bl_rna.properties["engine"].enum_items]
    except Exception:
        engine_options = []
    scene.render.engine = "CYCLES" if "CYCLES" in engine_options else scene.render.engine
    if hasattr(scene, "cycles"):
        scene.cycles.samples = int(render_cfg["samples"])
        scene.cycles.preview_samples = int(render_cfg["preview_samples"])
        if hasattr(scene.cycles, "use_denoising"):
            scene.cycles.use_denoising = bool(render_cfg["denoise"])
        if hasattr(scene.cycles, "device"):
            scene.cycles.device = str(render_cfg["device"])
    color = cfg["color_management"]
    try:
        scene.view_settings.view_transform = str(color["view_transform"])
        scene.view_settings.look = str(color["look"])
    except Exception:
        pass
    scene.view_settings.exposure = float(color["exposure"])
    scene.view_settings.gamma = float(color["gamma"])
    return configure_cinematic_world(bpy_module, cfg)


def _set_principled_inputs(material: Any, color: tuple[float, float, float, float], roughness: float) -> bool:
    material.use_nodes = True
    nodes = getattr(material.node_tree, "nodes", [])
    bsdf = nodes.get("Principled BSDF") if hasattr(nodes, "get") else None
    if bsdf is None:
        return False
    if "Base Color" in bsdf.inputs:
        bsdf.inputs["Base Color"].default_value = color
    if "Roughness" in bsdf.inputs:
        bsdf.inputs["Roughness"].default_value = float(roughness)
    if "Metallic" in bsdf.inputs:
        bsdf.inputs["Metallic"].default_value = 0.0
    if "Alpha" in bsdf.inputs:
        bsdf.inputs["Alpha"].default_value = color[3]
    return True


def _set_principled_emission_inputs(
    material: Any,
    color: tuple[float, float, float, float],
    strength: float,
) -> bool:
    if float(strength) <= 0.0:
        return False
    material.use_nodes = True
    nodes = getattr(material.node_tree, "nodes", [])
    bsdf = nodes.get("Principled BSDF") if hasattr(nodes, "get") else None
    if bsdf is None:
        return False
    touched = False
    for socket_name in ("Emission Color", "Emission"):
        if socket_name in bsdf.inputs:
            bsdf.inputs[socket_name].default_value = color
            touched = True
            break
    if "Emission Strength" in bsdf.inputs:
        bsdf.inputs["Emission Strength"].default_value = float(strength)
        touched = True
    return touched


def _material_has_image_texture(material: Any) -> bool:
    if not getattr(material, "use_nodes", False):
        return False
    nodes = getattr(getattr(material, "node_tree", None), "nodes", [])
    for node in nodes:
        if getattr(node, "bl_idname", "") == "ShaderNodeTexImage":
            return True
    return False


def _screen_like_material_name(material_name: str) -> bool:
    lowered = material_name.lower()
    return any(token in lowered for token in ("screen", "tv", "television", "display", "monitor"))


def is_reference_screen_object_name(object_name: str) -> bool:
    lowered = str(object_name).lower()
    return any(token in lowered for token in ("television", "tv_panel", "tv__", "__tv", "display", "monitor", "screen"))


def reference_reflection_role_for_material(material_name: str, object_name: str = "") -> str | None:
    text = f"{material_name} {object_name}".lower()
    if _screen_like_material_name(text):
        return None
    if any(token in text for token in ("fabric", "linen", "sofa", "couch", "bed", "mattress", "pillow", "rug", "curtain")):
        return None
    if any(token in text for token in ("window_glass", "clear_glass", "tinted_glass", "glass")):
        return "glass"
    if any(token in text for token in ("marble", "stone", "ceramic", "tile", "countertop", "tabletop", "worktop")):
        return "stone_or_marble"
    if any(token in text for token in ("fridge", "refrigerator", "oven", "stove", "sink", "faucet", "metal_appliance", "brushed_metal")):
        return "metal_appliance"
    if any(token in text for token in ("wood_floor", "warm_wood_floor", "floor_plank", "plank", "parquet")):
        return "wood_floor"
    if any(token in text for token in ("cabinet", "console", "table", "desk", "tea_table", "coffee_table", "wardrobe", "drawer")):
        return "cabinet_or_table"
    return None


def reference_shell_role_for_material_or_object(material_name: str, object_name: str = "") -> str | None:
    text = f"{material_name} {object_name}".lower()
    object_text = str(object_name).lower()
    if object_text.startswith("wall__") or any(token in text for token in ("clean_white_wall", "wall_cap", "wall__")):
        return "wall"
    if object_text.startswith("ceiling__") or "ceiling" in text:
        return "ceiling"
    if any(token in text for token in ("baseboard", "threshold", "door_leaf_oak", "window_frame")):
        return "trim"
    if any(token in text for token in ("warm_wood_floor", "wood_floor", "floor_plank", "plank", "parquet")):
        return "wood_floor"
    if any(token in text for token in ("matte_ceramic_tile", "tile", "grout")):
        return "tile"
    if any(token in text for token in ("rug", "carpet")):
        return "rug"
    return None


def _set_bsdf_float_input(bsdf: Any, name: str, value: float, *, mode: str) -> bool:
    if name not in bsdf.inputs:
        return False
    socket = bsdf.inputs[name]
    try:
        current = float(socket.default_value)
    except Exception:
        current = float(value)
    if mode == "floor":
        socket.default_value = max(current, float(value))
    elif mode == "ceiling":
        socket.default_value = min(current, float(value))
    else:
        socket.default_value = float(value)
    return True


def _set_socket_default(socket: Any, value: Any) -> None:
    try:
        socket.default_value = value
    except Exception:
        pass


def _add_color_ramp_node(nodes: Any, low_color: tuple[float, float, float, float], high_color: tuple[float, float, float, float], low_pos: float = 0.18, high_pos: float = 1.0) -> Any:
    ramp = nodes.new(type="ShaderNodeValToRGB")
    ramp.color_ramp.elements[0].position = float(low_pos)
    ramp.color_ramp.elements[0].color = low_color
    ramp.color_ramp.elements[1].position = float(high_pos)
    ramp.color_ramp.elements[1].color = high_color
    return ramp


def _apply_noise_base_color(
    material: Any,
    *,
    low_color: tuple[float, float, float, float],
    high_color: tuple[float, float, float, float],
    scale: float,
    detail: float,
    roughness: float,
    bump_strength: float,
) -> bool:
    if _material_has_image_texture(material):
        return False
    material.use_nodes = True
    nodes = getattr(material.node_tree, "nodes", [])
    links = getattr(material.node_tree, "links", None)
    bsdf = nodes.get("Principled BSDF") if hasattr(nodes, "get") else None
    if bsdf is None or links is None:
        return False
    noise = nodes.new(type="ShaderNodeTexNoise")
    _set_socket_default(noise.inputs["Scale"], float(scale))
    _set_socket_default(noise.inputs["Detail"], float(detail))
    _set_socket_default(noise.inputs["Roughness"], 0.58)
    ramp = _add_color_ramp_node(nodes, low_color, high_color)
    links.new(noise.outputs["Fac"], ramp.inputs["Fac"])
    links.new(ramp.outputs["Color"], bsdf.inputs["Base Color"])
    if "Roughness" in bsdf.inputs:
        bsdf.inputs["Roughness"].default_value = float(roughness)
    if bump_strength > 0.0 and "Normal" in bsdf.inputs:
        bump = nodes.new(type="ShaderNodeBump")
        _set_socket_default(bump.inputs["Strength"], float(bump_strength))
        _set_socket_default(bump.inputs["Distance"], 0.045)
        links.new(noise.outputs["Fac"], bump.inputs["Height"])
        links.new(bump.outputs["Normal"], bsdf.inputs["Normal"])
    return True


def _apply_wood_shell_nodes(material: Any) -> bool:
    if _material_has_image_texture(material):
        return False
    material.use_nodes = True
    nodes = getattr(material.node_tree, "nodes", [])
    links = getattr(material.node_tree, "links", None)
    bsdf = nodes.get("Principled BSDF") if hasattr(nodes, "get") else None
    if bsdf is None or links is None:
        return False
    noise = nodes.new(type="ShaderNodeTexNoise")
    if "Scale" in noise.inputs:
        noise.inputs["Scale"].default_value = 42.0
    if "Detail" in noise.inputs:
        noise.inputs["Detail"].default_value = 9.0
    if "Roughness" in noise.inputs:
        noise.inputs["Roughness"].default_value = 0.56
    ramp = _add_color_ramp_node(
        nodes,
        (0.58, 0.40, 0.24, 1.0),
        (0.73, 0.53, 0.33, 1.0),
        low_pos=0.12,
        high_pos=1.0,
    )
    links.new(noise.outputs["Fac"], ramp.inputs["Fac"])
    links.new(ramp.outputs["Color"], bsdf.inputs["Base Color"])
    if "Roughness" in bsdf.inputs:
        bsdf.inputs["Roughness"].default_value = 0.52
    if "Normal" in bsdf.inputs:
        bump = nodes.new(type="ShaderNodeBump")
        _set_socket_default(bump.inputs["Strength"], 0.012)
        _set_socket_default(bump.inputs["Distance"], 0.018)
        links.new(noise.outputs["Fac"], bump.inputs["Height"])
        links.new(bump.outputs["Normal"], bsdf.inputs["Normal"])
    return True


def apply_cinematic_preview_material_response(bpy_module: Any, config: Mapping[str, Any] | None = None) -> dict[str, Any]:
    cfg = build_cinematic_render_config(config)
    material_policy = cfg.get("material_policy", {})
    if not material_policy.get("cinematic_preview_material_response", True):
        return {"applied": False, "updated_materials": []}
    roughness_floor = float(material_policy.get("preview_roughness_floor", 0.58))
    specular_ceiling = float(material_policy.get("preview_specular_ior_level_ceiling", 0.35))
    updated: list[str] = []
    for material in bpy_module.data.materials:
        if material is None or _screen_like_material_name(str(getattr(material, "name", ""))):
            continue
        if not getattr(material, "use_nodes", False):
            continue
        nodes = getattr(material.node_tree, "nodes", [])
        bsdf = nodes.get("Principled BSDF") if hasattr(nodes, "get") else None
        if bsdf is None:
            continue
        touched = False
        touched = _set_bsdf_float_input(bsdf, "Roughness", roughness_floor, mode="floor") or touched
        for specular_name in ("Specular IOR Level", "Specular"):
            touched = _set_bsdf_float_input(bsdf, specular_name, specular_ceiling, mode="ceiling") or touched
        for coat_name in ("Coat Weight", "Clearcoat", "Coat Roughness"):
            if coat_name in bsdf.inputs:
                if coat_name == "Coat Roughness":
                    touched = _set_bsdf_float_input(bsdf, coat_name, 0.65, mode="floor") or touched
                else:
                    touched = _set_bsdf_float_input(bsdf, coat_name, 0.0, mode="set") or touched
        if touched:
            updated.append(str(material.name))
    return {
        "applied": True,
        "updated_materials": sorted(updated),
        "updated_material_count": len(updated),
        "roughness_floor": roughness_floor,
        "specular_ior_level_ceiling": specular_ceiling,
    }


def _material_object_names(bpy_module: Any) -> dict[str, set[str]]:
    usage: dict[str, set[str]] = {}
    for obj in getattr(bpy_module.context.scene, "objects", []):
        object_name = str(getattr(obj, "name", ""))
        for slot in getattr(obj, "material_slots", []):
            material = getattr(slot, "material", None)
            if material is None:
                continue
            usage.setdefault(str(getattr(material, "name", "")), set()).add(object_name)
    return usage


def _set_reference_reflection_inputs(bsdf: Any, target: Mapping[str, Any]) -> bool:
    touched = False
    roughness = float(target.get("roughness", 0.38))
    specular = float(target.get("specular_ior_level", 0.60))
    touched = _set_bsdf_float_input(bsdf, "Roughness", roughness, mode="set") or touched
    for specular_name in ("Specular IOR Level", "Specular"):
        touched = _set_bsdf_float_input(bsdf, specular_name, specular, mode="floor") or touched
    if "Coat Weight" in bsdf.inputs:
        touched = _set_bsdf_float_input(bsdf, "Coat Weight", float(target.get("coat_weight", 0.04)), mode="set") or touched
    elif "Clearcoat" in bsdf.inputs:
        touched = _set_bsdf_float_input(bsdf, "Clearcoat", float(target.get("coat_weight", 0.04)), mode="set") or touched
    if "Coat Roughness" in bsdf.inputs:
        touched = _set_bsdf_float_input(bsdf, "Coat Roughness", float(target.get("coat_roughness", roughness)), mode="set") or touched
    return touched


def apply_reference_reflection_material_response(bpy_module: Any, config: Mapping[str, Any] | None = None) -> dict[str, Any]:
    cfg = build_cinematic_render_config(config)
    material_policy = cfg.get("material_policy", {})
    if not material_policy.get("reference_reflection_response", True):
        return {"applied": False, "updated_materials": []}
    targets = material_policy.get("reflection_targets", {}) if isinstance(material_policy.get("reflection_targets"), Mapping) else {}
    object_names_by_material = _material_object_names(bpy_module)
    updated: list[dict[str, str]] = []
    role_counts: dict[str, int] = {}
    role_priority = ["glass", "stone_or_marble", "metal_appliance", "wood_floor", "cabinet_or_table"]
    for material in bpy_module.data.materials:
        if material is None or not getattr(material, "use_nodes", False):
            continue
        material_name = str(getattr(material, "name", ""))
        roles = []
        role = reference_reflection_role_for_material(material_name)
        if role:
            roles.append(role)
        for object_name in sorted(object_names_by_material.get(material_name, set())):
            role = reference_reflection_role_for_material(material_name, object_name=object_name)
            if role:
                roles.append(role)
        if not roles:
            continue
        selected_role = min(set(roles), key=lambda item: role_priority.index(item) if item in role_priority else 99)
        target = targets.get(selected_role)
        if not isinstance(target, Mapping):
            continue
        nodes = getattr(material.node_tree, "nodes", [])
        bsdf = nodes.get("Principled BSDF") if hasattr(nodes, "get") else None
        if bsdf is None:
            continue
        if _set_reference_reflection_inputs(bsdf, target):
            updated.append({"material": material_name, "role": selected_role})
            role_counts[selected_role] = role_counts.get(selected_role, 0) + 1
    return {
        "applied": True,
        "updated_materials": updated,
        "updated_material_count": len(updated),
        "role_counts": role_counts,
    }


def reference_pbr_role_for_material_or_object(material_name: str, object_name: str = "") -> str | None:
    shell_role = reference_shell_role_for_material_or_object(material_name, object_name=object_name)
    if shell_role in {"wall", "ceiling", "trim", "wood_floor", "tile"}:
        return shell_role
    reflection_role = reference_reflection_role_for_material(material_name, object_name=object_name)
    if reflection_role in {"wood_floor", "stone_or_marble", "glass", "cabinet_or_table", "metal_appliance"}:
        return reflection_role
    return None


def _set_reference_pbr_inputs(
    material: Any,
    bsdf: Any,
    target: Mapping[str, Any],
    *,
    preserve_image_textures: bool,
) -> tuple[bool, bool]:
    has_image_texture = _material_has_image_texture(material)
    skipped_base_texture = bool(has_image_texture and preserve_image_textures)
    touched = False
    base_values = target.get("base_color")
    if isinstance(base_values, Sequence) and not isinstance(base_values, (str, bytes)) and not skipped_base_texture:
        base_color = tuple(float(value) for value in base_values[:4])
        highlight_values = target.get(
            "highlight_color",
            [
                min(base_color[0] + 0.12, 1.0),
                min(base_color[1] + 0.10, 1.0),
                min(base_color[2] + 0.08, 1.0),
                1.0,
            ],
        )
        high_color = tuple(float(value) for value in highlight_values[:4])
        bump_strength = float(target.get("bump_strength", 0.0))
        if float(target.get("noise_scale", 0.0)) > 0.0:
            touched = _apply_noise_base_color(
                material,
                low_color=base_color,
                high_color=high_color,
                scale=float(target.get("noise_scale", 44.0)),
                detail=float(target.get("noise_detail", 7.0)),
                roughness=float(target.get("roughness", 0.42)),
                bump_strength=bump_strength,
            ) or touched
        if not touched and "Base Color" in bsdf.inputs:
            bsdf.inputs["Base Color"].default_value = base_color
            touched = True
        if "Alpha" in bsdf.inputs:
            bsdf.inputs["Alpha"].default_value = base_color[3]
            touched = True
    if "roughness" in target:
        touched = _set_bsdf_float_input(bsdf, "Roughness", float(target["roughness"]), mode="set") or touched
    if "specular_ior_level" in target:
        for specular_name in ("Specular IOR Level", "Specular"):
            touched = _set_bsdf_float_input(bsdf, specular_name, float(target["specular_ior_level"]), mode="set") or touched
    if "coat_weight" in target:
        if "Coat Weight" in bsdf.inputs:
            touched = _set_bsdf_float_input(bsdf, "Coat Weight", float(target["coat_weight"]), mode="set") or touched
        elif "Clearcoat" in bsdf.inputs:
            touched = _set_bsdf_float_input(bsdf, "Clearcoat", float(target["coat_weight"]), mode="set") or touched
    if "coat_roughness" in target and "Coat Roughness" in bsdf.inputs:
        touched = _set_bsdf_float_input(bsdf, "Coat Roughness", float(target["coat_roughness"]), mode="set") or touched
    if "metallic" in target:
        touched = _set_bsdf_float_input(bsdf, "Metallic", float(target["metallic"]), mode="set") or touched
    return touched, skipped_base_texture


def apply_reference_pbr_material_pass(bpy_module: Any, config: Mapping[str, Any] | None = None) -> dict[str, Any]:
    cfg = build_cinematic_render_config(config)
    pbr_cfg = cfg.get("pbr_material_pass", {}) if isinstance(cfg.get("pbr_material_pass"), Mapping) else {}
    if not pbr_cfg.get("enabled", False):
        return {"applied": False, "updated_materials": [], "updated_material_count": 0}
    roles = pbr_cfg.get("roles", {}) if isinstance(pbr_cfg.get("roles"), Mapping) else {}
    preserve_image_textures = bool(pbr_cfg.get("preserve_image_textures", True))
    object_names_by_material = _material_object_names(bpy_module)
    role_priority = ["glass", "stone_or_marble", "metal_appliance", "wood_floor", "cabinet_or_table", "tile", "trim", "wall", "ceiling"]
    updated: list[dict[str, str]] = []
    skipped_textured: list[dict[str, str]] = []
    role_counts: dict[str, int] = {}
    for material in bpy_module.data.materials:
        if material is None or not getattr(material, "use_nodes", False):
            continue
        material_name = str(getattr(material, "name", ""))
        role_candidates: list[str] = []
        role = reference_pbr_role_for_material_or_object(material_name)
        if role:
            role_candidates.append(role)
        for object_name in sorted(object_names_by_material.get(material_name, set())):
            role = reference_pbr_role_for_material_or_object(material_name, object_name=object_name)
            if role:
                role_candidates.append(role)
        if not role_candidates:
            continue
        selected_role = min(set(role_candidates), key=lambda item: role_priority.index(item) if item in role_priority else 99)
        target = roles.get(selected_role)
        if not isinstance(target, Mapping):
            continue
        nodes = getattr(material.node_tree, "nodes", [])
        bsdf = nodes.get("Principled BSDF") if hasattr(nodes, "get") else None
        if bsdf is None:
            continue
        touched, skipped_base_texture = _set_reference_pbr_inputs(
            material,
            bsdf,
            target,
            preserve_image_textures=preserve_image_textures,
        )
        if skipped_base_texture:
            skipped_textured.append({"material": material_name, "role": selected_role})
        if touched:
            updated.append({"material": material_name, "role": selected_role})
            role_counts[selected_role] = role_counts.get(selected_role, 0) + 1
    return {
        "applied": True,
        "scope": str(pbr_cfg.get("scope", "")),
        "preserve_image_textures": preserve_image_textures,
        "updated_materials": updated,
        "updated_material_count": len(updated),
        "skipped_textured_base_color_materials": skipped_textured,
        "skipped_textured_base_color_count": len(skipped_textured),
        "role_counts": role_counts,
    }


def _archviz_floor_grain_config_v10_45(config: Mapping[str, Any] | None = None) -> dict[str, Any]:
    cfg = build_cinematic_render_config(config)
    material_policy = cfg.get("material_policy", {}) if isinstance(cfg.get("material_policy"), Mapping) else {}
    floor_cfg = material_policy.get("archviz_floor_grain", {})
    return dict(floor_cfg) if isinstance(floor_cfg, Mapping) else {}


def _clear_input_links(links: Any, socket: Any) -> None:
    for link in list(getattr(socket, "links", [])):
        try:
            links.remove(link)
        except Exception:
            pass


def _apply_archviz_floor_texture_nodes_v10_47(bpy_module: Any, material: Any, target: Mapping[str, Any]) -> bool:
    texture_path = str(target.get("base_color_texture_path") or "").strip()
    if not texture_path:
        return False
    path = Path(texture_path)
    if not path.exists():
        return False
    material.use_nodes = True
    nodes = getattr(material.node_tree, "nodes", [])
    links = getattr(material.node_tree, "links", None)
    bsdf = nodes.get("Principled BSDF") if hasattr(nodes, "get") else None
    if bsdf is None or links is None:
        return False
    try:
        image = bpy_module.data.images.load(str(path), check_existing=True)
    except Exception:
        return False
    texcoord = nodes.new(type="ShaderNodeTexCoord")
    mapping = nodes.new(type="ShaderNodeMapping")
    texture = nodes.new(type="ShaderNodeTexImage")
    texture.label = "v10_47_real_wood_floor_base_color"
    texture.image = image
    try:
        texture.extension = "REPEAT"
    except Exception:
        pass
    scale_values = target.get("texture_scale_xy", [2.0, 2.0])
    if isinstance(scale_values, Sequence) and not isinstance(scale_values, (str, bytes)) and len(scale_values) >= 2:
        try:
            mapping.inputs["Scale"].default_value[0] = float(scale_values[0])
            mapping.inputs["Scale"].default_value[1] = float(scale_values[1])
            mapping.inputs["Scale"].default_value[2] = 1.0
        except Exception:
            pass
    texcoord_output = "Generated" if "Generated" in texcoord.outputs else "Object"
    links.new(texcoord.outputs[texcoord_output], mapping.inputs["Vector"])
    links.new(mapping.outputs["Vector"], texture.inputs["Vector"])
    if "Base Color" in bsdf.inputs:
        _clear_input_links(links, bsdf.inputs["Base Color"])
        links.new(texture.outputs["Color"], bsdf.inputs["Base Color"])
    _set_reference_reflection_inputs(bsdf, target)
    return True


def _apply_archviz_floor_nodes_v10_45(bpy_module: Any, material: Any, target: Mapping[str, Any]) -> bool:
    if _apply_archviz_floor_texture_nodes_v10_47(bpy_module, material, target):
        return True
    if not bool(target.get("use_wave_fallback", True)) and str(target.get("base_color_texture_path") or "").strip():
        return False
    if _material_has_image_texture(material) and bool(target.get("preserve_image_textures", True)):
        return False
    material.use_nodes = True
    nodes = getattr(material.node_tree, "nodes", [])
    links = getattr(material.node_tree, "links", None)
    bsdf = nodes.get("Principled BSDF") if hasattr(nodes, "get") else None
    if bsdf is None or links is None:
        return False
    base_values = target.get("base_color", [0.48, 0.29, 0.14, 1.0])
    highlight_values = target.get("highlight_color", [0.88, 0.58, 0.30, 1.0])
    base_color = tuple(float(value) for value in list(base_values)[:4])
    highlight_color = tuple(float(value) for value in list(highlight_values)[:4])
    wave = nodes.new(type="ShaderNodeTexWave")
    wave.label = "v10_45_archviz_floor_long_grain"
    try:
        wave.wave_type = "BANDS"
    except Exception:
        pass
    try:
        wave.bands_direction = "X"
    except Exception:
        pass
    if "Scale" in wave.inputs:
        _set_socket_default(wave.inputs["Scale"], float(target.get("wave_scale", 18.0)))
    if "Distortion" in wave.inputs:
        _set_socket_default(wave.inputs["Distortion"], float(target.get("wave_distortion", 7.0)))
    if "Roughness" in wave.inputs:
        _set_socket_default(wave.inputs["Roughness"], 0.58)
    ramp = _add_color_ramp_node(nodes, base_color, highlight_color, low_pos=0.20, high_pos=1.0)
    if "Base Color" in bsdf.inputs:
        _clear_input_links(links, bsdf.inputs["Base Color"])
        if "Fac" in wave.outputs:
            links.new(wave.outputs["Fac"], ramp.inputs["Fac"])
        elif "Color" in wave.outputs:
            links.new(wave.outputs["Color"], ramp.inputs["Fac"])
        links.new(ramp.outputs["Color"], bsdf.inputs["Base Color"])
    bump_strength = max(0.0, float(target.get("bump_strength", 0.026)))
    if bump_strength > 0.0 and "Normal" in bsdf.inputs:
        bump = nodes.new(type="ShaderNodeBump")
        _set_socket_default(bump.inputs["Strength"], bump_strength)
        _set_socket_default(bump.inputs["Distance"], float(target.get("bump_distance", 0.035)))
        _clear_input_links(links, bsdf.inputs["Normal"])
        if "Fac" in wave.outputs:
            links.new(wave.outputs["Fac"], bump.inputs["Height"])
            links.new(bump.outputs["Normal"], bsdf.inputs["Normal"])
    material.diffuse_color = base_color
    _set_reference_reflection_inputs(bsdf, target)
    return True


def apply_archviz_floor_grain_v10_45(bpy_module: Any, config: Mapping[str, Any] | None = None) -> dict[str, Any]:
    floor_cfg = _archviz_floor_grain_config_v10_45(config)
    if not floor_cfg.get("enabled", False):
        return {"applied": False, "reason": "disabled", "updated_material_count": 0}
    object_names_by_material = _material_object_names(bpy_module)
    updated: list[str] = []
    skipped_textured: list[str] = []
    for material in bpy_module.data.materials:
        if material is None:
            continue
        material_name = str(getattr(material, "name", ""))
        roles: list[str] = []
        role = reference_shell_role_for_material_or_object(material_name)
        if role:
            roles.append(role)
        for object_name in sorted(object_names_by_material.get(material_name, set())):
            role = reference_shell_role_for_material_or_object(material_name, object_name=object_name)
            if role:
                roles.append(role)
        if "wood_floor" not in set(roles):
            continue
        if _material_has_image_texture(material) and bool(floor_cfg.get("preserve_image_textures", True)):
            skipped_textured.append(material_name)
            nodes = getattr(material.node_tree, "nodes", [])
            bsdf = nodes.get("Principled BSDF") if hasattr(nodes, "get") else None
            if bsdf is not None and _set_reference_reflection_inputs(bsdf, floor_cfg):
                updated.append(material_name)
            continue
        if _apply_archviz_floor_nodes_v10_45(bpy_module, material, floor_cfg):
            updated.append(material_name)
    return {
        "applied": True,
        "version": str(floor_cfg.get("version", "v10_45_archviz_floor_grain")),
        "updated_materials": sorted(set(updated)),
        "updated_material_count": len(set(updated)),
        "skipped_textured_materials": sorted(set(skipped_textured)),
        "skipped_textured_material_count": len(set(skipped_textured)),
        "preserve_image_textures": bool(floor_cfg.get("preserve_image_textures", True)),
        "floor_texture_path": str(floor_cfg.get("base_color_texture_path") or ""),
    }


def _set_image_color_space(image: Any, color_space: str) -> None:
    try:
        image.colorspace_settings.name = color_space
    except Exception:
        pass


def _asset_library_texture_node_v10_49(
    bpy_module: Any,
    material: Any,
    path_value: Any,
    *,
    label: str,
    color_space: str,
    vector_socket: Any | None,
    missing_paths: list[str],
) -> Any | None:
    texture_path = str(path_value or "").strip()
    if not texture_path:
        return None
    path = Path(texture_path)
    if not path.is_file():
        missing_paths.append(str(path))
        return None
    nodes = getattr(material.node_tree, "nodes", [])
    links = getattr(material.node_tree, "links", None)
    if links is None:
        return None
    try:
        image = bpy_module.data.images.load(str(path), check_existing=True)
    except Exception:
        missing_paths.append(str(path))
        return None
    _set_image_color_space(image, color_space)
    texture = nodes.new(type="ShaderNodeTexImage")
    texture.label = label
    texture.image = image
    try:
        texture.extension = "REPEAT"
    except Exception:
        pass
    if vector_socket is not None and "Vector" in texture.inputs:
        try:
            links.new(vector_socket, texture.inputs["Vector"])
        except Exception:
            pass
    return texture


def _asset_library_mapping_socket_v10_49(material: Any, target: Mapping[str, Any]) -> Any | None:
    nodes = getattr(material.node_tree, "nodes", [])
    links = getattr(material.node_tree, "links", None)
    if links is None:
        return None
    texcoord = nodes.new(type="ShaderNodeTexCoord")
    mapping = nodes.new(type="ShaderNodeMapping")
    scale_values = target.get("texture_scale_xy", [1.0, 1.0])
    if isinstance(scale_values, Sequence) and not isinstance(scale_values, (str, bytes)) and len(scale_values) >= 2:
        try:
            mapping.inputs["Scale"].default_value[0] = float(scale_values[0])
            mapping.inputs["Scale"].default_value[1] = float(scale_values[1])
            mapping.inputs["Scale"].default_value[2] = 1.0
        except Exception:
            pass
    texcoord_output = "Generated" if "Generated" in texcoord.outputs else "Object"
    try:
        links.new(texcoord.outputs[texcoord_output], mapping.inputs["Vector"])
    except Exception:
        return None
    return mapping.outputs["Vector"]


def _apply_asset_library_pbr_nodes_v10_49(
    bpy_module: Any,
    material: Any,
    target: Mapping[str, Any],
) -> tuple[bool, list[str], list[str]]:
    material.use_nodes = True
    nodes = getattr(material.node_tree, "nodes", [])
    links = getattr(material.node_tree, "links", None)
    bsdf = nodes.get("Principled BSDF") if hasattr(nodes, "get") else None
    if bsdf is None or links is None:
        return False, [], []

    missing_paths: list[str] = []
    applied_channels: list[str] = []
    vector_socket = _asset_library_mapping_socket_v10_49(material, target)
    base_color = _asset_library_texture_node_v10_49(
        bpy_module,
        material,
        target.get("base_color_texture_path"),
        label="v10_49_asset_library_base_color",
        color_space="sRGB",
        vector_socket=vector_socket,
        missing_paths=missing_paths,
    )
    if base_color is not None and "Base Color" in bsdf.inputs:
        _clear_input_links(links, bsdf.inputs["Base Color"])
        links.new(base_color.outputs["Color"], bsdf.inputs["Base Color"])
        applied_channels.append("base_color")

    normal = _asset_library_texture_node_v10_49(
        bpy_module,
        material,
        target.get("normal_texture_path"),
        label="v10_49_asset_library_normal",
        color_space="Non-Color",
        vector_socket=vector_socket,
        missing_paths=missing_paths,
    )
    if normal is not None and "Normal" in bsdf.inputs:
        normal_map = nodes.new(type="ShaderNodeNormalMap")
        try:
            normal_map.inputs["Strength"].default_value = float(target.get("normal_strength", 0.06))
        except Exception:
            pass
        _clear_input_links(links, bsdf.inputs["Normal"])
        links.new(normal.outputs["Color"], normal_map.inputs["Color"])
        links.new(normal_map.outputs["Normal"], bsdf.inputs["Normal"])
        applied_channels.append("normal")

    roughness = _asset_library_texture_node_v10_49(
        bpy_module,
        material,
        target.get("roughness_texture_path"),
        label="v10_49_asset_library_roughness",
        color_space="Non-Color",
        vector_socket=vector_socket,
        missing_paths=missing_paths,
    )
    if roughness is not None and "Roughness" in bsdf.inputs:
        _clear_input_links(links, bsdf.inputs["Roughness"])
        links.new(roughness.outputs["Color"], bsdf.inputs["Roughness"])
        applied_channels.append("roughness")
    elif target.get("gloss_texture_path") and "Roughness" in bsdf.inputs:
        gloss = _asset_library_texture_node_v10_49(
            bpy_module,
            material,
            target.get("gloss_texture_path"),
            label="v10_49_asset_library_gloss_inverted_to_roughness",
            color_space="Non-Color",
            vector_socket=vector_socket,
            missing_paths=missing_paths,
        )
        if gloss is not None:
            invert = nodes.new(type="ShaderNodeInvert")
            try:
                invert.inputs["Fac"].default_value = 1.0
            except Exception:
                pass
            _clear_input_links(links, bsdf.inputs["Roughness"])
            links.new(gloss.outputs["Color"], invert.inputs["Color"])
            links.new(invert.outputs["Color"], bsdf.inputs["Roughness"])
            applied_channels.append("gloss_as_roughness")

    _set_reference_reflection_inputs(bsdf, target)
    return bool(applied_channels), missing_paths, applied_channels


def apply_asset_library_surface_materials_v10_49(bpy_module: Any, config: Mapping[str, Any] | None = None) -> dict[str, Any]:
    cfg = build_cinematic_render_config(config)
    material_policy = cfg.get("material_policy", {}) if isinstance(cfg.get("material_policy"), Mapping) else {}
    surface_cfg = material_policy.get("asset_library_surface_materials", {})
    if not isinstance(surface_cfg, Mapping) or not surface_cfg.get("enabled", False):
        return {"applied": False, "reason": "disabled", "updated_material_count": 0}

    roles = surface_cfg.get("roles", {}) if isinstance(surface_cfg.get("roles"), Mapping) else {}
    object_names_by_material = _material_object_names(bpy_module)
    role_priority = ["wood_floor", "ceiling", "wall", "trim"]
    updated: list[dict[str, Any]] = []
    missing_paths: list[str] = []
    role_counts: dict[str, int] = {}
    channel_counts: dict[str, int] = {}

    for material in bpy_module.data.materials:
        if material is None:
            continue
        material_name = str(getattr(material, "name", ""))
        role_candidates: list[str] = []
        role = reference_shell_role_for_material_or_object(material_name)
        if role:
            role_candidates.append(role)
        for object_name in sorted(object_names_by_material.get(material_name, set())):
            role = reference_shell_role_for_material_or_object(material_name, object_name=object_name)
            if role:
                role_candidates.append(role)
        if not role_candidates:
            continue
        selected_role = min(set(role_candidates), key=lambda item: role_priority.index(item) if item in role_priority else 99)
        target = roles.get(selected_role)
        if not isinstance(target, Mapping):
            continue
        touched, missing, applied_channels = _apply_asset_library_pbr_nodes_v10_49(bpy_module, material, target)
        missing_paths.extend(missing)
        if not touched:
            continue
        role_counts[selected_role] = role_counts.get(selected_role, 0) + 1
        for channel in applied_channels:
            channel_counts[channel] = channel_counts.get(channel, 0) + 1
        updated.append({"material": material_name, "role": selected_role, "channels": applied_channels})

    return {
        "applied": True,
        "version": str(surface_cfg.get("version", "v10_49_asset_library_hdr_pbr")),
        "asset_library_root": str(DEFAULT_ASSET_LIBRARY_ROOT),
        "updated_materials": updated,
        "updated_material_count": len(updated),
        "role_counts": role_counts,
        "channel_counts": channel_counts,
        "missing_texture_paths": sorted(set(missing_paths)),
        "missing_texture_count": len(set(missing_paths)),
    }


def apply_reference_screen_material_guard(bpy_module: Any, config: Mapping[str, Any] | None = None) -> dict[str, Any]:
    cfg = build_cinematic_render_config(config)
    material_policy = cfg.get("material_policy", {})
    if not material_policy.get("screen_material_guard", True):
        return {"applied": False, "updated_materials": []}
    screen_color = tuple(float(value) for value in material_policy.get("screen_base_color", [0.018, 0.019, 0.018, 1.0]))
    screen_roughness = float(material_policy.get("screen_roughness", 0.30))
    screen_specular = float(material_policy.get("screen_specular_ior_level", 0.58))
    screen_coat_weight = float(material_policy.get("screen_coat_weight", 0.0))
    screen_coat_roughness = float(material_policy.get("screen_coat_roughness", screen_roughness))
    updated: list[str] = []
    seen: set[str] = set()
    for obj in getattr(bpy_module.context.scene, "objects", []):
        if not is_reference_screen_object_name(str(getattr(obj, "name", ""))):
            continue
        for slot in getattr(obj, "material_slots", []):
            material = getattr(slot, "material", None)
            if material is None or not getattr(material, "use_nodes", False):
                continue
            material_name = str(getattr(material, "name", ""))
            nodes = getattr(material.node_tree, "nodes", [])
            bsdf = nodes.get("Principled BSDF") if hasattr(nodes, "get") else None
            if bsdf is None:
                continue
            if "Base Color" in bsdf.inputs:
                bsdf.inputs["Base Color"].default_value = screen_color
            if "Alpha" in bsdf.inputs:
                bsdf.inputs["Alpha"].default_value = screen_color[3]
            _set_bsdf_float_input(bsdf, "Roughness", screen_roughness, mode="set")
            for specular_name in ("Specular IOR Level", "Specular"):
                _set_bsdf_float_input(bsdf, specular_name, screen_specular, mode="set")
            if "Coat Weight" in bsdf.inputs:
                _set_bsdf_float_input(bsdf, "Coat Weight", screen_coat_weight, mode="set")
            elif "Clearcoat" in bsdf.inputs:
                _set_bsdf_float_input(bsdf, "Clearcoat", screen_coat_weight, mode="set")
            if "Coat Roughness" in bsdf.inputs:
                _set_bsdf_float_input(bsdf, "Coat Roughness", screen_coat_roughness, mode="set")
            if material_name not in seen:
                seen.add(material_name)
                updated.append(material_name)
    return {
        "applied": True,
        "updated_materials": sorted(updated),
        "updated_material_count": len(updated),
        "screen_base_color": list(screen_color),
        "screen_roughness": screen_roughness,
        "screen_specular_ior_level": screen_specular,
        "screen_coat_weight": screen_coat_weight,
        "screen_coat_roughness": screen_coat_roughness,
    }


def _real_asset_sanitizer_config_v10_44(config: Mapping[str, Any] | None = None) -> dict[str, Any]:
    cfg = build_cinematic_render_config(config)
    material_policy = cfg.get("material_policy", {}) if isinstance(cfg.get("material_policy"), Mapping) else {}
    sanitizer = material_policy.get("real_asset_preview_material_sanitizer", {})
    return dict(sanitizer) if isinstance(sanitizer, Mapping) else {}


def real_asset_preview_material_target_v10_44(
    entity: Mapping[str, Any],
    config: Mapping[str, Any] | None = None,
) -> dict[str, Any] | None:
    sanitizer = _real_asset_sanitizer_config_v10_44(config)
    if not sanitizer.get("enabled", False):
        return None
    role = str(entity.get("role") or entity.get("canonical_role") or "").strip().lower()
    if not role:
        return None
    if bool(sanitizer.get("preserve_tv_screen_black", True)) and role in {"television", "tv", "screen", "monitor"}:
        return None
    roles = sanitizer.get("roles", {}) if isinstance(sanitizer.get("roles"), Mapping) else {}
    room_id = str(entity.get("room_id") or "").strip().lower()
    candidates = [f"{room_id}:{role}"] if room_id else []
    candidates.append(role)
    for target_key in candidates:
        target = roles.get(target_key)
        if isinstance(target, Mapping):
            return {**dict(target), "target_key": target_key}
    return None


def _entity_lookup_by_id_v10_44(composition_manifest: Mapping[str, Any] | None) -> dict[str, Mapping[str, Any]]:
    if not isinstance(composition_manifest, Mapping):
        return {}
    entities = composition_manifest.get("entities")
    if not isinstance(entities, list):
        return {}
    lookup: dict[str, Mapping[str, Any]] = {}
    for entity in entities:
        if not isinstance(entity, Mapping):
            continue
        entity_id = str(entity.get("entity_id") or "").strip()
        if entity_id:
            lookup[entity_id] = entity
    return lookup


def _sanitized_material_name_v10_44(target: Mapping[str, Any]) -> str:
    raw = str(target.get("material_name") or target.get("target_key") or "preview_material")
    safe = _safe_filename_token(raw)
    return f"RHG_{safe}"


def _create_or_update_sanitized_material_v10_44(
    bpy_module: Any,
    target: Mapping[str, Any],
) -> Any:
    material_name = _sanitized_material_name_v10_44(target)
    material = bpy_module.data.materials.get(material_name) or bpy_module.data.materials.new(material_name)
    base_values = target.get("base_color", [0.72, 0.62, 0.50, 1.0])
    highlight_values = target.get("highlight_color", base_values)
    base_color = tuple(float(value) for value in list(base_values)[:4])
    highlight_color = tuple(float(value) for value in list(highlight_values)[:4])
    if len(base_color) != 4:
        base_color = (0.72, 0.62, 0.50, 1.0)
    if len(highlight_color) != 4:
        highlight_color = base_color
    roughness = float(target.get("roughness", 0.50))
    material.diffuse_color = base_color
    _set_principled_inputs(material, base_color, roughness)
    if float(target.get("noise_scale", 0.0)) > 0.0:
        _apply_noise_base_color(
            material,
            low_color=base_color,
            high_color=highlight_color,
            scale=float(target.get("noise_scale", 36.0)),
            detail=float(target.get("noise_detail", 7.0)),
            roughness=roughness,
            bump_strength=float(target.get("bump_strength", 0.0)),
        )
    nodes = getattr(material.node_tree, "nodes", [])
    bsdf = nodes.get("Principled BSDF") if hasattr(nodes, "get") else None
    if bsdf is not None:
        if "specular_ior_level" in target:
            for specular_name in ("Specular IOR Level", "Specular"):
                _set_bsdf_float_input(bsdf, specular_name, float(target["specular_ior_level"]), mode="set")
        if "coat_weight" in target:
            if "Coat Weight" in bsdf.inputs:
                _set_bsdf_float_input(bsdf, "Coat Weight", float(target["coat_weight"]), mode="set")
            elif "Clearcoat" in bsdf.inputs:
                _set_bsdf_float_input(bsdf, "Clearcoat", float(target["coat_weight"]), mode="set")
        if "coat_roughness" in target and "Coat Roughness" in bsdf.inputs:
            _set_bsdf_float_input(bsdf, "Coat Roughness", float(target["coat_roughness"]), mode="set")
    return material


def apply_real_asset_preview_material_sanitizer_v10_44(
    bpy_module: Any,
    composition_manifest: Mapping[str, Any] | None,
    config: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    sanitizer = _real_asset_sanitizer_config_v10_44(config)
    if not sanitizer.get("enabled", False):
        return {"applied": False, "reason": "disabled", "updated_entity_count": 0, "updated_slot_count": 0}
    entity_lookup = _entity_lookup_by_id_v10_44(composition_manifest)
    if not entity_lookup:
        return {
            "applied": False,
            "reason": "missing_composition_manifest_entities",
            "updated_entity_count": 0,
            "updated_slot_count": 0,
        }
    updated_entities: dict[str, dict[str, Any]] = {}
    updated_slot_count = 0
    for obj in getattr(bpy_module.context.scene, "objects", []):
        if str(getattr(obj, "type", "")) != "MESH":
            continue
        try:
            entity_id = str(obj.get("entity_id") or "").strip()
        except Exception:
            entity_id = ""
        if not entity_id or entity_id not in entity_lookup:
            continue
        target = real_asset_preview_material_target_v10_44(entity_lookup[entity_id], config)
        if target is None:
            continue
        material = _create_or_update_sanitized_material_v10_44(bpy_module, target)
        slots = list(getattr(obj, "material_slots", []))
        if slots:
            for slot in slots:
                slot.material = material
                updated_slot_count += 1
        else:
            data_materials = getattr(getattr(obj, "data", None), "materials", None)
            if data_materials is not None:
                data_materials.append(material)
                updated_slot_count += 1
        entity = entity_lookup[entity_id]
        updated_entities[entity_id] = {
            "entity_id": entity_id,
            "role": str(entity.get("role") or ""),
            "room_id": str(entity.get("room_id") or ""),
            "target_key": str(target.get("target_key") or ""),
            "material": str(material.name),
        }
    role_counts: dict[str, int] = {}
    for item in updated_entities.values():
        target_key = item["target_key"]
        role_counts[target_key] = role_counts.get(target_key, 0) + 1
    return {
        "schema": "robohavengen.render.real_asset_preview_material_sanitizer.v10_44",
        "applied": True,
        "version": str(sanitizer.get("version") or "v10_44_realasset_photoreal_preview"),
        "updated_entity_count": len(updated_entities),
        "updated_slot_count": updated_slot_count,
        "role_counts": role_counts,
        "updated_examples": list(updated_entities.values())[:30],
        "preserve_tv_screen_black": bool(sanitizer.get("preserve_tv_screen_black", True)),
    }


def apply_cinematic_shell_materials(bpy_module: Any, config: Mapping[str, Any] | None = None) -> dict[str, Any]:
    cfg = build_cinematic_render_config(config)
    material_policy = cfg.get("material_policy", {})
    if not material_policy.get("enhance_structural_shell_materials", True):
        return {"applied": False, "updated_materials": []}
    shell_overrides = {
        "v16_clean_white_wall": ((0.70, 0.68, 0.63, 1.0), 0.76),
        "v16_wall_cap_clean_white": ((0.78, 0.76, 0.71, 1.0), 0.70),
        "v16_baseboard_clean_white": ((0.84, 0.82, 0.78, 1.0), 0.58),
        "v8_warm_wood_floor": ((0.66, 0.45, 0.26, 1.0), 0.52),
        "v8_floor_plank_groove": ((0.30, 0.20, 0.13, 1.0), 0.58),
        "v8_soft_rug_desaturated": ((0.56, 0.52, 0.46, 1.0), 0.82),
        "v8_matte_ceramic_tile": ((0.72, 0.74, 0.72, 1.0), 0.68),
    }
    updated: list[str] = []
    textured: list[str] = []
    reference_toned: list[dict[str, str]] = []
    for material in bpy_module.data.materials:
        override = shell_overrides.get(material.name)
        if override is None:
            continue
        color, roughness = override
        if _set_principled_inputs(material, color, roughness):
            updated.append(material.name)
        if material.name == "v8_warm_wood_floor" and _apply_wood_shell_nodes(material):
            textured.append(material.name)
        elif material.name in {"v16_clean_white_wall", "v16_wall_cap_clean_white"} and _apply_noise_base_color(
            material,
            low_color=(0.62, 0.60, 0.55, 1.0),
            high_color=(0.80, 0.78, 0.73, 1.0),
            scale=34.0,
            detail=6.0,
            roughness=0.78,
            bump_strength=0.018,
        ):
            textured.append(material.name)
        elif material.name == "v8_matte_ceramic_tile" and _apply_noise_base_color(
            material,
            low_color=(0.62, 0.64, 0.62, 1.0),
            high_color=(0.82, 0.84, 0.82, 1.0),
            scale=22.0,
            detail=4.0,
            roughness=0.72,
            bump_strength=0.01,
        ):
            textured.append(material.name)

    tone_policy = material_policy.get("reference_shell_material_tone", {})
    if isinstance(tone_policy, Mapping) and tone_policy.get("enabled", False):
        roles = tone_policy.get("roles", {}) if isinstance(tone_policy.get("roles"), Mapping) else {}
        object_names_by_material: dict[str, set[str]] = {}
        for obj in getattr(bpy_module.context.scene, "objects", []):
            object_name = str(getattr(obj, "name", ""))
            for slot in getattr(obj, "material_slots", []):
                material = getattr(slot, "material", None)
                if material is None:
                    continue
                object_names_by_material.setdefault(str(getattr(material, "name", "")), set()).add(object_name)
        for material in bpy_module.data.materials:
            if material is None:
                continue
            material_name = str(getattr(material, "name", ""))
            role_candidates: list[str] = []
            role = reference_shell_role_for_material_or_object(material_name)
            if role:
                role_candidates.append(role)
            for object_name in sorted(object_names_by_material.get(material_name, set())):
                role = reference_shell_role_for_material_or_object(material_name, object_name=object_name)
                if role:
                    role_candidates.append(role)
            if not role_candidates:
                continue
            selected_role = role_candidates[0]
            role_policy = roles.get(selected_role)
            if not isinstance(role_policy, Mapping):
                continue
            base_color_values = role_policy.get("base_color", [0.74, 0.70, 0.62, 1.0])
            base_color = tuple(float(value) for value in base_color_values[:4])
            roughness = float(role_policy.get("roughness", 0.62))
            touched = False
            if selected_role in {"wall", "ceiling", "tile", "rug"}:
                high_values = role_policy.get("highlight_color", [min(base_color[0] + 0.12, 1.0), min(base_color[1] + 0.10, 1.0), min(base_color[2] + 0.08, 1.0), 1.0])
                high_color = tuple(float(value) for value in high_values[:4])
                touched = _apply_noise_base_color(
                    material,
                    low_color=base_color,
                    high_color=high_color,
                    scale=float(role_policy.get("noise_scale", 34.0)),
                    detail=7.0,
                    roughness=roughness,
                    bump_strength=float(role_policy.get("bump_strength", 0.012)),
                )
            elif selected_role == "wood_floor":
                high_values = role_policy.get("highlight_color", [0.84, 0.60, 0.34, 1.0])
                high_color = tuple(float(value) for value in high_values[:4])
                touched = _apply_noise_base_color(
                    material,
                    low_color=base_color,
                    high_color=high_color,
                    scale=float(role_policy.get("noise_scale", 55.0)),
                    detail=10.0,
                    roughness=roughness,
                    bump_strength=float(role_policy.get("bump_strength", 0.018)),
                )
            if not touched:
                touched = _set_principled_inputs(material, base_color, roughness)
            if touched:
                if material_name not in updated:
                    updated.append(material_name)
                if selected_role in {"wall", "ceiling", "wood_floor", "tile", "rug"} and material_name not in textured:
                    textured.append(material_name)
                reference_toned.append({"material": material_name, "role": selected_role})
    return {
        "applied": True,
        "updated_materials": sorted(updated),
        "procedural_detail_materials": sorted(textured),
        "reference_tone_materials": reference_toned,
        "reference_tone_material_count": len(reference_toned),
    }


def count_image_texture_nodes(bpy_module: Any) -> dict[str, Any]:
    material_count = 0
    texture_node_count = 0
    image_paths: set[str] = set()
    for material in bpy_module.data.materials:
        if material is None:
            continue
        material_count += 1
        if not getattr(material, "use_nodes", False):
            continue
        for node in getattr(material.node_tree, "nodes", []):
            if getattr(node, "bl_idname", "") != "ShaderNodeTexImage":
                continue
            texture_node_count += 1
            image = getattr(node, "image", None)
            filepath = getattr(image, "filepath", None) if image else None
            if filepath:
                image_paths.add(str(filepath))
    return {
        "material_count": material_count,
        "texture_node_count": texture_node_count,
        "image_paths": sorted(image_paths),
    }


def _object_bounds_xy(bpy_module: Any) -> tuple[float, float, float, float]:
    from mathutils import Vector  # type: ignore

    min_x = math.inf
    min_y = math.inf
    max_x = -math.inf
    max_y = -math.inf
    for obj in bpy_module.context.scene.objects:
        if getattr(obj, "hide_render", False):
            continue
        if getattr(obj, "type", None) not in {"MESH", "CURVE", "EMPTY"}:
            continue
        for corner in getattr(obj, "bound_box", []):
            world = obj.matrix_world @ Vector(corner)
            min_x = min(min_x, float(world.x))
            min_y = min(min_y, float(world.y))
            max_x = max(max_x, float(world.x))
            max_y = max(max_y, float(world.y))
    if not math.isfinite(min_x):
        return (-2.0, -2.0, 2.0, 2.0)
    return (min_x, min_y, max_x, max_y)


def _scene_room_bounds_from_manifest(manifest: Mapping[str, Any] | None) -> list[dict[str, Any]]:
    if not isinstance(manifest, Mapping):
        return []
    room_bounds: list[dict[str, Any]] = []
    for room in manifest.get("rooms", []):
        if not isinstance(room, Mapping):
            continue
        bounds = room.get("bounds_m")
        if not isinstance(bounds, list) or len(bounds) < 4:
            continue
        try:
            min_x, min_y, max_x, max_y = [float(value) for value in bounds[:4]]
        except (TypeError, ValueError):
            continue
        if max_x <= min_x or max_y <= min_y:
            continue
        room_bounds.append(
            {
                "room_id": str(room.get("room_id") or room.get("room_type") or f"room_{len(room_bounds) + 1:02d}"),
                "room_type": str(room.get("room_type") or ""),
                "bounds_m": [min_x, min_y, max_x, max_y],
            }
        )
    return room_bounds


def _room_layout_brief_from_composition_manifest(manifest: Mapping[str, Any] | None) -> dict[str, Any]:
    if not isinstance(manifest, Mapping):
        return {}
    contract = manifest.get("metric_layout_contract")
    if not isinstance(contract, Mapping):
        return {}
    astra_brief = contract.get("astra_layout_brief")
    if not isinstance(astra_brief, Mapping):
        return {}
    rooms = astra_brief.get("rooms")
    if not isinstance(rooms, Mapping):
        return {}
    return {str(key): value for key, value in rooms.items()}


def _is_bedroom_room(room: Mapping[str, Any]) -> bool:
    room_id = str(room.get("room_id") or "").lower()
    room_type = str(room.get("room_type") or "").lower()
    text = f"{room_id} {room_type}"
    return "bedroom" in text or "master" in text or "guest" in text


def _normalise_wall_side(side: Any, fallback: str = "north") -> str:
    text = str(side or "").strip().lower()
    aliases = {
        "n": "north",
        "north": "north",
        "北": "north",
        "s": "south",
        "south": "south",
        "南": "south",
        "e": "east",
        "east": "east",
        "东": "east",
        "w": "west",
        "west": "west",
        "西": "west",
    }
    return aliases.get(text, fallback)


def scene_windows_v16_59_from_composition_manifest(composition_manifest: Mapping[str, Any] | None) -> list[dict[str, Any]]:
    if not isinstance(composition_manifest, Mapping):
        return []
    contract = composition_manifest.get("metric_layout_contract")
    if not isinstance(contract, Mapping):
        return []
    windows = contract.get("windows")
    if not isinstance(windows, list):
        return []
    out: list[dict[str, Any]] = []
    for window in windows:
        if not isinstance(window, Mapping):
            continue
        if str(window.get("source") or "") != "v16_59_archviz_real_window_planner":
            continue
        if window.get("daylight_portal_v16_59") is not True:
            continue
        item = dict(window)
        item["side"] = str(item.get("side") or "")
        out.append(item)
    return out


def _bedroom_headboard_side_from_layout(room: Mapping[str, Any], layout_brief: Mapping[str, Any]) -> str:
    candidate_keys = [
        str(room.get("room_id") or ""),
        str(room.get("room_type") or ""),
        str(room.get("room_id") or "").lower(),
        str(room.get("room_type") or "").lower(),
    ]
    for key in candidate_keys:
        if not key:
            continue
        entry = layout_brief.get(key)
        if isinstance(entry, Mapping):
            return _normalise_wall_side(entry.get("bed_headboard_side"), fallback="north")
    return "north"


def _wallpaper_panel_for_room(
    room: Mapping[str, Any],
    *,
    side: str,
    bottom_z: float,
    top_z: float,
    thickness_m: float,
    inset_m: float,
    material: str,
) -> dict[str, Any] | None:
    bounds = room.get("bounds_m")
    if not isinstance(bounds, list) or len(bounds) < 4:
        return None
    try:
        min_x, min_y, max_x, max_y = [float(value) for value in bounds[:4]]
    except (TypeError, ValueError):
        return None
    if max_x <= min_x or max_y <= min_y or top_z <= bottom_z:
        return None
    room_id = str(room.get("room_id") or room.get("room_type") or "bedroom")
    token = "".join(ch if ch.isalnum() or ch in {"-", "_"} else "_" for ch in room_id).strip("_") or "bedroom"
    height = max(top_z - bottom_z, 0.04)
    center_z = bottom_z + height / 2.0
    side = _normalise_wall_side(side)
    if side == "north":
        location = [(min_x + max_x) / 2.0, max_y - inset_m, center_z]
        size_m = [max(max_x - min_x, 0.2), thickness_m, height]
    elif side == "south":
        location = [(min_x + max_x) / 2.0, min_y + inset_m, center_z]
        size_m = [max(max_x - min_x, 0.2), thickness_m, height]
    elif side == "east":
        location = [max_x - inset_m, (min_y + max_y) / 2.0, center_z]
        size_m = [thickness_m, max(max_y - min_y, 0.2), height]
    else:
        side = "west"
        location = [min_x + inset_m, (min_y + max_y) / 2.0, center_z]
        size_m = [thickness_m, max(max_y - min_y, 0.2), height]
    return {
        "name": f"reference_photo_bedroom_wallpaper__{token}__{side}",
        "room_id": room_id,
        "room_type": str(room.get("room_type") or ""),
        "side": side,
        "render_only": True,
        "export_to_usd": False,
        "physics_enabled": False,
        "casts_shadow": False,
        "location": [round(float(value), 4) for value in location],
        "size_m": [round(max(0.01, float(value)), 4) for value in size_m],
        "bottom_z_m": round(bottom_z, 4),
        "top_z_m": round(top_z, 4),
        "material": material,
    }


def _bedroom_wallpaper_panels_from_spec(
    spec: Mapping[str, Any],
    profile: Mapping[str, Any],
    *,
    ceiling_height: float,
) -> list[dict[str, Any]]:
    rooms = spec.get("scene_room_bounds_m")
    if not isinstance(rooms, list):
        return []
    layout_brief = spec.get("room_layout_brief")
    if not isinstance(layout_brief, Mapping):
        layout_brief = {}
    bottom_z = max(0.0, float(profile.get("bedroom_wallpaper_bottom_z_m", 0.08)))
    top_z = min(ceiling_height - 0.08, max(bottom_z + 0.04, float(profile.get("bedroom_wallpaper_top_z_m", 2.78))))
    thickness_m = max(0.006, float(profile.get("bedroom_wallpaper_thickness_m", 0.018)))
    inset_m = max(thickness_m / 2.0, float(profile.get("bedroom_wallpaper_inset_m", 0.025)))
    material = str(profile.get("bedroom_wallpaper_material") or "reference_photo_bedroom_linen_wallpaper")
    panels: list[dict[str, Any]] = []
    for room in rooms:
        if not isinstance(room, Mapping) or not _is_bedroom_room(room):
            continue
        side = _bedroom_headboard_side_from_layout(room, layout_brief)
        panel = _wallpaper_panel_for_room(
            room,
            side=side,
            bottom_z=bottom_z,
            top_z=top_z,
            thickness_m=thickness_m,
            inset_m=inset_m,
            material=material,
        )
        if panel is not None:
            panels.append(panel)
    return panels


def _is_living_room(room: Mapping[str, Any]) -> bool:
    room_id = str(room.get("room_id") or "").lower()
    room_type = str(room.get("room_type") or "").lower()
    return "living" in f"{room_id} {room_type}"


def _living_media_side_from_layout(room: Mapping[str, Any], layout_brief: Mapping[str, Any]) -> str:
    candidate_keys = [
        str(room.get("room_id") or ""),
        str(room.get("room_type") or ""),
        str(room.get("room_id") or "").lower(),
        str(room.get("room_type") or "").lower(),
    ]
    for key in candidate_keys:
        if not key:
            continue
        entry = layout_brief.get(key)
        if isinstance(entry, Mapping):
            return _normalise_wall_side(entry.get("media_side"), fallback="north")
    return "north"


def _panel_on_room_wall(
    *,
    room: Mapping[str, Any],
    side: str,
    center_offset_m: float,
    bottom_z: float,
    width_m: float,
    height_m: float,
    thickness_m: float,
    inset_m: float,
    name: str,
    material: str,
    role: str,
) -> dict[str, Any] | None:
    bounds = room.get("bounds_m")
    if not isinstance(bounds, list) or len(bounds) < 4:
        return None
    try:
        min_x, min_y, max_x, max_y = [float(value) for value in bounds[:4]]
    except (TypeError, ValueError):
        return None
    if max_x <= min_x or max_y <= min_y or width_m <= 0.0 or height_m <= 0.0:
        return None
    side = _normalise_wall_side(side)
    center_z = bottom_z + height_m / 2.0
    room_center_x = (min_x + max_x) / 2.0
    room_center_y = (min_y + max_y) / 2.0
    if side == "north":
        location = [room_center_x + center_offset_m, max_y - inset_m, center_z]
        size_m = [width_m, thickness_m, height_m]
        angle_rad = 0.0
    elif side == "south":
        location = [room_center_x + center_offset_m, min_y + inset_m, center_z]
        size_m = [width_m, thickness_m, height_m]
        angle_rad = 0.0
    elif side == "east":
        location = [max_x - inset_m, room_center_y + center_offset_m, center_z]
        size_m = [thickness_m, width_m, height_m]
        angle_rad = math.pi / 2.0
    else:
        side = "west"
        location = [min_x + inset_m, room_center_y + center_offset_m, center_z]
        size_m = [thickness_m, width_m, height_m]
        angle_rad = math.pi / 2.0
    return {
        "name": name,
        "room_id": str(room.get("room_id") or "living"),
        "room_type": str(room.get("room_type") or ""),
        "role": role,
        "side": side,
        "render_only": True,
        "export_to_usd": False,
        "physics_enabled": False,
        "casts_shadow": False,
        "location": [round(float(value), 4) for value in location],
        "size_m": [round(max(0.01, float(value)), 4) for value in size_m],
        "angle_rad": round(angle_rad, 6),
        "material": material,
    }


def _living_wall_styling_from_spec(spec: Mapping[str, Any], profile: Mapping[str, Any]) -> dict[str, Any]:
    mode = str(profile.get("living_wall_styling_mode") or "media_wall_gallery")
    if not bool(profile.get("living_wall_styling_enabled", False)) or mode != "media_wall_gallery":
        return {
            "enabled": False,
            "render_phase": "room_perspective_only",
            "purpose": "disabled",
            "mode": mode,
            "art_panels": [],
            "frame_panels": [],
        }
    rooms = spec.get("scene_room_bounds_m")
    if not isinstance(rooms, list):
        return {
            "enabled": False,
            "render_phase": "room_perspective_only",
            "purpose": "no_room_bounds",
            "mode": mode,
            "art_panels": [],
            "frame_panels": [],
        }
    layout_brief = spec.get("room_layout_brief")
    if not isinstance(layout_brief, Mapping):
        layout_brief = {}
    art_material = str(profile.get("living_wall_art_material") or "reference_photo_living_wall_art_canvas")
    frame_material = str(profile.get("living_wall_art_frame_material") or "reference_photo_living_wall_art_frame")
    width_m = max(0.2, float(profile.get("living_wall_art_width_m", 0.72)))
    height_m = max(0.2, float(profile.get("living_wall_art_height_m", 0.82)))
    bottom_z = max(0.2, float(profile.get("living_wall_art_bottom_z_m", 1.30)))
    thickness_m = max(0.008, float(profile.get("living_wall_art_thickness_m", 0.024)))
    art_panels: list[dict[str, Any]] = []
    frame_panels: list[dict[str, Any]] = []
    for room in rooms:
        if not isinstance(room, Mapping) or not _is_living_room(room):
            continue
        side = _living_media_side_from_layout(room, layout_brief)
        bounds = room.get("bounds_m")
        span = 4.0
        if isinstance(bounds, list) and len(bounds) >= 4:
            try:
                min_x, min_y, max_x, max_y = [float(value) for value in bounds[:4]]
                span = (max_x - min_x) if side in {"north", "south"} else (max_y - min_y)
            except (TypeError, ValueError):
                span = 4.0
        offsets = [-min(span * 0.18, 0.68), min(span * 0.18, 0.68)]
        room_id = str(room.get("room_id") or "living")
        for index, offset in enumerate(offsets, start=1):
            token = "".join(ch if ch.isalnum() or ch in {"-", "_"} else "_" for ch in room_id).strip("_") or "living"
            art = _panel_on_room_wall(
                room=room,
                side=side,
                center_offset_m=offset,
                bottom_z=bottom_z,
                width_m=width_m,
                height_m=height_m,
                thickness_m=thickness_m,
                inset_m=0.055,
                name=f"reference_photo_living_wall_art__{token}_{index:02d}",
                material=art_material,
                role="art_canvas",
            )
            frame = _panel_on_room_wall(
                room=room,
                side=side,
                center_offset_m=offset,
                bottom_z=bottom_z - 0.035,
                width_m=width_m + 0.08,
                height_m=height_m + 0.08,
                thickness_m=thickness_m * 0.72,
                inset_m=0.040,
                name=f"reference_photo_living_wall_art_frame__{token}_{index:02d}",
                material=frame_material,
                role="art_frame",
            )
            if frame is not None:
                frame_panels.append(frame)
            if art is not None:
                art_panels.append(art)
    return {
        "enabled": bool(art_panels),
        "render_phase": "room_perspective_only",
        "purpose": "reduce_blank_media_wall_and_add_reference_style_wall_detail",
        "mode": mode,
        "render_only": True,
        "export_to_usd": False,
        "physics_enabled": False,
        "material": art_material,
        "frame_material": frame_material,
        "base_color": _profile_rgb(profile, "living_wall_art_base_color", [0.86, 0.82, 0.74, 1.0]),
        "accent_color": _profile_rgb(profile, "living_wall_art_accent_color", [0.48, 0.56, 0.54, 1.0]),
        "frame_color": _profile_rgb(profile, "living_wall_art_frame_color", [0.08, 0.07, 0.06, 1.0]),
        "art_panels": art_panels,
        "frame_panels": frame_panels,
    }


def _large_window_portal_from_spec(
    spec: Mapping[str, Any],
    profile: Mapping[str, Any],
    *,
    ceiling_height: float,
) -> dict[str, Any]:
    if not bool(profile.get("large_window_portal_enabled", False)):
        return {
            "enabled": False,
            "render_phase": "room_perspective_only",
            "purpose": "disabled",
            "glass_panels": [],
            "frame_panels": [],
            "backdrop_panels": [],
            "light": {"enabled": False},
        }
    real_window_portal = _real_window_portal_from_spec(spec, profile, ceiling_height=ceiling_height)
    if real_window_portal is not None:
        return real_window_portal
    rooms = spec.get("scene_room_bounds_m")
    living_room: Mapping[str, Any] | None = None
    if isinstance(rooms, list):
        for room in rooms:
            if isinstance(room, Mapping) and _is_living_room(room):
                living_room = room
                break
    if living_room is None:
        return {
            "enabled": False,
            "render_phase": "room_perspective_only",
            "purpose": "no_living_room_bounds",
            "glass_panels": [],
            "frame_panels": [],
            "backdrop_panels": [],
            "light": {"enabled": False},
        }
    bounds = living_room.get("bounds_m")
    if not isinstance(bounds, list) or len(bounds) < 4:
        return {
            "enabled": False,
            "render_phase": "room_perspective_only",
            "purpose": "invalid_living_room_bounds",
            "glass_panels": [],
            "frame_panels": [],
            "backdrop_panels": [],
            "light": {"enabled": False},
        }
    try:
        min_x, min_y, max_x, max_y = [float(value) for value in bounds[:4]]
    except (TypeError, ValueError):
        return {
            "enabled": False,
            "render_phase": "room_perspective_only",
            "purpose": "invalid_living_room_bounds",
            "glass_panels": [],
            "frame_panels": [],
            "backdrop_panels": [],
            "light": {"enabled": False},
        }
    if max_x <= min_x or max_y <= min_y:
        return {
            "enabled": False,
            "render_phase": "room_perspective_only",
            "purpose": "invalid_living_room_size",
            "glass_panels": [],
            "frame_panels": [],
            "backdrop_panels": [],
            "light": {"enabled": False},
        }
    side = _normalise_wall_side(profile.get("large_window_portal_side"), fallback="west")
    side_span = (max_x - min_x) if side in {"north", "south"} else (max_y - min_y)
    room_width = max_x - min_x
    room_depth = max_y - min_y
    width_m = min(max(1.4, float(profile.get("large_window_portal_width_m", 2.4))), max(1.0, side_span * 0.72))
    bottom_z = max(0.18, float(profile.get("large_window_portal_bottom_z_m", 0.56)))
    height_m = min(
        max(1.0, float(profile.get("large_window_portal_height_m", 1.75))),
        max(0.8, ceiling_height - bottom_z - 0.30),
    )
    thickness_m = max(0.008, float(profile.get("large_window_portal_thickness_m", 0.022)))
    frame_width = max(0.025, float(profile.get("large_window_portal_frame_width_m", 0.055)))
    inset_m = max(thickness_m / 2.0, float(profile.get("large_window_portal_inset_m", 0.045)))
    room_id = str(living_room.get("room_id") or "living")
    token = "".join(ch if ch.isalnum() or ch in {"-", "_"} else "_" for ch in room_id).strip("_") or "living"
    glass_material = str(profile.get("large_window_portal_glass_material") or "reference_photo_large_window_soft_glass")
    frame_material = str(profile.get("large_window_portal_frame_material") or "reference_photo_large_window_matte_black_frame")
    backdrop_material = str(profile.get("large_window_portal_backdrop_material") or "reference_photo_large_window_soft_exterior")
    glass = _panel_on_room_wall(
        room=living_room,
        side=side,
        center_offset_m=0.0,
        bottom_z=bottom_z,
        width_m=width_m,
        height_m=height_m,
        thickness_m=thickness_m,
        inset_m=inset_m,
        name=f"reference_photo_large_window_glass__{token}__{side}",
        material=glass_material,
        role="large_window_glass",
    )
    backdrop = _panel_on_room_wall(
        room=living_room,
        side=side,
        center_offset_m=0.0,
        bottom_z=bottom_z + frame_width,
        width_m=max(0.2, width_m - frame_width * 2.0),
        height_m=max(0.2, height_m - frame_width * 2.0),
        thickness_m=thickness_m * 0.5,
        inset_m=max(0.006, inset_m - 0.018),
        name=f"reference_photo_large_window_backdrop__{token}__{side}",
        material=backdrop_material,
        role="large_window_backdrop",
    )
    frame_specs = [
        ("bottom", 0.0, bottom_z - frame_width, width_m + frame_width * 2.0, frame_width),
        ("top", 0.0, bottom_z + height_m, width_m + frame_width * 2.0, frame_width),
        ("left", -(width_m / 2.0 + frame_width / 2.0), bottom_z - frame_width, frame_width, height_m + frame_width * 2.0),
        ("right", width_m / 2.0 + frame_width / 2.0, bottom_z - frame_width, frame_width, height_m + frame_width * 2.0),
    ]
    frame_panels: list[dict[str, Any]] = []
    for label, offset, frame_bottom_z, frame_width_m, frame_height_m in frame_specs:
        frame = _panel_on_room_wall(
            room=living_room,
            side=side,
            center_offset_m=offset,
            bottom_z=max(0.05, frame_bottom_z),
            width_m=frame_width_m,
            height_m=frame_height_m,
            thickness_m=thickness_m * 1.35,
            inset_m=inset_m + 0.004,
            name=f"reference_photo_large_window_frame__{token}__{side}__{label}",
            material=frame_material,
            role="large_window_frame",
        )
        if frame is not None:
            frame_panels.append(frame)
    visible_geometry = bool(profile.get("large_window_portal_visible_geometry", True))
    glass_panels = [glass] if visible_geometry and glass is not None else []
    backdrop_panels = [backdrop] if visible_geometry and backdrop is not None else []
    if not visible_geometry:
        frame_panels = []
    center_x = (min_x + max_x) / 2.0
    center_y = (min_y + max_y) / 2.0
    center_z = bottom_z + height_m / 2.0
    outside_offset = max(0.75, min(room_width, room_depth) * 0.24)
    if side == "west":
        light_location = [min_x - outside_offset, center_y, min(ceiling_height - 0.22, center_z + 0.18)]
    elif side == "east":
        light_location = [max_x + outside_offset, center_y, min(ceiling_height - 0.22, center_z + 0.18)]
    elif side == "south":
        light_location = [center_x, min_y - outside_offset, min(ceiling_height - 0.22, center_z + 0.18)]
    else:
        light_location = [center_x, max_y + outside_offset, min(ceiling_height - 0.22, center_z + 0.18)]
    light_target = [center_x, center_y, 0.82]
    return {
        "enabled": True,
        "render_phase": "room_perspective_only",
        "purpose": "add_soft_large_window_natural_light_without_visible_fake_window",
        "side": side,
        "visible_geometry": visible_geometry,
        "render_only": True,
        "export_to_usd": False,
        "physics_enabled": False,
        "glass_material": glass_material,
        "frame_material": frame_material,
        "backdrop_material": backdrop_material,
        "glass_color": _profile_rgb(profile, "large_window_portal_glass_color", [0.78, 0.88, 0.88, 0.36]),
        "frame_color": _profile_rgb(profile, "large_window_portal_frame_color", [0.028, 0.026, 0.022, 1.0]),
        "backdrop_color": _profile_rgb(profile, "large_window_portal_backdrop_color", [0.72, 0.82, 0.66, 1.0]),
        "backdrop_emission_strength": float(profile.get("large_window_portal_backdrop_emission_strength", 0.42)),
        "glass_panels": glass_panels,
        "frame_panels": frame_panels,
        "backdrop_panels": backdrop_panels,
        "light": {
            "enabled": True,
            "name": f"reference_photo_large_window_area_light__{token}__{side}",
            "location": [round(float(value), 4) for value in light_location],
            "target": [round(float(value), 4) for value in light_target],
            "energy": float(profile.get("large_window_portal_light_energy", 1300.0)),
            "size_m": float(profile.get("large_window_portal_light_size_m", 3.8)),
            "color": _profile_rgb(profile, "large_window_portal_light_color", [1.0, 0.95, 0.84]),
            "cast_shadow": bool(profile.get("large_window_portal_light_cast_shadow", True)),
        },
    }


def _real_window_priority_v10_42(window: Mapping[str, Any]) -> tuple[float, float]:
    room_text = f"{window.get('room_id', '')} {window.get('room_type', '')}".lower()
    style = str(window.get("window_style_v16_59") or "").lower()
    public_bonus = 3.0 if any(token in room_text for token in ("living", "balcony", "dining")) else 0.0
    style_bonus = 2.0 if "large" in style or "floor_to_ceiling" in style else 1.0 if "picture" in style else 0.0
    try:
        width = float(window.get("clear_width_m") or window.get("window_width_m") or 0.0)
    except (TypeError, ValueError):
        width = 0.0
    return public_bonus + style_bonus, width


def _room_by_id_v10_42(spec: Mapping[str, Any], room_id: str) -> Mapping[str, Any] | None:
    rooms = spec.get("scene_room_bounds_m")
    if not isinstance(rooms, list):
        return None
    for room in rooms:
        if isinstance(room, Mapping) and str(room.get("room_id") or "") == str(room_id):
            return room
    return None


def _window_segment_center_v10_42(window: Mapping[str, Any], room: Mapping[str, Any], side: str) -> tuple[float, float]:
    segment = window.get("opening_segment_xy_m")
    if isinstance(segment, list) and len(segment) >= 2 and all(isinstance(point, list) and len(point) >= 2 for point in segment[:2]):
        try:
            return (
                (float(segment[0][0]) + float(segment[1][0])) / 2.0,
                (float(segment[0][1]) + float(segment[1][1])) / 2.0,
            )
        except (TypeError, ValueError):
            pass
    bounds = room.get("bounds_m")
    min_x, min_y, max_x, max_y = [float(value) for value in bounds[:4]]
    if side == "west":
        return min_x, (min_y + max_y) / 2.0
    if side == "east":
        return max_x, (min_y + max_y) / 2.0
    if side == "south":
        return (min_x + max_x) / 2.0, min_y
    return (min_x + max_x) / 2.0, max_y


def _real_window_portal_from_spec(
    spec: Mapping[str, Any],
    profile: Mapping[str, Any],
    *,
    ceiling_height: float,
) -> dict[str, Any] | None:
    windows = spec.get("scene_windows_v16_59")
    if not isinstance(windows, list):
        return None
    candidates = [window for window in windows if isinstance(window, Mapping)]
    if not candidates:
        return None
    window = max(candidates, key=_real_window_priority_v10_42)
    room = _room_by_id_v10_42(spec, str(window.get("room_id") or ""))
    if room is None:
        return None
    bounds = room.get("bounds_m")
    if not isinstance(bounds, list) or len(bounds) < 4:
        return None
    try:
        min_x, min_y, max_x, max_y = [float(value) for value in bounds[:4]]
        width_m = max(0.6, float(window.get("clear_width_m") or window.get("window_width_m") or 1.2))
        sill = max(0.05, float(window.get("sill_height_m") or 0.25))
        head = min(ceiling_height - 0.08, max(sill + 0.45, float(window.get("head_height_m") or 2.4)))
    except (TypeError, ValueError):
        return None
    side = _normalise_wall_side(window.get("side"), fallback="west")
    center_x, center_y = _window_segment_center_v10_42(window, room, side)
    center_z = (sill + head) / 2.0
    primary_bounds = spec.get("bounds_xy_m")
    if not isinstance(primary_bounds, list) or len(primary_bounds) < 4:
        primary_bounds = [min_x, min_y, max_x, max_y]
    pmin_x, pmin_y, pmax_x, pmax_y = [float(value) for value in primary_bounds[:4]]
    target_x = (pmin_x + pmax_x) / 2.0
    target_y = (pmin_y + pmax_y) / 2.0
    outside_offset = max(0.85, width_m * 0.32)
    if side == "west":
        light_location = [center_x - outside_offset, center_y, min(ceiling_height - 0.22, center_z + 0.18)]
    elif side == "east":
        light_location = [center_x + outside_offset, center_y, min(ceiling_height - 0.22, center_z + 0.18)]
    elif side == "south":
        light_location = [center_x, center_y - outside_offset, min(ceiling_height - 0.22, center_z + 0.18)]
    else:
        light_location = [center_x, center_y + outside_offset, min(ceiling_height - 0.22, center_z + 0.18)]
    return {
        "enabled": True,
        "render_phase": "room_perspective_only",
        "purpose": "bind_soft_natural_light_to_generated_real_window",
        "source": "scene_windows_v16_59",
        "bound_window_id": str(window.get("window_id") or ""),
        "room_id": str(window.get("room_id") or ""),
        "room_type": str(window.get("room_type") or ""),
        "side": side,
        "window_style_v16_59": str(window.get("window_style_v16_59") or ""),
        "visible_geometry": False,
        "render_only": True,
        "export_to_usd": False,
        "physics_enabled": False,
        "width_m": round(width_m, 4),
        "bottom_z_m": round(sill, 4),
        "height_m": round(head - sill, 4),
        "glass_panels": [],
        "frame_panels": [],
        "backdrop_panels": [],
        "light": {
            "enabled": True,
            "name": f"reference_photo_real_window_area_light__{window.get('window_id') or 'window'}",
            "location": [round(float(value), 4) for value in light_location],
            "target": [round(target_x, 4), round(target_y, 4), 0.82],
            "energy": float(profile.get("large_window_portal_light_energy", 1300.0)),
            "size_m": float(profile.get("large_window_portal_light_size_m", 3.8)),
            "color": _profile_rgb(profile, "large_window_portal_light_color", [1.0, 0.95, 0.84]),
            "cast_shadow": bool(profile.get("large_window_portal_light_cast_shadow", True)),
        },
    }


def _ceiling_reveal_lines_from_spec(
    spec: Mapping[str, Any],
    profile: Mapping[str, Any],
    *,
    ceiling_height: float,
) -> dict[str, Any]:
    material = str(profile.get("ceiling_reveal_line_material") or "reference_photo_matte_black_ceiling_reveal")
    if not bool(profile.get("ceiling_reveal_lines_enabled", False)):
        return {"enabled": False, "render_phase": "room_perspective_only", "panels": []}
    rooms = spec.get("scene_room_bounds_m")
    living_room: Mapping[str, Any] | None = None
    if isinstance(rooms, list):
        for room in rooms:
            if isinstance(room, Mapping) and _is_living_room(room):
                living_room = room
                break
    bounds = living_room.get("bounds_m") if living_room is not None else spec.get("bounds_xy_m")
    if not isinstance(bounds, list) or len(bounds) < 4:
        return {"enabled": False, "render_phase": "room_perspective_only", "panels": []}
    try:
        min_x, min_y, max_x, max_y = [float(value) for value in bounds[:4]]
    except (TypeError, ValueError):
        return {"enabled": False, "render_phase": "room_perspective_only", "panels": []}
    if max_x <= min_x or max_y <= min_y:
        return {"enabled": False, "render_phase": "room_perspective_only", "panels": []}
    width = max(max_x - min_x, 0.2)
    depth = max(max_y - min_y, 0.2)
    line_width = max(0.006, float(profile.get("ceiling_reveal_line_width_m", 0.028)))
    line_depth = max(0.006, float(profile.get("ceiling_reveal_line_depth_m", 0.018)))
    z = ceiling_height - line_depth / 2.0 - 0.006
    room_id = str(living_room.get("room_id") if living_room is not None else spec.get("room_id") or "living")
    common = {
        "room_id": room_id,
        "render_only": True,
        "export_to_usd": False,
        "physics_enabled": False,
        "casts_shadow": False,
        "material": material,
    }
    panels = [
        {
            **common,
            "name": "reference_photo_ceiling_reveal__north",
            "side": "north",
            "location": [round((min_x + max_x) / 2.0, 4), round(max_y - line_width / 2.0, 4), round(z, 4)],
            "size_m": [round(width, 4), round(line_width, 4), round(line_depth, 4)],
        },
        {
            **common,
            "name": "reference_photo_ceiling_reveal__south",
            "side": "south",
            "location": [round((min_x + max_x) / 2.0, 4), round(min_y + line_width / 2.0, 4), round(z, 4)],
            "size_m": [round(width, 4), round(line_width, 4), round(line_depth, 4)],
        },
        {
            **common,
            "name": "reference_photo_ceiling_reveal__east",
            "side": "east",
            "location": [round(max_x - line_width / 2.0, 4), round((min_y + max_y) / 2.0, 4), round(z, 4)],
            "size_m": [round(line_width, 4), round(depth, 4), round(line_depth, 4)],
        },
        {
            **common,
            "name": "reference_photo_ceiling_reveal__west",
            "side": "west",
            "location": [round(min_x + line_width / 2.0, 4), round((min_y + max_y) / 2.0, 4), round(z, 4)],
            "size_m": [round(line_width, 4), round(depth, 4), round(line_depth, 4)],
        },
    ]
    return {
        "enabled": True,
        "render_phase": "room_perspective_only",
        "purpose": "add_thin_ceiling_wall_shadow_reveal_like_reference_photos",
        "render_only": True,
        "export_to_usd": False,
        "physics_enabled": False,
        "material": material,
        "base_color": _profile_rgb(profile, "ceiling_reveal_line_color", [0.025, 0.023, 0.020, 1.0]),
        "panels": panels,
    }


def _room_ceiling_panels_from_spec(
    spec: Mapping[str, Any],
    *,
    overhang_m: float,
    thickness_m: float,
    height_m: float,
    material: str,
) -> list[dict[str, Any]]:
    rooms = spec.get("scene_room_bounds_m")
    if not isinstance(rooms, list):
        return []
    panels: list[dict[str, Any]] = []
    for index, room in enumerate(rooms, start=1):
        if not isinstance(room, Mapping):
            continue
        bounds = room.get("bounds_m")
        if not isinstance(bounds, list) or len(bounds) < 4:
            continue
        try:
            min_x, min_y, max_x, max_y = [float(value) for value in bounds[:4]]
        except (TypeError, ValueError):
            continue
        if max_x <= min_x or max_y <= min_y:
            continue
        room_id = str(room.get("room_id") or f"room_{index:02d}")
        room_type = str(room.get("room_type") or "")
        panel_min_x = min_x - overhang_m
        panel_min_y = min_y - overhang_m
        panel_max_x = max_x + overhang_m
        panel_max_y = max_y + overhang_m
        width = max(panel_max_x - panel_min_x, 0.2)
        depth = max(panel_max_y - panel_min_y, 0.2)
        token = "".join(ch if ch.isalnum() or ch in {"-", "_"} else "_" for ch in room_id).strip("_") or f"room_{index:02d}"
        panels.append(
            {
                "name": f"reference_photo_render_only_ceiling__{token}",
                "room_id": room_id,
                "room_type": room_type,
                "bounds_xy_m": [round(panel_min_x, 4), round(panel_min_y, 4), round(panel_max_x, 4), round(panel_max_y, 4)],
                "location": [
                    round((panel_min_x + panel_max_x) / 2.0, 4),
                    round((panel_min_y + panel_max_y) / 2.0, 4),
                    round(height_m + thickness_m / 2.0, 4),
                ],
                "size_m": [round(width, 4), round(depth, 4), round(thickness_m, 4)],
                "material": material,
            }
        )
    return panels


def _ceiling_lights_from_panels(panels: Sequence[Mapping[str, Any]], ceiling_height: float) -> list[dict[str, Any]]:
    lights: list[dict[str, Any]] = []
    for index, panel in enumerate(panels, start=1):
        bounds = panel.get("bounds_xy_m")
        if not isinstance(bounds, list) or len(bounds) < 4:
            continue
        min_x, min_y, max_x, max_y = [float(value) for value in bounds[:4]]
        room_id = str(panel.get("room_id") or f"room_{index:02d}")
        room_type = str(panel.get("room_type") or "").lower()
        token = "".join(ch if ch.isalnum() or ch in {"-", "_"} else "_" for ch in room_id).strip("_") or f"room_{index:02d}"
        width = max(max_x - min_x, 0.2)
        depth = max(max_y - min_y, 0.2)
        is_pendant = any(token in room_type for token in ("dining", "kitchen"))
        radius = min(max(min(width, depth) * 0.055, 0.12), 0.28)
        lights.append(
            {
                "name": f"reference_photo_ceiling_light__{token}",
                "room_id": room_id,
                "room_type": str(panel.get("room_type") or ""),
                "kind": "small_pendant_ceiling_light" if is_pendant else "flush_mount_ceiling_light",
                "location": [
                    round((min_x + max_x) / 2.0, 4),
                    round((min_y + max_y) / 2.0, 4),
                    round(ceiling_height - (0.22 if is_pendant else 0.055), 4),
                ],
                "radius_m": round(radius, 4),
                "depth_m": 0.10 if is_pendant else 0.045,
                "emission_strength": 0.65 if is_pendant else 0.42,
                "area_energy": 18.0 if is_pendant else 10.0,
                "area_size_m": round(max(radius * 3.0, 0.35), 4),
            }
        )
    return lights


def _ceiling_edge_fascia_from_panels(
    panels: Sequence[Mapping[str, Any]],
    *,
    ceiling_height: float,
    bottom_z: float,
    thickness_m: float,
    material: str,
) -> list[dict[str, Any]]:
    fascia_panels: list[dict[str, Any]] = []
    height = max(ceiling_height - bottom_z, 0.08)
    center_z = bottom_z + height / 2.0
    for index, panel in enumerate(panels, start=1):
        bounds = panel.get("bounds_xy_m")
        if not isinstance(bounds, list) or len(bounds) < 4:
            continue
        min_x, min_y, max_x, max_y = [float(value) for value in bounds[:4]]
        width = max(max_x - min_x, 0.2)
        depth = max(max_y - min_y, 0.2)
        room_id = str(panel.get("room_id") or f"room_{index:02d}")
        token = "".join(ch if ch.isalnum() or ch in {"-", "_"} else "_" for ch in room_id).strip("_") or f"room_{index:02d}"
        fascia_panels.extend(
            [
                {
                    "name": f"reference_photo_ceiling_fascia__{token}__south",
                    "room_id": room_id,
                    "side": "south",
                    "location": [round((min_x + max_x) / 2.0, 4), round(min_y, 4), round(center_z, 4)],
                    "size_m": [round(width, 4), round(thickness_m, 4), round(height, 4)],
                    "material": material,
                },
                {
                    "name": f"reference_photo_ceiling_fascia__{token}__north",
                    "room_id": room_id,
                    "side": "north",
                    "location": [round((min_x + max_x) / 2.0, 4), round(max_y, 4), round(center_z, 4)],
                    "size_m": [round(width, 4), round(thickness_m, 4), round(height, 4)],
                    "material": material,
                },
                {
                    "name": f"reference_photo_ceiling_fascia__{token}__west",
                    "room_id": room_id,
                    "side": "west",
                    "location": [round(min_x, 4), round((min_y + max_y) / 2.0, 4), round(center_z, 4)],
                    "size_m": [round(thickness_m, 4), round(depth, 4), round(height, 4)],
                    "material": material,
                },
                {
                    "name": f"reference_photo_ceiling_fascia__{token}__east",
                    "room_id": room_id,
                    "side": "east",
                    "location": [round(max_x, 4), round((min_y + max_y) / 2.0, 4), round(center_z, 4)],
                    "size_m": [round(thickness_m, 4), round(depth, 4), round(height, 4)],
                    "material": material,
                },
            ]
        )
    return fascia_panels


def _upper_closure_panels_for_bounds(
    *,
    bounds_xy_m: Sequence[float],
    name_prefix: str,
    scope: str,
    bottom_z: float,
    top_z: float,
    thickness_m: float,
    padding_m: float,
    material: str,
    room_id: str = "",
) -> list[dict[str, Any]]:
    if len(bounds_xy_m) < 4:
        return []
    min_x, min_y, max_x, max_y = [float(value) for value in bounds_xy_m[:4]]
    if max_x <= min_x or max_y <= min_y or top_z <= bottom_z:
        return []
    min_x -= padding_m
    min_y -= padding_m
    max_x += padding_m
    max_y += padding_m
    width = max(max_x - min_x, 0.2)
    depth = max(max_y - min_y, 0.2)
    height = max(top_z - bottom_z, 0.04)
    center_z = bottom_z + height / 2.0
    common = {
        "scope": scope,
        "room_id": room_id,
        "render_only": True,
        "export_to_usd": False,
        "physics_enabled": False,
        "casts_shadow": False,
        "material": material,
    }
    return [
        {
            **common,
            "name": f"{name_prefix}__south",
            "side": "south",
            "location": [round((min_x + max_x) / 2.0, 4), round(min_y, 4), round(center_z, 4)],
            "size_m": [round(width, 4), round(thickness_m, 4), round(height, 4)],
        },
        {
            **common,
            "name": f"{name_prefix}__north",
            "side": "north",
            "location": [round((min_x + max_x) / 2.0, 4), round(max_y, 4), round(center_z, 4)],
            "size_m": [round(width, 4), round(thickness_m, 4), round(height, 4)],
        },
        {
            **common,
            "name": f"{name_prefix}__west",
            "side": "west",
            "location": [round(min_x, 4), round((min_y + max_y) / 2.0, 4), round(center_z, 4)],
            "size_m": [round(thickness_m, 4), round(depth, 4), round(height, 4)],
        },
        {
            **common,
            "name": f"{name_prefix}__east",
            "side": "east",
            "location": [round(max_x, 4), round((min_y + max_y) / 2.0, 4), round(center_z, 4)],
            "size_m": [round(thickness_m, 4), round(depth, 4), round(height, 4)],
        },
    ]


def _interior_shell_closure_panels_from_spec(
    spec: Mapping[str, Any],
    *,
    scene_bounds_xy_m: Sequence[float],
    bottom_z: float,
    top_z: float,
    thickness_m: float,
    scene_padding_m: float,
    room_padding_m: float,
    material: str,
) -> list[dict[str, Any]]:
    panels = _upper_closure_panels_for_bounds(
        bounds_xy_m=scene_bounds_xy_m,
        name_prefix="reference_photo_interior_shell_closure__scene",
        scope="scene_perimeter",
        bottom_z=bottom_z,
        top_z=top_z,
        thickness_m=thickness_m,
        padding_m=scene_padding_m,
        material=material,
    )
    rooms = spec.get("scene_room_bounds_m")
    if not isinstance(rooms, list):
        return panels
    for index, room in enumerate(rooms, start=1):
        if not isinstance(room, Mapping):
            continue
        bounds = room.get("bounds_m")
        if not isinstance(bounds, list) or len(bounds) < 4:
            continue
        room_id = str(room.get("room_id") or f"room_{index:02d}")
        token = "".join(ch if ch.isalnum() or ch in {"-", "_"} else "_" for ch in room_id).strip("_") or f"room_{index:02d}"
        panels.extend(
            _upper_closure_panels_for_bounds(
                bounds_xy_m=bounds,
                name_prefix=f"reference_photo_interior_shell_closure__{token}",
                scope="room_upper_boundary",
                bottom_z=bottom_z,
                top_z=top_z,
                thickness_m=thickness_m,
                padding_m=room_padding_m,
                material=material,
                room_id=room_id,
            )
        )
    return panels


def _set_camera_from_spec(bpy_module: Any, spec: Mapping[str, Any]) -> Any:
    from mathutils import Vector  # type: ignore

    bpy_module.ops.object.camera_add(location=tuple(spec["location"]))
    camera = bpy_module.context.object
    camera.name = str(spec["name"])
    direction = Vector(tuple(spec["look_at"])) - camera.location
    camera.rotation_euler = direction.to_track_quat("-Z", "Y").to_euler()
    camera.data.type = "PERSP"
    camera.data.lens = float(spec["lens_mm"])
    camera.data.sensor_width = float(spec["sensor_width_mm"])
    camera.data.shift_y = float(spec.get("camera_shift_y", 0.0))
    camera.data.shift_x = float(spec.get("camera_shift_x", 0.0))
    bpy_module.context.scene.camera = camera
    return camera


def _normalise_xy(vector: tuple[float, float], fallback: tuple[float, float]) -> tuple[float, float]:
    length = math.hypot(float(vector[0]), float(vector[1]))
    if length <= 1e-6:
        return fallback
    return float(vector[0]) / length, float(vector[1]) / length


def _profile_rgb(profile: Mapping[str, Any], key: str, fallback: Sequence[float]) -> list[float]:
    values = profile.get(key, fallback)
    if not isinstance(values, Sequence) or isinstance(values, (str, bytes)) or len(values) < 3:
        values = fallback
    return [round(float(values[0]), 4), round(float(values[1]), 4), round(float(values[2]), 4)]


def build_reference_photo_stage_plan(spec: Mapping[str, Any], config: Mapping[str, Any] | None = None) -> dict[str, Any]:
    cfg = build_cinematic_render_config(config)
    profile = cfg.get("reference_photo_profile", {}) if isinstance(cfg.get("reference_photo_profile"), Mapping) else {}
    if not profile.get("enabled", False):
        return {"enabled": False}
    room_bounds = spec.get("bounds_xy_m")
    if not isinstance(room_bounds, list) or len(room_bounds) < 4:
        room_bounds = [-2.0, -2.0, 2.0, 2.0]
    room_min_x, room_min_y, room_max_x, room_max_y = [float(value) for value in room_bounds[:4]]
    center_x = (room_min_x + room_max_x) / 2.0
    center_y = (room_min_y + room_max_y) / 2.0
    location = tuple(float(value) for value in spec.get("location", (center_x, room_min_y, 1.28))[:3])
    look_at = tuple(float(value) for value in spec.get("look_at", (center_x, center_y, 1.04))[:3])
    view_xy = _normalise_xy((look_at[0] - location[0], look_at[1] - location[1]), (0.0, -1.0))
    side_xy = (-view_xy[1], view_xy[0])
    angle_rad = math.atan2(view_xy[1], view_xy[0])
    ceiling_height = float(profile.get("ceiling_height_m", 3.0))
    track_count = max(1, int(profile.get("track_light_count", 2)))
    spacing = float(profile.get("track_light_spacing_m", 1.35))
    track_length = float(profile.get("track_light_length_m", 3.8))
    track_width = float(profile.get("track_light_width_m", 0.045))
    ceiling_bounds_source = str(profile.get("ceiling_bounds_source") or "room_bounds_xy_m")
    ceiling_bounds = spec.get("global_bounds_xy_m") if ceiling_bounds_source == "scene_bounds_xy_m" else None
    if not isinstance(ceiling_bounds, list) or len(ceiling_bounds) < 4:
        ceiling_bounds_source = "room_bounds_xy_m"
        ceiling_bounds = room_bounds
    ceiling_min_x, ceiling_min_y, ceiling_max_x, ceiling_max_y = [float(value) for value in ceiling_bounds[:4]]
    scene_shell_bounds_xy_m = [ceiling_min_x, ceiling_min_y, ceiling_max_x, ceiling_max_y]
    ceiling_overhang = max(0.0, float(profile.get("ceiling_overhang_m", 0.06)))
    ceiling_min_x -= ceiling_overhang
    ceiling_min_y -= ceiling_overhang
    ceiling_max_x += ceiling_overhang
    ceiling_max_y += ceiling_overhang
    ceiling_width = max(ceiling_max_x - ceiling_min_x, 0.2)
    ceiling_depth = max(ceiling_max_y - ceiling_min_y, 0.2)
    ceiling_thickness = max(0.012, float(profile.get("ceiling_thickness_m", 0.04)))
    ceiling_material = str(profile.get("ceiling_material") or "reference_photo_warm_white_ceiling")
    ceiling_color_values = profile.get("ceiling_base_color", [0.84, 0.79, 0.70, 1.0])
    if not isinstance(ceiling_color_values, Sequence) or len(ceiling_color_values) < 4:
        ceiling_color_values = [0.84, 0.79, 0.70, 1.0]
    ceiling_base_color = tuple(float(value) for value in ceiling_color_values[:4])
    ceiling_roughness = min(1.0, max(0.0, float(profile.get("ceiling_roughness", 0.64))))
    ceiling_emission_strength = max(0.0, float(profile.get("ceiling_emission_strength", 0.0)))
    room_ceiling_panels = _room_ceiling_panels_from_spec(
        spec,
        overhang_m=ceiling_overhang,
        thickness_m=ceiling_thickness,
        height_m=ceiling_height,
        material=ceiling_material,
    )
    ceiling_panels: list[dict[str, Any]] = []
    ceiling_footprint_source = ceiling_bounds_source
    ceiling_object_strategy = "full_home_global_slab" if ceiling_bounds_source == "scene_bounds_xy_m" else "single_bounds_panel"
    ceiling_object_name = (
        "reference_photo_full_home_ceiling_slab"
        if ceiling_object_strategy == "full_home_global_slab"
        else "reference_photo_render_only_ceiling"
    )
    ceiling_lights = _ceiling_lights_from_panels(room_ceiling_panels, ceiling_height)
    fascia_bottom_z = max(0.1, ceiling_height - 0.32)
    ceiling_fascia_panels: list[dict[str, Any]] = []
    shell_closure_enabled = bool(profile.get("interior_shell_closure_enabled", False))
    shell_closure_bottom_z = min(
        ceiling_height - 0.06,
        max(0.1, float(profile.get("interior_shell_closure_bottom_z_m", 2.48))),
    )
    shell_closure_thickness = max(0.02, float(profile.get("interior_shell_closure_thickness_m", 0.06)))
    shell_closure_scene_padding = max(0.0, float(profile.get("interior_shell_closure_scene_padding_m", 0.06)))
    shell_closure_room_padding = max(0.0, float(profile.get("interior_shell_closure_room_padding_m", 0.02)))
    shell_closure_material = str(profile.get("interior_shell_closure_material") or "reference_photo_warm_upper_closure")
    shell_closure_color_values = profile.get("interior_shell_closure_base_color", ceiling_base_color)
    if not isinstance(shell_closure_color_values, Sequence) or len(shell_closure_color_values) < 4:
        shell_closure_color_values = ceiling_base_color
    shell_closure_base_color = tuple(float(value) for value in shell_closure_color_values[:4])
    shell_closure_roughness = min(1.0, max(0.0, float(profile.get("interior_shell_closure_roughness", 0.66))))
    shell_closure_emission_strength = max(0.0, float(profile.get("interior_shell_closure_emission_strength", 0.0)))
    shell_closure_panels = (
        _interior_shell_closure_panels_from_spec(
            spec,
            scene_bounds_xy_m=scene_shell_bounds_xy_m,
            bottom_z=shell_closure_bottom_z,
            top_z=ceiling_height,
            thickness_m=shell_closure_thickness,
            scene_padding_m=shell_closure_scene_padding,
            room_padding_m=shell_closure_room_padding,
            material=shell_closure_material,
        )
        if shell_closure_enabled
        else []
    )
    bedroom_wallpaper_enabled = bool(profile.get("bedroom_wallpaper_enabled", False))
    bedroom_wallpaper_material = str(profile.get("bedroom_wallpaper_material") or "reference_photo_bedroom_linen_wallpaper")
    bedroom_wallpaper_mode = str(profile.get("bedroom_wallpaper_mode") or "headboard_accent_wall")
    bedroom_wallpaper_color_values = profile.get("bedroom_wallpaper_base_color", [0.70, 0.72, 0.70, 1.0])
    if not isinstance(bedroom_wallpaper_color_values, Sequence) or len(bedroom_wallpaper_color_values) < 4:
        bedroom_wallpaper_color_values = [0.70, 0.72, 0.70, 1.0]
    bedroom_wallpaper_stripe_values = profile.get("bedroom_wallpaper_stripe_color", [0.56, 0.61, 0.61, 1.0])
    if not isinstance(bedroom_wallpaper_stripe_values, Sequence) or len(bedroom_wallpaper_stripe_values) < 4:
        bedroom_wallpaper_stripe_values = [0.56, 0.61, 0.61, 1.0]
    bedroom_wallpaper_roughness = min(1.0, max(0.0, float(profile.get("bedroom_wallpaper_roughness", 0.74))))
    bedroom_wallpaper_panels = (
        _bedroom_wallpaper_panels_from_spec(spec, profile, ceiling_height=ceiling_height)
        if bedroom_wallpaper_enabled and bedroom_wallpaper_mode == "headboard_accent_wall"
        else []
    )
    living_wall_styling = _living_wall_styling_from_spec(spec, profile)
    large_window_portal = _large_window_portal_from_spec(spec, profile, ceiling_height=ceiling_height)
    ceiling_reveal_lines = _ceiling_reveal_lines_from_spec(spec, profile, ceiling_height=ceiling_height)
    offsets = [0.0] if track_count == 1 else [(index - (track_count - 1) / 2.0) * spacing for index in range(track_count)]
    track_center_x = (location[0] + look_at[0]) / 2.0
    track_center_y = (location[1] + look_at[1]) / 2.0
    track_lights = []
    for index, offset in enumerate(offsets, start=1):
        track_lights.append(
            {
                "name": f"reference_photo_black_track_{index:02d}",
                "kind": "black_recessed_linear_track",
                "location": [
                    round(track_center_x + side_xy[0] * offset, 4),
                    round(track_center_y + side_xy[1] * offset, 4),
                    round(ceiling_height - 0.018, 4),
                ],
                "length_m": round(track_length, 4),
                "width_m": round(track_width, 4),
                "angle_rad": round(angle_rad, 6),
            }
        )
    window_key_location = [
        round(room_min_x - max(0.65, (room_max_x - room_min_x) * 0.20), 4),
        round(center_y - (room_max_y - room_min_y) * 0.20, 4),
        round(2.05, 4),
    ]
    exterior_sun_location = [
        round(ceiling_min_x - max(1.20, ceiling_width * 0.12), 4),
        round(center_y - (room_max_y - room_min_y) * 0.36, 4),
        round(min(ceiling_height - 0.22, 2.55), 4),
    ]
    exterior_sun_target = [
        round(center_x - (room_max_x - room_min_x) * 0.10, 4),
        round(center_y + (room_max_y - room_min_y) * 0.04, 4),
        round(0.82, 4),
    ]
    window_grazing_enabled = bool(profile.get("window_grazing_light_enabled", False))
    window_grazing_light = {
        "enabled": window_grazing_enabled,
        "name": "reference_photo_window_grazing_light",
        "purpose": "add_directional_soft_natural_light_across_living_room",
        "placement": "outside_room_bounds_low_angle",
        "location": [
            round(room_min_x - max(0.75, (room_max_x - room_min_x) * 0.34), 4),
            round(center_y - (room_max_y - room_min_y) * 0.44, 4),
            round(min(ceiling_height - 0.35, 2.30), 4),
        ],
        "target": [
            round(center_x + (room_max_x - room_min_x) * 0.18, 4),
            round(center_y + (room_max_y - room_min_y) * 0.12, 4),
            round(0.58, 4),
        ],
        "energy": float(profile.get("window_grazing_light_energy", 620.0)),
        "size_m": float(profile.get("window_grazing_light_size_m", 3.6)),
        "color": _profile_rgb(profile, "window_grazing_light_color", [1.0, 0.95, 0.84]),
        "cast_shadow": bool(profile.get("window_grazing_light_cast_shadow", True)),
    }
    enclosure_bottom_z = min(
        ceiling_height - 0.12,
        max(0.10, float(profile.get("upper_background_enclosure_bottom_z_m", 2.35))),
    )
    enclosure_top_z = ceiling_height
    enclosure_height = max(enclosure_top_z - enclosure_bottom_z, 0.08)
    enclosure_thickness = max(0.02, float(profile.get("upper_background_enclosure_thickness_m", 0.08)))
    enclosure_material = str(profile.get("upper_background_enclosure_material") or "reference_photo_warm_upper_enclosure")
    enclosure_enabled = bool(profile.get("upper_background_enclosure_enabled", False))
    enclosure_panels = [
        {
            "name": "reference_photo_upper_enclosure_south",
            "side": "south",
            "location": [
                round((ceiling_min_x + ceiling_max_x) / 2.0, 4),
                round(ceiling_min_y, 4),
                round((enclosure_bottom_z + enclosure_top_z) / 2.0, 4),
            ],
            "size_m": [round(ceiling_width, 4), round(enclosure_thickness, 4), round(enclosure_height, 4)],
            "material": enclosure_material,
        },
        {
            "name": "reference_photo_upper_enclosure_north",
            "side": "north",
            "location": [
                round((ceiling_min_x + ceiling_max_x) / 2.0, 4),
                round(ceiling_max_y, 4),
                round((enclosure_bottom_z + enclosure_top_z) / 2.0, 4),
            ],
            "size_m": [round(ceiling_width, 4), round(enclosure_thickness, 4), round(enclosure_height, 4)],
            "material": enclosure_material,
        },
        {
            "name": "reference_photo_upper_enclosure_west",
            "side": "west",
            "location": [
                round(ceiling_min_x, 4),
                round((ceiling_min_y + ceiling_max_y) / 2.0, 4),
                round((enclosure_bottom_z + enclosure_top_z) / 2.0, 4),
            ],
            "size_m": [round(enclosure_thickness, 4), round(ceiling_depth, 4), round(enclosure_height, 4)],
            "material": enclosure_material,
        },
        {
            "name": "reference_photo_upper_enclosure_east",
            "side": "east",
            "location": [
                round(ceiling_max_x, 4),
                round((ceiling_min_y + ceiling_max_y) / 2.0, 4),
                round((enclosure_bottom_z + enclosure_top_z) / 2.0, 4),
            ],
            "size_m": [round(enclosure_thickness, 4), round(ceiling_depth, 4), round(enclosure_height, 4)],
            "material": enclosure_material,
        },
    ] if enclosure_enabled else []
    corners_xy = [
        (ceiling_min_x, ceiling_min_y),
        (ceiling_min_x, ceiling_max_y),
        (ceiling_max_x, ceiling_min_y),
        (ceiling_max_x, ceiling_max_y),
    ]
    view_projections = [corner[0] * view_xy[0] + corner[1] * view_xy[1] for corner in corners_xy]
    side_projections = [corner[0] * side_xy[0] + corner[1] * side_xy[1] for corner in corners_xy]
    side_min = min(side_projections)
    side_max = max(side_projections)
    background_projection = max(view_projections) + max(0.35, max(ceiling_width, ceiling_depth) * 0.04)
    background_side_center = (side_min + side_max) / 2.0
    background_width = max(side_max - side_min + 0.65, 1.0)
    background_bottom_z = max(0.0, float(profile.get("camera_facing_background_wall_bottom_z_m", 0.0)))
    background_top_z = ceiling_height
    background_height = max(background_top_z - background_bottom_z, 0.08)
    background_thickness = max(0.02, float(profile.get("camera_facing_background_wall_thickness_m", 0.06)))
    background_location_xy = (
        view_xy[0] * background_projection + side_xy[0] * background_side_center,
        view_xy[1] * background_projection + side_xy[1] * background_side_center,
    )
    background_material = str(profile.get("camera_facing_background_wall_material") or "reference_photo_warm_background_wall")
    background_enabled = bool(profile.get("camera_facing_background_wall_enabled", False))
    camera_facing_background_wall = {
        "enabled": background_enabled,
        "render_phase": "room_perspective_only",
        "purpose": "cover_camera_visible_high_background" if background_enabled else "disabled_to_avoid_fake_camera_billboard",
        "name": "reference_photo_camera_facing_background_wall",
        "location": [
            round(background_location_xy[0], 4),
            round(background_location_xy[1], 4),
            round((background_bottom_z + background_top_z) / 2.0, 4),
        ],
        "width_m": round(background_width, 4) if background_enabled else 0.0,
        "height_m": round(background_height, 4),
        "thickness_m": round(background_thickness, 4),
        "bottom_z_m": round(background_bottom_z, 4),
        "top_z_m": round(background_top_z, 4),
        "angle_rad": round(math.atan2(side_xy[1], side_xy[0]), 6),
        "material": background_material,
        "casts_shadow": bool(profile.get("camera_facing_background_wall_cast_shadow", False)),
    }
    return {
        "enabled": True,
        "profile": str(profile.get("name") or "reference_photo_living_v10"),
        "style_target": str(profile.get("style_target") or ""),
        "ceiling": {
            "render_phase": "room_perspective_only",
            "bounds_source": ceiling_bounds_source,
            "footprint_source": ceiling_footprint_source,
            "object_strategy": ceiling_object_strategy,
            "object_name": ceiling_object_name,
            "visible_underside": True,
            "height_m": ceiling_height,
            "thickness_m": ceiling_thickness,
            "bounds_xy_m": [round(ceiling_min_x, 4), round(ceiling_min_y, 4), round(ceiling_max_x, 4), round(ceiling_max_y, 4)],
            "material": ceiling_material,
            "base_color": [round(value, 4) for value in ceiling_base_color],
            "roughness": round(ceiling_roughness, 4),
            "emission_strength": round(ceiling_emission_strength, 4),
            "panels": ceiling_panels,
        },
        "ceiling_lights": ceiling_lights,
        "ceiling_edge_fascia": {
            "enabled": bool(ceiling_fascia_panels),
            "render_phase": "room_perspective_only",
            "purpose": "close_visible_roof_sides_for_room_perspective"
            if ceiling_fascia_panels
            else "disabled_by_continuous_full_home_ceiling_slab",
            "bottom_z_m": round(fascia_bottom_z, 4),
            "top_z_m": round(ceiling_height, 4),
            "thickness_m": 0.055,
            "material": ceiling_material,
            "panels": ceiling_fascia_panels,
        },
        "ceiling_reveal_lines": ceiling_reveal_lines,
        "interior_shell_closure": {
            "enabled": bool(shell_closure_panels),
            "render_phase": "room_perspective_only",
            "purpose": "close_preview_only_upper_wall_and_doorway_gaps",
            "render_only": True,
            "export_to_usd": False,
            "physics_enabled": False,
            "bottom_z_m": round(shell_closure_bottom_z, 4),
            "top_z_m": round(ceiling_height, 4),
            "thickness_m": round(shell_closure_thickness, 4),
            "material": shell_closure_material,
            "base_color": [round(value, 4) for value in shell_closure_base_color],
            "roughness": round(shell_closure_roughness, 4),
            "emission_strength": round(shell_closure_emission_strength, 4),
            "panels": shell_closure_panels,
        },
        "bedroom_wallpaper": {
            "enabled": bool(bedroom_wallpaper_panels),
            "render_phase": "room_perspective_only",
            "purpose": "add_render_only_headboard_accent_wallpaper_to_bedrooms",
            "mode": bedroom_wallpaper_mode,
            "render_only": True,
            "export_to_usd": False,
            "physics_enabled": False,
            "material": bedroom_wallpaper_material,
            "base_color": [round(float(value), 4) for value in bedroom_wallpaper_color_values[:4]],
            "stripe_color": [round(float(value), 4) for value in bedroom_wallpaper_stripe_values[:4]],
            "roughness": round(bedroom_wallpaper_roughness, 4),
            "bump_strength": round(max(0.0, float(profile.get("bedroom_wallpaper_bump_strength", 0.010))), 4),
            "wave_scale": round(max(0.1, float(profile.get("bedroom_wallpaper_wave_scale", 7.0))), 4),
            "panels": bedroom_wallpaper_panels,
        },
        "living_wall_styling": living_wall_styling,
        "large_window_portal": large_window_portal,
        "upper_background_enclosure": {
            "enabled": enclosure_enabled,
            "render_phase": "room_perspective_only",
            "purpose": "hide_world_background_above_room_walls" if enclosure_enabled else "disabled_to_avoid_fake_background_planes",
            "bounds_source": ceiling_bounds_source,
            "bottom_z_m": round(enclosure_bottom_z, 4),
            "top_z_m": round(enclosure_top_z, 4),
            "thickness_m": round(enclosure_thickness, 4),
            "material": enclosure_material,
            "casts_shadow": bool(profile.get("upper_background_enclosure_cast_shadow", False)),
            "panels": enclosure_panels,
        },
        "camera_facing_background_wall": camera_facing_background_wall,
        "track_lights": track_lights,
        "window_key_light": {
            "enabled": True,
            "name": "reference_photo_window_sun_key",
            "location": window_key_location,
            "target": [round(center_x, 4), round(center_y, 4), 0.72],
            "energy": float(profile.get("window_key_light_energy", 1150.0)),
            "size_m": float(profile.get("window_key_light_size_m", 3.2)),
            "color": _profile_rgb(profile, "window_key_light_color", [1.0, 0.94, 0.82]),
            "cast_shadow": bool(profile.get("window_key_cast_shadow", True)),
        },
        "window_grazing_light": window_grazing_light,
        "exterior_sun_area_light": {
            "enabled": bool(profile.get("exterior_sun_area_enabled", True)),
            "name": "reference_photo_exterior_sun_area",
            "purpose": "simulate_natural_light_through_window_or_opening",
            "placement": "outside_room_bounds",
            "location": exterior_sun_location,
            "target": exterior_sun_target,
            "energy": float(profile.get("exterior_sun_area_energy", 700.0)),
            "size_m": float(profile.get("exterior_sun_area_size_m", 1.9)),
            "color": _profile_rgb(profile, "exterior_sun_area_color", [1.0, 0.94, 0.82]),
            "cast_shadow": bool(profile.get("exterior_sun_area_cast_shadow", True)),
        },
        "sun_patch": {
            "enabled": bool(profile.get("sun_patch_enabled", True)),
            "name": "reference_photo_directional_sun_patch",
            "sun_energy": float(profile.get("sun_patch_energy", 2.8)),
            "angle_rad": float(profile.get("sun_patch_angle_rad", 0.055)),
            "target": [round(center_x, 4), round(center_y, 4), 0.18],
            "color": _profile_rgb(profile, "sun_patch_color", [1.0, 0.93, 0.80]),
            "cast_shadow": bool(profile.get("sun_patch_cast_shadow", True)),
        },
    }


def _make_principled_material(
    bpy_module: Any,
    name: str,
    color: tuple[float, float, float, float],
    roughness: float,
) -> Any:
    material = bpy_module.data.materials.get(name) or bpy_module.data.materials.new(name)
    material.use_nodes = True
    material.diffuse_color = color
    _set_principled_inputs(material, color, roughness)
    return material


def _make_bedroom_wallpaper_material(bpy_module: Any, wallpaper: Mapping[str, Any]) -> Any:
    base_values = wallpaper.get("base_color", [0.70, 0.72, 0.70, 1.0])
    if not isinstance(base_values, Sequence) or len(base_values) < 4:
        base_values = [0.70, 0.72, 0.70, 1.0]
    stripe_values = wallpaper.get("stripe_color", [0.56, 0.61, 0.61, 1.0])
    if not isinstance(stripe_values, Sequence) or len(stripe_values) < 4:
        stripe_values = [0.56, 0.61, 0.61, 1.0]
    base_color = tuple(float(value) for value in base_values[:4])
    stripe_color = tuple(float(value) for value in stripe_values[:4])
    material = _make_principled_material(
        bpy_module,
        str(wallpaper.get("material") or "reference_photo_bedroom_linen_wallpaper"),
        base_color,
        min(1.0, max(0.0, float(wallpaper.get("roughness", 0.74)))),
    )
    material.diffuse_color = base_color
    if _material_has_image_texture(material):
        return material
    try:
        nodes = getattr(material.node_tree, "nodes", [])
        links = getattr(material.node_tree, "links", None)
        bsdf = nodes.get("Principled BSDF") if hasattr(nodes, "get") else None
        if bsdf is None or links is None:
            return material
        wave = nodes.new(type="ShaderNodeTexWave")
        wave.label = "render_only_wallpaper_subtle_vertical_linen"
        if "Scale" in wave.inputs:
            wave.inputs["Scale"].default_value = max(0.1, float(wallpaper.get("wave_scale", 7.0)))
        if "Distortion" in wave.inputs:
            wave.inputs["Distortion"].default_value = 8.0
        ramp = _add_color_ramp_node(nodes, stripe_color, base_color, low_pos=0.36, high_pos=1.0)
        if "Fac" in wave.outputs:
            links.new(wave.outputs["Fac"], ramp.inputs["Fac"])
        elif "Color" in wave.outputs:
            links.new(wave.outputs["Color"], ramp.inputs["Fac"])
        links.new(ramp.outputs["Color"], bsdf.inputs["Base Color"])
        bump_strength = max(0.0, float(wallpaper.get("bump_strength", 0.010)))
        if bump_strength > 0.0 and "Normal" in bsdf.inputs:
            bump = nodes.new(type="ShaderNodeBump")
            _set_socket_default(bump.inputs["Strength"], bump_strength)
            _set_socket_default(bump.inputs["Distance"], 0.025)
            if "Fac" in wave.outputs:
                links.new(wave.outputs["Fac"], bump.inputs["Height"])
            links.new(bump.outputs["Normal"], bsdf.inputs["Normal"])
    except Exception:
        return material
    return material


def _set_object_shadow_visibility(obj: Any, enabled: bool) -> None:
    try:
        obj.visible_shadow = bool(enabled)
    except Exception:
        pass


def _color_tuple(values: Any, fallback: tuple[float, float, float, float]) -> tuple[float, float, float, float]:
    if not isinstance(values, Sequence) or isinstance(values, (str, bytes)) or len(values) < 3:
        return fallback
    alpha = float(values[3]) if len(values) >= 4 else fallback[3]
    return (float(values[0]), float(values[1]), float(values[2]), alpha)


def _add_render_only_cube_panel(
    bpy_module: Any,
    panel: Mapping[str, Any],
    material: Any,
    added_objects: list[str],
) -> None:
    bpy_module.ops.mesh.primitive_cube_add(size=1.0, location=tuple(float(value) for value in panel["location"]))
    obj = bpy_module.context.object
    obj.name = str(panel["name"])
    size_x, size_y, size_z = [max(0.01, float(value)) for value in panel["size_m"]]
    obj.scale = (size_x / 2.0, size_y / 2.0, size_z / 2.0)
    if "angle_rad" in panel:
        obj.rotation_euler[2] = float(panel.get("angle_rad", 0.0))
    obj.data.materials.append(material)
    _set_object_shadow_visibility(obj, bool(panel.get("casts_shadow", False)))
    obj["rhg_render_only"] = bool(panel.get("render_only", True))
    obj["rhg_export_to_usd"] = bool(panel.get("export_to_usd", False))
    obj["rhg_physics_enabled"] = bool(panel.get("physics_enabled", False))
    added_objects.append(str(obj.name))


def apply_reference_photo_stage(
    bpy_module: Any,
    spec: Mapping[str, Any],
    config: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    plan = build_reference_photo_stage_plan(spec, config)
    if not plan.get("enabled"):
        return {"applied": False, "plan": plan, "added_objects": [], "added_lights": []}
    from mathutils import Vector  # type: ignore

    added_objects: list[str] = []
    added_lights: list[str] = []
    ceiling = plan["ceiling"]
    min_x, min_y, max_x, max_y = [float(value) for value in ceiling["bounds_xy_m"]]
    width = max(max_x - min_x, 0.2)
    depth = max(max_y - min_y, 0.2)
    ceiling_thickness = max(0.012, float(ceiling.get("thickness_m", 0.04)))
    ceiling_base_color_values = ceiling.get("base_color", [0.84, 0.79, 0.70, 1.0])
    if not isinstance(ceiling_base_color_values, Sequence) or len(ceiling_base_color_values) < 4:
        ceiling_base_color_values = [0.84, 0.79, 0.70, 1.0]
    ceiling_base_color = tuple(float(value) for value in ceiling_base_color_values[:4])
    ceiling_roughness = min(1.0, max(0.0, float(ceiling.get("roughness", 0.64))))
    ceiling_emission_strength = max(0.0, float(ceiling.get("emission_strength", 0.0)))
    ceiling_material = _make_principled_material(
        bpy_module,
        str(ceiling["material"]),
        ceiling_base_color,
        ceiling_roughness,
    )
    _set_principled_emission_inputs(ceiling_material, ceiling_base_color, ceiling_emission_strength)
    ceiling_panels = ceiling.get("panels") if isinstance(ceiling.get("panels"), list) else []
    if ceiling_panels:
        for panel in ceiling_panels:
            if not isinstance(panel, Mapping):
                continue
            bpy_module.ops.mesh.primitive_cube_add(size=1.0, location=tuple(float(value) for value in panel["location"]))
            ceiling_obj = bpy_module.context.object
            ceiling_obj.name = str(panel["name"])
            size_x, size_y, size_z = [max(0.01, float(value)) for value in panel["size_m"]]
            ceiling_obj.scale = (size_x / 2.0, size_y / 2.0, size_z / 2.0)
            ceiling_obj.data.materials.append(ceiling_material)
            added_objects.append(str(ceiling_obj.name))
    else:
        bpy_module.ops.mesh.primitive_cube_add(
            size=1.0,
            location=((min_x + max_x) / 2.0, (min_y + max_y) / 2.0, float(ceiling["height_m"]) + ceiling_thickness / 2.0),
        )
        ceiling_obj = bpy_module.context.object
        ceiling_obj.name = str(ceiling.get("object_name") or "reference_photo_render_only_ceiling")
        ceiling_obj.scale = (width / 2.0, depth / 2.0, ceiling_thickness / 2.0)
        ceiling_obj.data.materials.append(ceiling_material)
        added_objects.append(str(ceiling_obj.name))

    fascia = plan.get("ceiling_edge_fascia", {})
    if isinstance(fascia, Mapping) and fascia.get("enabled", False):
        for fascia_panel in fascia.get("panels", []):
            if not isinstance(fascia_panel, Mapping):
                continue
            bpy_module.ops.mesh.primitive_cube_add(size=1.0, location=tuple(float(value) for value in fascia_panel["location"]))
            fascia_obj = bpy_module.context.object
            fascia_obj.name = str(fascia_panel["name"])
            size_x, size_y, size_z = [max(0.01, float(value)) for value in fascia_panel["size_m"]]
            fascia_obj.scale = (size_x / 2.0, size_y / 2.0, size_z / 2.0)
            fascia_obj.data.materials.append(ceiling_material)
            added_objects.append(str(fascia_obj.name))

    reveal = plan.get("ceiling_reveal_lines", {})
    if isinstance(reveal, Mapping) and reveal.get("enabled", False):
        reveal_material = _make_principled_material(
            bpy_module,
            str(reveal.get("material") or "reference_photo_matte_black_ceiling_reveal"),
            _color_tuple(reveal.get("base_color"), (0.025, 0.023, 0.020, 1.0)),
            0.54,
        )
        for reveal_panel in reveal.get("panels", []):
            if isinstance(reveal_panel, Mapping):
                _add_render_only_cube_panel(bpy_module, reveal_panel, reveal_material, added_objects)

    shell_closure = plan.get("interior_shell_closure", {})
    if isinstance(shell_closure, Mapping) and shell_closure.get("enabled", False):
        closure_color_values = shell_closure.get("base_color", [0.84, 0.78, 0.68, 1.0])
        if not isinstance(closure_color_values, Sequence) or len(closure_color_values) < 4:
            closure_color_values = [0.84, 0.78, 0.68, 1.0]
        closure_base_color = tuple(float(value) for value in closure_color_values[:4])
        closure_roughness = min(1.0, max(0.0, float(shell_closure.get("roughness", 0.66))))
        closure_emission_strength = max(0.0, float(shell_closure.get("emission_strength", 0.0)))
        closure_material = _make_principled_material(
            bpy_module,
            str(shell_closure["material"]),
            closure_base_color,
            closure_roughness,
        )
        _set_principled_emission_inputs(closure_material, closure_base_color, closure_emission_strength)
        for closure_panel in shell_closure.get("panels", []):
            if not isinstance(closure_panel, Mapping):
                continue
            bpy_module.ops.mesh.primitive_cube_add(size=1.0, location=tuple(float(value) for value in closure_panel["location"]))
            closure_obj = bpy_module.context.object
            closure_obj.name = str(closure_panel["name"])
            size_x, size_y, size_z = [max(0.01, float(value)) for value in closure_panel["size_m"]]
            closure_obj.scale = (size_x / 2.0, size_y / 2.0, size_z / 2.0)
            closure_obj.data.materials.append(closure_material)
            _set_object_shadow_visibility(closure_obj, bool(closure_panel.get("casts_shadow", False)))
            closure_obj["rhg_render_only"] = bool(closure_panel.get("render_only", True))
            closure_obj["rhg_export_to_usd"] = bool(closure_panel.get("export_to_usd", False))
            closure_obj["rhg_physics_enabled"] = bool(closure_panel.get("physics_enabled", False))
            added_objects.append(str(closure_obj.name))

    wallpaper = plan.get("bedroom_wallpaper", {})
    if isinstance(wallpaper, Mapping) and wallpaper.get("enabled", False):
        wallpaper_material = _make_bedroom_wallpaper_material(bpy_module, wallpaper)
        for wallpaper_panel in wallpaper.get("panels", []):
            if not isinstance(wallpaper_panel, Mapping):
                continue
            bpy_module.ops.mesh.primitive_cube_add(size=1.0, location=tuple(float(value) for value in wallpaper_panel["location"]))
            wallpaper_obj = bpy_module.context.object
            wallpaper_obj.name = str(wallpaper_panel["name"])
            size_x, size_y, size_z = [max(0.01, float(value)) for value in wallpaper_panel["size_m"]]
            wallpaper_obj.scale = (size_x / 2.0, size_y / 2.0, size_z / 2.0)
            wallpaper_obj.data.materials.append(wallpaper_material)
            _set_object_shadow_visibility(wallpaper_obj, bool(wallpaper_panel.get("casts_shadow", False)))
            wallpaper_obj["rhg_render_only"] = bool(wallpaper_panel.get("render_only", True))
            wallpaper_obj["rhg_export_to_usd"] = bool(wallpaper_panel.get("export_to_usd", False))
            wallpaper_obj["rhg_physics_enabled"] = bool(wallpaper_panel.get("physics_enabled", False))
            added_objects.append(str(wallpaper_obj.name))

    living_wall = plan.get("living_wall_styling", {})
    if isinstance(living_wall, Mapping) and living_wall.get("enabled", False):
        frame_material = _make_principled_material(
            bpy_module,
            str(living_wall.get("frame_material") or "reference_photo_living_wall_art_frame"),
            _color_tuple(living_wall.get("frame_color"), (0.08, 0.07, 0.06, 1.0)),
            0.38,
        )
        art_material = _make_principled_material(
            bpy_module,
            str(living_wall.get("material") or "reference_photo_living_wall_art_canvas"),
            _color_tuple(living_wall.get("base_color"), (0.86, 0.82, 0.74, 1.0)),
            0.68,
        )
        _apply_noise_base_color(
            art_material,
            low_color=_color_tuple(living_wall.get("accent_color"), (0.48, 0.56, 0.54, 1.0)),
            high_color=_color_tuple(living_wall.get("base_color"), (0.86, 0.82, 0.74, 1.0)),
            scale=18.0,
            detail=5.0,
            roughness=0.72,
            bump_strength=0.006,
        )
        for frame_panel in living_wall.get("frame_panels", []):
            if isinstance(frame_panel, Mapping):
                _add_render_only_cube_panel(bpy_module, frame_panel, frame_material, added_objects)
        for art_panel in living_wall.get("art_panels", []):
            if isinstance(art_panel, Mapping):
                _add_render_only_cube_panel(bpy_module, art_panel, art_material, added_objects)

    large_window = plan.get("large_window_portal", {})
    if isinstance(large_window, Mapping) and large_window.get("enabled", False):
        backdrop_material = _make_emission_material(
            bpy_module,
            str(large_window.get("backdrop_material") or "reference_photo_large_window_soft_exterior"),
            _color_tuple(large_window.get("backdrop_color"), (0.72, 0.82, 0.66, 1.0)),
            float(large_window.get("backdrop_emission_strength", 0.42)),
        )
        glass_material = _make_principled_material(
            bpy_module,
            str(large_window.get("glass_material") or "reference_photo_large_window_soft_glass"),
            _color_tuple(large_window.get("glass_color"), (0.78, 0.88, 0.88, 0.36)),
            0.08,
        )
        _set_translucent_window_material(
            glass_material,
            _color_tuple(large_window.get("glass_color"), (0.78, 0.88, 0.88, 0.36)),
        )
        frame_material = _make_principled_material(
            bpy_module,
            str(large_window.get("frame_material") or "reference_photo_large_window_matte_black_frame"),
            _color_tuple(large_window.get("frame_color"), (0.028, 0.026, 0.022, 1.0)),
            0.34,
        )
        for panel in large_window.get("backdrop_panels", []):
            if isinstance(panel, Mapping):
                _add_render_only_cube_panel(bpy_module, panel, backdrop_material, added_objects)
        for panel in large_window.get("glass_panels", []):
            if isinstance(panel, Mapping):
                _add_render_only_cube_panel(bpy_module, panel, glass_material, added_objects)
        for panel in large_window.get("frame_panels", []):
            if isinstance(panel, Mapping):
                _add_render_only_cube_panel(bpy_module, panel, frame_material, added_objects)
        large_window_light = large_window.get("light", {})
        if isinstance(large_window_light, Mapping) and large_window_light.get("enabled", False):
            bpy_module.ops.object.light_add(type="AREA", location=tuple(float(value) for value in large_window_light["location"]))
            light = bpy_module.context.object
            light.name = str(large_window_light["name"])
            light.data.energy = float(large_window_light.get("energy", 1300.0))
            _set_area_light_shape(light, size=float(large_window_light.get("size_m", 3.8)))
            _set_light_color(light, large_window_light.get("color", (1.0, 0.95, 0.84)))
            _set_light_shadow(light, bool(large_window_light.get("cast_shadow", True)))
            light.rotation_euler = (
                Vector(tuple(float(value) for value in large_window_light["target"])) - light.location
            ).to_track_quat("-Z", "Y").to_euler()
            added_lights.append(str(light.name))

    ceiling_light_material = _make_emission_material(
        bpy_module,
        "reference_photo_warm_ceiling_light_emission",
        (1.0, 0.86, 0.62, 1.0),
        0.55,
    )
    pendant_cord_material = _make_principled_material(
        bpy_module,
        "reference_photo_pendant_black_cord",
        (0.012, 0.010, 0.008, 1.0),
        0.48,
    )
    for ceiling_light in plan.get("ceiling_lights", []):
        if not isinstance(ceiling_light, Mapping):
            continue
        location_tuple = tuple(float(value) for value in ceiling_light["location"])
        radius = max(0.04, float(ceiling_light.get("radius_m", 0.16)))
        depth_m = max(0.02, float(ceiling_light.get("depth_m", 0.05)))
        bpy_module.ops.mesh.primitive_cylinder_add(vertices=48, radius=radius, depth=depth_m, location=location_tuple)
        light_obj = bpy_module.context.object
        light_obj.name = str(ceiling_light["name"])
        light_obj.data.materials.append(ceiling_light_material)
        added_objects.append(str(light_obj.name))
        if str(ceiling_light.get("kind")) == "small_pendant_ceiling_light":
            cord_depth = max(0.08, float(ceiling["height_m"]) - float(location_tuple[2]) - depth_m / 2.0)
            cord_z = float(location_tuple[2]) + depth_m / 2.0 + cord_depth / 2.0
            bpy_module.ops.mesh.primitive_cylinder_add(
                vertices=16,
                radius=0.012,
                depth=cord_depth,
                location=(float(location_tuple[0]), float(location_tuple[1]), cord_z),
            )
            cord_obj = bpy_module.context.object
            cord_obj.name = f"{ceiling_light['name']}__cord"
            cord_obj.data.materials.append(pendant_cord_material)
            added_objects.append(str(cord_obj.name))
        bpy_module.ops.object.light_add(type="POINT", location=(float(location_tuple[0]), float(location_tuple[1]), float(location_tuple[2]) - 0.08))
        lamp = bpy_module.context.object
        lamp.name = f"{ceiling_light['name']}__light"
        lamp.data.energy = float(ceiling_light.get("area_energy", 10.0))
        try:
            lamp.data.shadow_soft_size = float(ceiling_light.get("area_size_m", 0.35))
        except Exception:
            pass
        _set_light_color(lamp, (1.0, 0.86, 0.62))
        _set_light_shadow(lamp, False)
        added_lights.append(str(lamp.name))

    enclosure = plan.get("upper_background_enclosure", {})
    if enclosure.get("enabled", False):
        enclosure_material = _make_principled_material(
            bpy_module,
            str(enclosure["material"]),
            (0.64, 0.58, 0.50, 1.0),
            0.66,
        )
        for panel in enclosure.get("panels", []):
            bpy_module.ops.mesh.primitive_cube_add(size=1.0, location=tuple(float(value) for value in panel["location"]))
            panel_obj = bpy_module.context.object
            panel_obj.name = str(panel["name"])
            size_x, size_y, size_z = [max(0.01, float(value)) for value in panel["size_m"]]
            panel_obj.scale = (size_x / 2.0, size_y / 2.0, size_z / 2.0)
            panel_obj.data.materials.append(enclosure_material)
            _set_object_shadow_visibility(panel_obj, bool(enclosure.get("casts_shadow", False)))
            added_objects.append(str(panel_obj.name))

    background_wall = plan.get("camera_facing_background_wall", {})
    if background_wall.get("enabled", False):
        background_material = _make_principled_material(
            bpy_module,
            str(background_wall["material"]),
            (0.68, 0.61, 0.52, 1.0),
            0.68,
        )
        bpy_module.ops.mesh.primitive_cube_add(size=1.0, location=tuple(float(value) for value in background_wall["location"]))
        wall_obj = bpy_module.context.object
        wall_obj.name = str(background_wall["name"])
        wall_obj.scale = (
            float(background_wall["width_m"]) / 2.0,
            float(background_wall["thickness_m"]) / 2.0,
            float(background_wall["height_m"]) / 2.0,
        )
        wall_obj.rotation_euler[2] = float(background_wall["angle_rad"])
        wall_obj.data.materials.append(background_material)
        _set_object_shadow_visibility(wall_obj, bool(background_wall.get("casts_shadow", False)))
        added_objects.append(str(wall_obj.name))

    track_material = _make_principled_material(bpy_module, "reference_photo_matte_black_track", (0.006, 0.006, 0.005, 1.0), 0.46)
    for track in plan.get("track_lights", []):
        bpy_module.ops.mesh.primitive_cube_add(size=1.0, location=tuple(track["location"]))
        track_obj = bpy_module.context.object
        track_obj.name = str(track["name"])
        track_obj.scale = (float(track["length_m"]) / 2.0, float(track["width_m"]) / 2.0, 0.012)
        track_obj.rotation_euler[2] = float(track["angle_rad"])
        track_obj.data.materials.append(track_material)
        added_objects.append(str(track_obj.name))

    key = plan["window_key_light"]
    if key.get("enabled", True):
        bpy_module.ops.object.light_add(type="AREA", location=tuple(float(value) for value in key["location"]))
        light = bpy_module.context.object
        light.name = str(key["name"])
        light.data.energy = float(key["energy"])
        _set_area_light_shape(light, size=float(key["size_m"]))
        _set_light_color(light, key.get("color", (1.0, 0.94, 0.82)))
        _set_light_shadow(light, bool(key.get("cast_shadow", True)))
        light.rotation_euler = (Vector(tuple(float(value) for value in key["target"])) - light.location).to_track_quat("-Z", "Y").to_euler()
        added_lights.append(str(light.name))

    grazing = plan.get("window_grazing_light", {})
    if isinstance(grazing, Mapping) and grazing.get("enabled", False):
        bpy_module.ops.object.light_add(type="AREA", location=tuple(float(value) for value in grazing["location"]))
        light = bpy_module.context.object
        light.name = str(grazing["name"])
        light.data.energy = float(grazing["energy"])
        _set_area_light_shape(light, size=float(grazing["size_m"]))
        _set_light_color(light, grazing.get("color", (1.0, 0.95, 0.84)))
        _set_light_shadow(light, bool(grazing.get("cast_shadow", True)))
        light.rotation_euler = (Vector(tuple(float(value) for value in grazing["target"])) - light.location).to_track_quat("-Z", "Y").to_euler()
        added_lights.append(str(light.name))

    exterior_sun = plan.get("exterior_sun_area_light", {})
    if exterior_sun.get("enabled", False):
        bpy_module.ops.object.light_add(type="AREA", location=tuple(float(value) for value in exterior_sun["location"]))
        light = bpy_module.context.object
        light.name = str(exterior_sun["name"])
        light.data.energy = float(exterior_sun["energy"])
        _set_area_light_shape(light, size=float(exterior_sun["size_m"]))
        _set_light_color(light, exterior_sun.get("color", (1.0, 0.94, 0.82)))
        _set_light_shadow(light, bool(exterior_sun.get("cast_shadow", True)))
        light.rotation_euler = (Vector(tuple(float(value) for value in exterior_sun["target"])) - light.location).to_track_quat("-Z", "Y").to_euler()
        added_lights.append(str(light.name))

    sun_patch = plan.get("sun_patch", {})
    if sun_patch.get("enabled", True):
        target = Vector(tuple(float(value) for value in sun_patch["target"]))
        sun_location = Vector((min_x - width * 0.35, max_y + depth * 0.18, float(ceiling["height_m"]) + 1.2))
        bpy_module.ops.object.light_add(type="SUN", location=tuple(sun_location))
        sun = bpy_module.context.object
        sun.name = str(sun_patch["name"])
        sun.data.energy = float(sun_patch["sun_energy"])
        try:
            sun.data.angle = float(sun_patch.get("angle_rad", 0.055))
        except Exception:
            pass
        _set_light_color(sun, sun_patch.get("color", (1.0, 0.93, 0.80)))
        _set_light_shadow(sun, bool(sun_patch.get("cast_shadow", True)))
        sun.rotation_euler = (target - sun.location).to_track_quat("-Z", "Y").to_euler()
        added_lights.append(str(sun.name))

    return {
        "applied": True,
        "profile": plan["profile"],
        "style_target": plan["style_target"],
        "added_objects": added_objects,
        "added_object_count": len(added_objects),
        "added_lights": added_lights,
        "added_light_count": len(added_lights),
        "plan": plan,
    }


def _safe_filename_token(value: str) -> str:
    safe = "".join(ch if ch.isalnum() or ch in {"-", "_"} else "_" for ch in str(value))
    safe = safe.strip("_")
    return safe or "view"


def is_cinematic_window_glass_object_name(object_name: str) -> bool:
    return str(object_name).lower().startswith("glass__window__")


def is_cinematic_window_glass_material_name(material_name: str) -> bool:
    lowered = str(material_name).lower()
    return "window_glass" in lowered or lowered == "v14_window_glass_soft_blue"


def _window_glass_objects(bpy_module: Any) -> list[Any]:
    objects: list[Any] = []
    for obj in bpy_module.context.scene.objects:
        if getattr(obj, "type", None) != "MESH":
            continue
        if is_cinematic_window_glass_object_name(str(getattr(obj, "name", ""))):
            objects.append(obj)
            continue
        for slot in getattr(obj, "material_slots", []):
            material = getattr(slot, "material", None)
            if material is not None and is_cinematic_window_glass_material_name(str(getattr(material, "name", ""))):
                objects.append(obj)
                break
    return objects


def _make_emission_material(
    bpy_module: Any,
    name: str,
    color: tuple[float, float, float, float],
    strength: float,
) -> Any:
    material = bpy_module.data.materials.get(name) or bpy_module.data.materials.new(name)
    material.use_nodes = True
    nodes = material.node_tree.nodes
    for node in list(nodes):
        nodes.remove(node)
    output = nodes.new(type="ShaderNodeOutputMaterial")
    emission = nodes.new(type="ShaderNodeEmission")
    emission.inputs["Color"].default_value = color
    emission.inputs["Strength"].default_value = float(strength)
    material.node_tree.links.new(emission.outputs["Emission"], output.inputs["Surface"])
    material.diffuse_color = color
    return material


def _window_normal_from_object(obj: Any, scene_center_xy: tuple[float, float]) -> tuple[float, float, float]:
    dims = [abs(float(value)) for value in getattr(obj, "dimensions", (0.0, 0.0, 0.0))]
    loc = getattr(obj, "location", None)
    x = float(getattr(loc, "x", 0.0))
    y = float(getattr(loc, "y", 0.0))
    if len(dims) >= 2 and dims[0] <= dims[1]:
        return (-1.0, 0.0, 0.0) if x >= scene_center_xy[0] else (1.0, 0.0, 0.0)
    return (0.0, -1.0, 0.0) if y >= scene_center_xy[1] else (0.0, 1.0, 0.0)


def _set_translucent_window_material(material: Any, color: tuple[float, float, float, float]) -> bool:
    material.use_nodes = True
    material.diffuse_color = color
    try:
        material.blend_method = "BLEND"
        material.use_screen_refraction = True
    except Exception:
        pass
    nodes = getattr(material.node_tree, "nodes", [])
    bsdf = nodes.get("Principled BSDF") if hasattr(nodes, "get") else None
    if bsdf is None:
        return False
    if "Base Color" in bsdf.inputs:
        bsdf.inputs["Base Color"].default_value = color
    if "Alpha" in bsdf.inputs:
        bsdf.inputs["Alpha"].default_value = float(color[3])
    if "Roughness" in bsdf.inputs:
        bsdf.inputs["Roughness"].default_value = 0.08
    if "Metallic" in bsdf.inputs:
        bsdf.inputs["Metallic"].default_value = 0.0
    for transmission_name in ("Transmission Weight", "Transmission"):
        if transmission_name in bsdf.inputs:
            bsdf.inputs[transmission_name].default_value = 0.35
    return True


def apply_cinematic_window_enhancement(
    bpy_module: Any,
    config: Mapping[str, Any] | None = None,
    bounds_xy: tuple[float, float, float, float] | None = None,
) -> dict[str, Any]:
    cfg = build_cinematic_render_config(config)
    window_cfg = cfg.get("window_enhancement", {}) if isinstance(cfg.get("window_enhancement"), Mapping) else {}
    if not window_cfg.get("enabled", True):
        return {"applied": False, "glass_object_count": 0}
    glass_color = tuple(float(value) for value in window_cfg.get("glass_color", [0.72, 0.82, 0.84, 0.42]))
    frame_color = tuple(float(value) for value in window_cfg.get("frame_color", [0.90, 0.90, 0.86, 1.0]))
    glass_materials: list[str] = []
    frame_materials: list[str] = []
    for material in bpy_module.data.materials:
        name = str(getattr(material, "name", ""))
        if is_cinematic_window_glass_material_name(name):
            if _set_translucent_window_material(material, glass_color):
                glass_materials.append(name)
        elif "window_frame" in name.lower():
            if _set_principled_inputs(material, frame_color, 0.42):
                frame_materials.append(name)

    if bounds_xy is None:
        bounds_xy = _object_bounds_xy(bpy_module)
    min_x, min_y, max_x, max_y = bounds_xy
    scene_center_xy = ((min_x + max_x) / 2.0, (min_y + max_y) / 2.0)
    target = (scene_center_xy[0], scene_center_xy[1], 1.2)
    from mathutils import Vector  # type: ignore

    glass_objects = _window_glass_objects(bpy_module)
    daylight_count = 0
    backdrop_count = 0
    backdrop_material = None
    if window_cfg.get("backdrop_enabled", False):
        backdrop_material = _make_emission_material(
            bpy_module,
            "cinematic_window_soft_landscape_backdrop",
            tuple(float(value) for value in window_cfg.get("backdrop_color", [0.62, 0.69, 0.62, 1.0])),
            float(window_cfg.get("backdrop_emission_strength", 0.28)),
        )
    for obj in glass_objects:
        loc = getattr(obj, "location", None)
        if loc is None:
            continue
        normal = _window_normal_from_object(obj, scene_center_xy)
        nvec = Vector(normal)
        center = Vector((float(loc.x), float(loc.y), float(loc.z)))
        dims = [abs(float(value)) for value in getattr(obj, "dimensions", (0.0, 0.0, 0.0))]
        visible_width = max(dims[0], dims[1], 0.7)
        visible_height = max(dims[2] if len(dims) > 2 else 1.2, 0.8)
        if window_cfg.get("daylight_enabled", False):
            light_location = center - nvec * float(window_cfg.get("daylight_offset_m", 0.32))
            bpy_module.ops.object.light_add(type="AREA", location=tuple(light_location))
            light = bpy_module.context.object
            light.name = f"cinematic_window_daylight__{obj.name}"
            light.data.energy = float(window_cfg.get("daylight_area_energy", 260.0))
            light.data.size = max(visible_width, visible_height) * float(window_cfg.get("daylight_area_size_m", 2.4))
            _set_light_shadow(light, bool(window_cfg.get("daylight_cast_shadow", True)))
            light.rotation_euler = (Vector(target) - light.location).to_track_quat("-Z", "Y").to_euler()
            daylight_count += 1
        if backdrop_material is None:
            continue
        backdrop_location = center + nvec * float(window_cfg.get("backdrop_offset_m", 0.10))
        bpy_module.ops.mesh.primitive_plane_add(size=1.0, location=tuple(backdrop_location))
        backdrop = bpy_module.context.object
        backdrop.name = f"cinematic_window_backdrop__{obj.name}"
        if abs(normal[0]) > abs(normal[1]):
            backdrop.rotation_euler = (0.0, math.pi / 2.0, 0.0)
            backdrop.scale = (visible_height * 0.58, visible_width * 0.58, 1.0)
        else:
            backdrop.rotation_euler = (math.pi / 2.0, 0.0, 0.0)
            backdrop.scale = (visible_width * 0.58, visible_height * 0.58, 1.0)
        backdrop.data.materials.append(backdrop_material)
        backdrop_count += 1
    return {
        "applied": True,
        "glass_object_count": len(glass_objects),
        "updated_glass_materials": sorted(glass_materials),
        "updated_frame_materials": sorted(frame_materials),
        "daylight_count": daylight_count,
        "backdrop_count": backdrop_count,
    }


def should_cutaway_object_for_room(object_name: str, room_id: str) -> bool:
    lowered = object_name.lower()
    room_token = f"__{str(room_id).lower()}__"
    if room_token not in lowered:
        return False
    if lowered.startswith("wall__interior__"):
        return True
    if lowered.startswith("door__interior__") or lowered.startswith("door_leaf__interior__"):
        return True
    return False


def apply_room_cutaway_for_camera(
    bpy_module: Any,
    spec: Mapping[str, Any],
    config: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    cfg = build_cinematic_render_config(config)
    camera_cfg = cfg.get("camera", {}) if isinstance(cfg.get("camera"), Mapping) else {}
    if not camera_cfg.get("room_cutaway", True):
        return {"applied": False, "hidden_objects": []}
    room_id = str(spec.get("room_id") or "")
    if not room_id:
        return {"applied": False, "hidden_objects": []}
    hidden: list[str] = []
    for obj in bpy_module.context.scene.objects:
        if should_cutaway_object_for_room(str(getattr(obj, "name", "")), room_id):
            obj.hide_render = True
            try:
                obj.hide_viewport = True
            except Exception:
                pass
            hidden.append(str(obj.name))
    return {"applied": True, "room_id": room_id, "hidden_objects": sorted(hidden), "hidden_count": len(hidden)}


def _snapshot_preview_objects(bpy_module: Any, object_names: Sequence[str]) -> dict[str, dict[str, Any]]:
    snapshot: dict[str, dict[str, Any]] = {}
    for name in object_names:
        obj = bpy_module.data.objects.get(name)
        if obj is None:
            continue
        snapshot[name] = {
            "location": tuple(float(value) for value in obj.location),
            "scale": tuple(float(value) for value in obj.scale),
            "hide_render": bool(getattr(obj, "hide_render", False)),
            "hide_viewport": bool(getattr(obj, "hide_viewport", False)),
        }
    return snapshot


def _restore_preview_objects(bpy_module: Any, snapshot: Mapping[str, Mapping[str, Any]]) -> None:
    for name, state in snapshot.items():
        obj = bpy_module.data.objects.get(str(name))
        if obj is None:
            continue
        obj.location = tuple(float(value) for value in state["location"])
        obj.scale = tuple(float(value) for value in state["scale"])
        obj.hide_render = bool(state.get("hide_render", False))
        try:
            obj.hide_viewport = bool(state.get("hide_viewport", False))
        except Exception:
            pass


def apply_overview_wall_cutaway(
    bpy_module: Any,
    config: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    cfg = build_cinematic_render_config(config)
    camera_cfg = cfg.get("camera", {}) if isinstance(cfg.get("camera"), Mapping) else {}
    target_height = float(camera_cfg.get("overview_wall_height_m", 1.05))
    if target_height <= 0.0:
        return {"applied": False, "modified_objects": []}
    modified: list[str] = []
    for obj in bpy_module.context.scene.objects:
        name = str(getattr(obj, "name", ""))
        lowered = name.lower()
        if not lowered.startswith("wall__") or getattr(obj, "type", None) != "MESH":
            continue
        if "__baseboard" in lowered:
            continue
        if "__cap" in lowered:
            obj.location.z = target_height + 0.045
            modified.append(name)
            continue
        current_height = float(getattr(obj, "dimensions", (0.0, 0.0, 0.0))[2])
        if current_height <= 1e-4:
            continue
        obj.scale.z *= target_height / current_height
        obj.location.z = target_height / 2.0
        modified.append(name)
    return {
        "applied": True,
        "target_height_m": target_height,
        "modified_objects": sorted(modified),
        "modified_count": len(modified),
    }


def _set_overview_camera_from_bounds(bpy_module: Any, bounds_xy: tuple[float, float, float, float], config: Mapping[str, Any]) -> dict[str, Any]:
    from mathutils import Vector  # type: ignore

    min_x, min_y, max_x, max_y = bounds_xy
    center = Vector(((min_x + max_x) / 2.0, (min_y + max_y) / 2.0, 0.35))
    span_x = max_x - min_x
    span_y = max_y - min_y
    span = max(span_x, span_y, 1.0)
    location = Vector((center.x - span * 0.70, center.y - span * 0.92, max(5.0, span * 0.82)))
    bpy_module.ops.object.camera_add(location=tuple(location))
    camera = bpy_module.context.object
    camera.name = "whole_home_cinematic_overview"
    direction = center - camera.location
    camera.rotation_euler = direction.to_track_quat("-Z", "Y").to_euler()
    camera.data.type = "ORTHO"
    camera.data.ortho_scale = max(span_x * 1.28, span_y * 1.18, 4.0)
    bpy_module.context.scene.camera = camera
    return {
        "name": camera.name,
        "type": "ORTHO",
        "location": [round(float(value), 4) for value in camera.location],
        "look_at": [round(float(value), 4) for value in center],
        "ortho_scale": round(float(camera.data.ortho_scale), 4),
        "view_strategy": str(config.get("camera", {}).get("whole_home_overview_camera", "orthographic_isometric")),
        "bounds_xy_m": [round(float(value), 4) for value in bounds_xy],
    }


def _set_light_color(light: Any, color: Sequence[float]) -> None:
    try:
        light.data.color = tuple(float(value) for value in color[:3])
    except Exception:
        pass


def _set_light_shadow(light: Any, enabled: bool) -> None:
    try:
        light.data.use_shadow = bool(enabled)
    except Exception:
        pass
    try:
        light.data.use_contact_shadow = bool(enabled)
    except Exception:
        pass


def _set_area_light_shape(light: Any, *, size: float, size_y: float | None = None) -> None:
    try:
        if size_y is not None:
            light.data.shape = "RECTANGLE"
            light.data.size = float(size)
            light.data.size_y = float(size_y)
        else:
            light.data.size = float(size)
    except Exception:
        try:
            light.data.size = float(size)
        except Exception:
            pass


def _add_reference_lights(bpy_module: Any, bounds_xy: tuple[float, float, float, float], config: Mapping[str, Any]) -> dict[str, Any]:
    from mathutils import Vector  # type: ignore

    lighting = config["lighting"]
    min_x, min_y, max_x, max_y = bounds_xy
    center = Vector(((min_x + max_x) / 2.0, (min_y + max_y) / 2.0, 1.1))
    span = max(max_x - min_x, max_y - min_y, 1.0)
    added: list[str] = []
    for name, loc, energy in (
        ("cinematic_key_window", (center.x - span * 0.42, center.y - span * 0.55, 2.7), lighting["key_area_energy"]),
        ("cinematic_soft_fill", (center.x + span * 0.35, center.y + span * 0.28, 2.5), lighting["fill_area_energy"]),
    ):
        bpy_module.ops.object.light_add(type="AREA", location=loc)
        light = bpy_module.context.object
        light.name = name
        light.data.energy = float(energy)
        _set_area_light_shape(light, size=float(lighting["softbox_size_m"]))
        _set_light_color(light, (1.0, 0.94, 0.84))
        _set_light_shadow(light, bool(lighting.get("key_cast_shadow", True) if name == "cinematic_key_window" else lighting.get("fill_cast_shadow", True)))
        light.rotation_euler = (center - light.location).to_track_quat("-Z", "Y").to_euler()
        added.append(name)
    bpy_module.ops.object.light_add(type="SUN", location=(center.x, center.y, 5.0))
    sun = bpy_module.context.object
    sun.name = "cinematic_daylight_sun"
    sun.data.energy = float(lighting["sun_energy"])
    _set_light_color(sun, (1.0, 0.96, 0.88))
    _set_light_shadow(sun, bool(lighting.get("key_cast_shadow", True)))
    added.append(str(sun.name))
    return {"applied": True, "base_light_count": len(added), "base_lights": added}


def add_reference_room_accent_lights(
    bpy_module: Any,
    spec: Mapping[str, Any],
    config: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    cfg = build_cinematic_render_config(config)
    profile = cfg.get("reference_lighting", {}) if isinstance(cfg.get("reference_lighting"), Mapping) else {}
    if not profile.get("enabled", True):
        return {"applied": False, "added_lights": []}
    from mathutils import Vector  # type: ignore

    location = Vector(tuple(float(value) for value in spec["location"]))
    target = Vector(tuple(float(value) for value in spec["look_at"]))
    view = target - location
    if view.length <= 1e-6:
        view = Vector((1.0, 0.0, 0.0))
    view.z = 0.0
    if view.length <= 1e-6:
        view = Vector((1.0, 0.0, 0.0))
    view.normalize()
    side = Vector((-view.y, view.x, 0.0))
    ceiling_z = max(float(target.z) + 1.55, 2.58)
    added: list[str] = []
    if profile.get("warm_track_lights_enabled", True):
        count = max(1, int(profile.get("warm_track_light_count", 2)))
        if count == 1:
            offsets = [0.0]
        else:
            step = 1.05
            offsets = [(index - (count - 1) / 2.0) * step for index in range(count)]
        for index, offset in enumerate(offsets, start=1):
            light_location = Vector((target.x, target.y, ceiling_z)) + side * float(offset) - view * 0.28
            bpy_module.ops.object.light_add(type="AREA", location=tuple(light_location))
            light = bpy_module.context.object
            light.name = f"cinematic_warm_track_light_{index:02d}"
            light.data.energy = float(profile.get("warm_track_light_energy", 130.0))
            _set_area_light_shape(light, size=float(profile.get("warm_track_light_size_m", 0.85)), size_y=0.18)
            _set_light_color(light, profile.get("warm_track_light_color", [1.0, 0.86, 0.68]))
            _set_light_shadow(light, bool(profile.get("accent_cast_shadow", True)))
            light.rotation_euler = (Vector((target.x, target.y, 0.72)) - light.location).to_track_quat("-Z", "Y").to_euler()
            added.append(str(light.name))
    if profile.get("reflection_kicker_enabled", True):
        light_location = location + side * 0.65 + Vector((0.0, 0.0, 0.35))
        bpy_module.ops.object.light_add(type="AREA", location=tuple(light_location))
        light = bpy_module.context.object
        light.name = "cinematic_low_reflection_kicker"
        light.data.energy = float(profile.get("reflection_kicker_energy", 170.0))
        _set_area_light_shape(light, size=float(profile.get("reflection_kicker_size_m", 1.25)))
        _set_light_color(light, profile.get("reflection_kicker_color", [1.0, 0.93, 0.82]))
        _set_light_shadow(light, bool(profile.get("accent_cast_shadow", True)))
        light.rotation_euler = (Vector((target.x, target.y, 0.22)) - light.location).to_track_quat("-Z", "Y").to_euler()
        added.append(str(light.name))
    return {"applied": True, "added_light_count": len(added), "added_lights": added}


def _add_camera_fill_light(bpy_module: Any, spec: Mapping[str, Any], config: Mapping[str, Any]) -> None:
    from mathutils import Vector  # type: ignore

    lighting = config["lighting"]
    for obj in list(bpy_module.context.scene.objects):
        if str(getattr(obj, "name", "")).startswith("cinematic_camera_soft_fill"):
            bpy_module.data.objects.remove(obj, do_unlink=True)
    location = Vector(tuple(float(value) for value in spec["location"]))
    target = Vector(tuple(float(value) for value in spec["look_at"]))
    light_location = location + Vector((0.0, 0.0, 0.35))
    bpy_module.ops.object.light_add(type="AREA", location=tuple(light_location))
    light = bpy_module.context.object
    light.name = "cinematic_camera_soft_fill"
    light.data.energy = float(lighting["camera_fill_energy"])
    light.data.size = float(lighting["camera_fill_size_m"])
    _set_light_shadow(light, bool(lighting.get("camera_fill_cast_shadow", True)))
    light.rotation_euler = (target - light.location).to_track_quat("-Z", "Y").to_euler()


def apply_reference_photo_output_color_grade(
    bpy_module: Any,
    image_path: Path,
    config: Mapping[str, Any],
) -> dict[str, Any]:
    grade = config.get("postprocess_color_grade", {}) if isinstance(config.get("postprocess_color_grade"), Mapping) else {}
    if not grade.get("enabled", False):
        return {"applied": False, "path": str(image_path)}
    try:
        image = bpy_module.data.images.load(str(image_path), check_existing=False)
        pixel_count = int(getattr(image, "size", (0, 0))[0]) * int(getattr(image, "size", (0, 0))[1])
        pixels = list(image.pixels[:])
        for index in range(0, len(pixels), 4):
            r, g, b = grade_rgb_pixel_for_reference_photo((pixels[index], pixels[index + 1], pixels[index + 2]), grade)
            pixels[index] = r
            pixels[index + 1] = g
            pixels[index + 2] = b
        image.pixels[:] = pixels
        image.filepath_raw = str(image_path)
        image.file_format = "PNG"
        image.save()
        bpy_module.data.images.remove(image)
        return {
            "applied": True,
            "path": str(image_path),
            "pixel_count": pixel_count,
            "saturation": float(grade.get("saturation", 1.0)),
            "contrast": float(grade.get("contrast", 1.0)),
            "warmth": float(grade.get("warmth", 1.0)),
        }
    except Exception as error:
        return {"applied": False, "path": str(image_path), "reason": type(error).__name__, "message": str(error)}


def render_in_blender(plan: Mapping[str, Any]) -> dict[str, Any]:
    import bpy  # type: ignore

    input_path = Path(str(plan["input_path"]))
    output_dir = Path(str(plan["output_dir"]))
    output_dir.mkdir(parents=True, exist_ok=True)
    scene_blend_path = resolve_blender_scene_input_path(input_path)
    if scene_blend_path is None:
        raise FileNotFoundError(f"No existing Blender scene found for render input: {input_path}")
    bpy.ops.wm.open_mainfile(filepath=str(scene_blend_path))
    config = plan["config"]
    manifest_path = find_scene_manifest_path(input_path)
    composition_manifest_path = find_composition_manifest_path(input_path)
    manifest_data = None
    composition_manifest = None
    if manifest_path is not None:
        try:
            manifest_data = load_json(manifest_path)
            composition_manifest = load_json(composition_manifest_path) if composition_manifest_path is not None else None
        except Exception:
            manifest_data = None
            composition_manifest = None
    environment_report = configure_blender_scene(bpy, config)
    shell_material_report = apply_cinematic_shell_materials(bpy, config)
    preview_material_report = apply_cinematic_preview_material_response(bpy, config)
    reflection_material_report = apply_reference_reflection_material_response(bpy, config)
    pbr_material_report = apply_reference_pbr_material_pass(bpy, config)
    archviz_floor_grain_report = apply_archviz_floor_grain_v10_45(bpy, config)
    asset_library_surface_material_report = apply_asset_library_surface_materials_v10_49(bpy, config)
    screen_material_guard_report = apply_reference_screen_material_guard(bpy, config)
    real_asset_preview_material_sanitizer_report = apply_real_asset_preview_material_sanitizer_v10_44(
        bpy,
        composition_manifest,
        config,
    )
    bounds_xy = _object_bounds_xy(bpy)
    base_lighting_report = _add_reference_lights(bpy, bounds_xy, config)
    window_enhancement_report = apply_cinematic_window_enhancement(bpy, config, bounds_xy)
    spec = None
    if manifest_path is not None:
        try:
            spec = reference_camera_spec_from_manifests(manifest_data, composition_manifest, config=config)
        except Exception:
            spec = None
    if spec is None:
        spec = room_camera_spec(bounds_xy, room_type="scene", config=config)
    else:
        spec = dict(spec)
    spec["global_bounds_xy_m"] = [round(float(value), 4) for value in bounds_xy]
    scene_room_bounds = _scene_room_bounds_from_manifest(manifest_data)
    if scene_room_bounds:
        spec["scene_room_bounds_m"] = scene_room_bounds
    room_layout_brief = _room_layout_brief_from_composition_manifest(composition_manifest)
    if room_layout_brief:
        spec["room_layout_brief"] = room_layout_brief
    reference_photo_stage_report = {"applied": False, "plan": {"enabled": False}, "added_objects": [], "added_lights": []}
    rendered_images: list[str] = []
    postprocess_reports: list[dict[str, Any]] = []
    room_view_renders: list[dict[str, Any]] = []
    overview_spec = None
    overview_cutaway_report = {"applied": False, "modified_count": 0}
    output_cfg = config.get("outputs", {}) if isinstance(config.get("outputs"), Mapping) else {}
    if output_cfg.get("whole_home_overview", True):
        overview_path = Path(plan["expected_outputs"]["whole_home_overview"])
        wall_object_names = [
            str(obj.name)
            for obj in bpy.context.scene.objects
            if str(getattr(obj, "name", "")).lower().startswith("wall__")
        ]
        overview_snapshot = _snapshot_preview_objects(bpy, wall_object_names)
        overview_cutaway_report = apply_overview_wall_cutaway(bpy, config)
        overview_spec = _set_overview_camera_from_bounds(bpy, bounds_xy, config)
        bpy.context.scene.render.filepath = str(overview_path)
        bpy.ops.render.render(write_still=True)
        postprocess_reports.append(apply_reference_photo_output_color_grade(bpy, overview_path, config))
        rendered_images.append(str(overview_path))
        _restore_preview_objects(bpy, overview_snapshot)
    reference_photo_stage_report = apply_reference_photo_stage(bpy, spec, config)
    room_cutaway_object_names = [
        str(obj.name)
        for obj in bpy.context.scene.objects
        if str(getattr(obj, "name", "")).lower().startswith(
            ("wall__interior__", "door__interior__", "door_leaf__interior__")
        )
    ]
    room_cutaway_snapshot = _snapshot_preview_objects(bpy, room_cutaway_object_names)
    cutaway_report = apply_room_cutaway_for_camera(bpy, spec, config)
    _set_camera_from_spec(bpy, spec)
    room_accent_lighting_report = add_reference_room_accent_lights(bpy, spec, config)
    _add_camera_fill_light(bpy, spec, config)
    preview_path = Path(plan["expected_outputs"]["room_level_preview"])
    bpy.context.scene.render.filepath = str(preview_path)
    bpy.ops.render.render(write_still=True)
    postprocess_reports.append(apply_reference_photo_output_color_grade(bpy, preview_path, config))
    rendered_images.append(str(preview_path))
    if output_cfg.get("room_views", False):
        room_view_renders.append(
            {
                "room_id": str(spec.get("room_id") or ""),
                "room_type": str(spec.get("room_type") or ""),
                "path": str(preview_path),
                "view_strategy": str(spec.get("view_strategy") or ""),
                "primary_preview": True,
            }
        )
    _restore_preview_objects(bpy, room_cutaway_snapshot)

    room_view_specs = spec.get("room_view_specs_v0_3") if isinstance(spec.get("room_view_specs_v0_3"), list) else []
    if output_cfg.get("room_views", False):
        primary_room_id = str(spec.get("room_id") or "")
        for fallback_index, room_view_spec in enumerate(room_view_specs, start=1):
            if not isinstance(room_view_spec, Mapping):
                continue
            room_id = str(room_view_spec.get("room_id") or "")
            if room_id and room_id == primary_room_id:
                continue
            room_type = str(room_view_spec.get("room_type") or "room")
            room_index = int(room_view_spec.get("room_view_index_v0_3") or fallback_index)
            room_token = _safe_filename_token(str(room_view_spec.get("room_view_name_v0_3") or f"{room_index:02d}_{room_id}_{room_type}"))
            room_view_path = output_dir / f"{input_path.stem}_room_{room_token}.png"
            per_room_snapshot = _snapshot_preview_objects(bpy, room_cutaway_object_names)
            per_room_cutaway = apply_room_cutaway_for_camera(bpy, room_view_spec, config)
            _set_camera_from_spec(bpy, room_view_spec)
            _add_camera_fill_light(bpy, room_view_spec, config)
            bpy.context.scene.render.filepath = str(room_view_path)
            bpy.ops.render.render(write_still=True)
            postprocess_reports.append(apply_reference_photo_output_color_grade(bpy, room_view_path, config))
            rendered_images.append(str(room_view_path))
            room_view_renders.append(
                {
                    "room_id": room_id,
                    "room_type": room_type,
                    "path": str(room_view_path),
                    "view_strategy": str(room_view_spec.get("view_strategy") or ""),
                    "room_view_name_v0_3": str(room_view_spec.get("room_view_name_v0_3") or ""),
                    "room_view_index_v0_3": room_index,
                    "primary_preview": False,
                    "cutaway_report": per_room_cutaway,
                }
            )
            _restore_preview_objects(bpy, per_room_snapshot)
    candidate_renders: list[dict[str, Any]] = []
    camera_cfg = config.get("camera", {}) if isinstance(config.get("camera"), Mapping) else {}
    candidate_specs = spec.get("camera_candidates_v0_2") if isinstance(spec.get("camera_candidates_v0_2"), list) else []
    if output_cfg.get("candidate_views", True):
        max_candidates = int(camera_cfg.get("max_candidate_views", 5))
        for index, candidate_spec in enumerate(candidate_specs[:max_candidates], start=1):
            if not isinstance(candidate_spec, Mapping):
                continue
            candidate_name = str(candidate_spec.get("camera_candidate_name_v0_2") or f"view_{index:02d}")
            candidate_path = output_dir / f"{input_path.stem}_candidate_{index:02d}_{_safe_filename_token(candidate_name)}.png"
            _set_camera_from_spec(bpy, candidate_spec)
            _add_camera_fill_light(bpy, candidate_spec, config)
            bpy.context.scene.render.filepath = str(candidate_path)
            bpy.ops.render.render(write_still=True)
            postprocess_reports.append(apply_reference_photo_output_color_grade(bpy, candidate_path, config))
            rendered_images.append(str(candidate_path))
            candidate_renders.append(
                {
                    "candidate": candidate_name,
                    "path": str(candidate_path),
                    "view_strategy": str(candidate_spec.get("view_strategy") or ""),
                }
            )
    material_summary = count_image_texture_nodes(bpy)
    report = {
        "schema": SCHEMA,
        "render_branch": BRANCH,
        "input_path": str(input_path),
        "scene_blend_path": str(scene_blend_path),
        "output_dir": str(output_dir),
        "camera_spec": spec,
        "overview_camera_spec": overview_spec,
        "manifest_path": str(manifest_path) if manifest_path else None,
        "composition_manifest_path": str(composition_manifest_path) if composition_manifest_path else None,
        "rendered_images": rendered_images,
        "camera_candidate_renders_v0_2": candidate_renders,
        "room_view_renders_v0_3": room_view_renders,
        "material_summary": material_summary,
        "shell_material_report": shell_material_report,
        "preview_material_report": preview_material_report,
        "reflection_material_report": reflection_material_report,
        "pbr_material_report": pbr_material_report,
        "archviz_floor_grain_report": archviz_floor_grain_report,
        "asset_library_surface_material_report": asset_library_surface_material_report,
        "screen_material_guard_report": screen_material_guard_report,
        "real_asset_preview_material_sanitizer_report": real_asset_preview_material_sanitizer_report,
        "environment_report": environment_report,
        "base_lighting_report": base_lighting_report,
        "reference_photo_stage_report": reference_photo_stage_report,
        "room_accent_lighting_report": room_accent_lighting_report,
        "window_enhancement_report": window_enhancement_report,
        "postprocess_color_grade_report": {
            "applied_count": sum(1 for item in postprocess_reports if item.get("applied")),
            "reports": postprocess_reports,
        },
        "cutaway_report": cutaway_report,
        "overview_cutaway_report": overview_cutaway_report,
        "asset_policy": plan.get("asset_policy", {}),
    }
    write_json(plan["expected_outputs"]["qa_json"], report)
    return report


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Render existing RoboHavenGen scenes with cinematic material-preserving settings.")
    parser.add_argument("--input", required=True, type=Path, help="Existing .blend, scene directory, or manifest to render.")
    parser.add_argument("--out", required=True, type=Path, help="Output directory for cinematic renders and QA JSON.")
    parser.add_argument("--texture-audit", type=Path, default=None)
    parser.add_argument("--asset-root", type=Path, default=None)
    parser.add_argument("--asset-candidates", type=Path, default=None)
    parser.add_argument("--profile", default=None, help="Optional render profile, e.g. reference_photo_living.")
    parser.add_argument("--reference-photo", action="store_true", help="Enable the v10 living-room reference-photo render profile.")
    parser.add_argument("--hdri", type=Path, default=None)
    parser.add_argument("--hdri-strength", type=float, default=None)
    parser.add_argument("--show-hdri-background", action="store_true")
    parser.add_argument("--dry-run", action="store_true", help="Write the render plan without invoking Blender rendering.")
    args = parser.parse_args(_argv_after_blender_separator(argv))
    config_overrides: dict[str, Any] = {}
    if args.hdri is not None:
        environment_overrides: dict[str, Any] = {
            "mode": "hdri",
            "hdri_path": str(args.hdri),
            "show_hdri_background": bool(args.show_hdri_background),
        }
        if args.hdri_strength is not None:
            environment_overrides["hdri_strength"] = float(args.hdri_strength)
        config_overrides["environment"] = environment_overrides

    plan = build_render_plan(
        input_path=args.input,
        output_dir=args.out,
        render_profile="reference_photo_living" if args.reference_photo else args.profile,
        texture_audit_path=args.texture_audit,
        asset_root=args.asset_root,
        asset_candidates_path=args.asset_candidates,
        config_overrides=config_overrides,
    )
    args.out.mkdir(parents=True, exist_ok=True)
    write_json(args.out / "render_plan_v0_2.json", plan)
    if args.dry_run or not _inside_blender():
        print(json.dumps(plan, ensure_ascii=False, indent=2), flush=True)
        return 0
    report = render_in_blender(plan)
    print(json.dumps(report, ensure_ascii=False, indent=2), flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
