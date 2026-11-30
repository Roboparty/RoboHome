from __future__ import annotations

import hashlib
import json
import struct
import subprocess
import tempfile
from pathlib import Path
from typing import Any

from packages.core.files import atomic_write_bytes

GLB_JSON_CHUNK = 0x4E4F534A
GLB_BIN_CHUNK = 0x004E4942


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(4 * 1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _read_glb(path: Path) -> tuple[dict[str, Any], bytes]:
    payload = path.read_bytes()
    if len(payload) < 20:
        raise ValueError("truncated_glb")
    magic, version, total_length = struct.unpack_from("<4sII", payload, 0)
    if magic != b"glTF" or version != 2 or total_length != len(payload):
        raise ValueError("invalid_glb_header")
    document: dict[str, Any] | None = None
    binary: bytes | None = None
    offset = 12
    while offset + 8 <= total_length:
        length, kind = struct.unpack_from("<II", payload, offset)
        offset += 8
        chunk = payload[offset : offset + length]
        offset += length
        if len(chunk) != length:
            raise ValueError("truncated_glb_chunk")
        if kind == GLB_JSON_CHUNK:
            document = json.loads(chunk.rstrip(b"\0 \t\r\n"))
        elif kind == GLB_BIN_CHUNK:
            if binary is not None:
                raise ValueError("multiple_glb_binary_chunks_are_not_supported")
            binary = chunk
    if document is None or binary is None:
        raise ValueError("glb_requires_json_and_binary_chunks")
    return document, binary


def _glb_bytes(document: dict[str, Any], binary: bytes) -> bytes:
    document["buffers"][0]["byteLength"] = len(binary)
    json_chunk = json.dumps(
        document,
        ensure_ascii=False,
        separators=(",", ":"),
    ).encode("utf-8")
    json_chunk += b" " * ((-len(json_chunk)) % 4)
    binary += b"\0" * ((-len(binary)) % 4)
    total = 12 + 8 + len(json_chunk) + 8 + len(binary)
    return b"".join(
        [
            struct.pack("<4sII", b"glTF", 2, total),
            struct.pack("<II", len(json_chunk), GLB_JSON_CHUNK),
            json_chunk,
            struct.pack("<II", len(binary), GLB_BIN_CHUNK),
            binary,
        ]
    )


def repair_basisu_glb_for_blender(
    source: Path,
    destination: Path,
    *,
    ktx_cli: Path,
) -> dict[str, Any]:
    """Decode embedded KTX2 images to PNG without changing mesh geometry.

    The derivative is explicit runtime material-path repair.  It is never used
    as a new asset identity: callers retain the original source hash, record
    the derivative hash separately, and remeasure the imported geometry.
    """

    source = source.resolve()
    destination = destination.resolve()
    ktx_cli = ktx_cli.resolve()
    if destination.exists():
        raise FileExistsError(f"refusing to overwrite runtime derivative: {destination}")
    if not source.is_file() or not ktx_cli.is_file():
        raise FileNotFoundError(source if not source.is_file() else ktx_cli)
    document, binary = _read_glb(source)
    required = set(str(value) for value in document.get("extensionsRequired") or [])
    if "KHR_texture_basisu" not in required:
        raise ValueError("source_glb_does_not_require_KHR_texture_basisu")
    converted_images: list[dict[str, Any]] = []
    mutable_binary = bytearray(binary)
    with tempfile.TemporaryDirectory(prefix="basisu-runtime-repair-") as temp_name:
        temp_root = Path(temp_name)
        for index, image in enumerate(document.get("images") or []):
            if image.get("mimeType") != "image/ktx2":
                continue
            view_index = int(image["bufferView"])
            view = document["bufferViews"][view_index]
            if int(view.get("buffer", 0)) != 0:
                raise ValueError("basisu_image_uses_nonzero_buffer")
            start = int(view.get("byteOffset", 0))
            end = start + int(view["byteLength"])
            if start < 0 or end > len(binary):
                raise ValueError("basisu_image_buffer_view_out_of_range")
            ktx_path = temp_root / f"image_{index:04d}.ktx2"
            png_path = temp_root / f"image_{index:04d}.png"
            ktx_path.write_bytes(binary[start:end])
            result = subprocess.run(
                [
                    str(ktx_cli),
                    "extract",
                    "--transcode",
                    "rgba8",
                    str(ktx_path),
                    str(png_path),
                ],
                check=False,
                capture_output=True,
                text=True,
            )
            if result.returncode or not png_path.is_file():
                raise RuntimeError(
                    f"KTX2 decode failed for image {index}: "
                    + (result.stdout + result.stderr)[-2000:]
                )
            png = png_path.read_bytes()
            mutable_binary.extend(b"\0" * ((-len(mutable_binary)) % 4))
            new_offset = len(mutable_binary)
            mutable_binary.extend(png)
            document["bufferViews"].append(
                {
                    "buffer": 0,
                    "byteOffset": new_offset,
                    "byteLength": len(png),
                }
            )
            image["bufferView"] = len(document["bufferViews"]) - 1
            image["mimeType"] = "image/png"
            converted_images.append(
                {
                    "image_index": index,
                    "source_buffer_view": view_index,
                    "runtime_buffer_view": image["bufferView"],
                    "png_bytes": len(png),
                }
            )
    if not converted_images:
        raise ValueError("KHR_texture_basisu_declared_but_no_embedded_ktx2_images_found")
    for texture in document.get("textures") or []:
        extensions = texture.get("extensions") or {}
        basisu = extensions.pop("KHR_texture_basisu", None)
        if basisu is not None:
            texture["source"] = int(basisu["source"])
        if extensions:
            texture["extensions"] = extensions
        else:
            texture.pop("extensions", None)
    for key in ("extensionsRequired", "extensionsUsed"):
        values = [value for value in document.get(key) or [] if value != "KHR_texture_basisu"]
        if values:
            document[key] = values
        else:
            document.pop(key, None)
    atomic_write_bytes(destination, _glb_bytes(document, bytes(mutable_binary)))
    return {
        "repair": "KHR_texture_basisu_embedded_KTX2_to_PNG",
        "geometry_changed": False,
        "source_path": str(source),
        "source_sha256": _sha256(source),
        "runtime_path": str(destination),
        "runtime_sha256": _sha256(destination),
        "converted_images": converted_images,
    }
