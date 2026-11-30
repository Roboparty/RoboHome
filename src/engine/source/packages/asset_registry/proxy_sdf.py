from __future__ import annotations

import math
import xml.etree.ElementTree as ET
from pathlib import Path
from xml.sax.saxutils import escape


def collision_envelope(
    bbox_min: tuple[float, float, float] | list[float],
    bbox_max: tuple[float, float, float] | list[float],
) -> tuple[tuple[float, float, float], tuple[float, float, float]]:
    # Canonical assets are not guaranteed to be floor-aligned.  Manipulands are
    # commonly centred around their origin, so clamping a negative Z minimum to
    # zero silently removes the lower half of their collision envelope.
    lower = tuple(float(value) for value in bbox_min)
    upper = (float(bbox_max[0]), float(bbox_max[1]), float(bbox_max[2]))
    if any(low >= high for low, high in zip(lower, upper, strict=True)):
        raise ValueError(f"invalid collision bbox: min={lower}, max={upper}")
    size = (upper[0] - lower[0], upper[1] - lower[1], upper[2] - lower[2])
    center = (
        (lower[0] + upper[0]) / 2,
        (lower[1] + upper[1]) / 2,
        (lower[2] + upper[2]) / 2,
    )
    return center, size


def render_proxy_sdf(
    name: str,
    glb_name: str,
    bbox_min: tuple[float, float, float] | list[float],
    bbox_max: tuple[float, float, float] | list[float],
    *,
    articulated: bool,
) -> str:
    center, size = collision_envelope(bbox_min, bbox_max)
    pose = " ".join(str(value) for value in (*center, 0.0, 0.0, 0.0))
    extent = " ".join(str(value) for value in size)
    static = "false" if articulated else "true"
    return f'''<?xml version="1.0"?>
<sdf version="1.9">
  <model name="{escape(name)}" canonical_link="base_link">
    <static>{static}</static>
    <link name="base_link">
      <visual name="visual"><geometry><mesh><uri>{escape(glb_name)}</uri></mesh></geometry></visual>
      <collision name="collision_envelope">
        <pose>{pose}</pose>
        <geometry><box><size>{extent}</size></box></geometry>
      </collision>
    </link>
  </model>
</sdf>
'''


def repair_proxy_sdf(
    path: Path,
    bbox_min: tuple[float, float, float] | list[float],
    bbox_max: tuple[float, float, float] | list[float],
) -> bool:
    center, size = collision_envelope(bbox_min, bbox_max)
    tree = ET.parse(path)
    collision = tree.find(".//collision[@name='collision_envelope']")
    if collision is None:
        raise ValueError(f"collision_envelope is missing from {path}")
    pose = collision.find("pose")
    size_node = collision.find("./geometry/box/size")
    if size_node is None:
        raise ValueError(f"collision box size is missing from {path}")
    expected_pose = (*center, 0.0, 0.0, 0.0)
    current_pose = (
        tuple(float(value) for value in pose.text.split()) if pose is not None and pose.text else ()
    )
    current_size = tuple(float(value) for value in size_node.text.split()) if size_node.text else ()
    if (
        len(current_pose) == 6
        and len(current_size) == 3
        and all(
            math.isclose(actual, expected, abs_tol=1e-9)
            for actual, expected in zip(
                current_pose + current_size, expected_pose + size, strict=True
            )
        )
    ):
        return False
    if pose is None:
        pose = ET.Element("pose")
        collision.insert(0, pose)
    pose.text = " ".join(str(value) for value in expected_pose)
    size_node.text = " ".join(str(value) for value in size)
    ET.indent(tree, space="  ")
    tree.write(path, encoding="utf-8", xml_declaration=True)
    return True
