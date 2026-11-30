from __future__ import annotations

import hashlib
import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal, Protocol

from pydantic import BaseModel, ConfigDict, Field, field_validator

from packages.core.files import atomic_write_text
from packages.generative import GenerativeClient, RelaySettings
from packages.scene_generation.dependency_graph import (
    SceneDependencyGraph,
    compile_scene_dependency_graph,
)
from packages.scene_generation.metric_layout import (
    MetricLayoutSpec,
    prepare_metric_layout_spec,
)


class _StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class BlueprintZone(_StrictModel):
    zone_id: str = Field(pattern=r"^[a-z][a-z0-9_]*$")
    purpose: str = Field(min_length=1)
    relative_location: str = Field(min_length=1)
    required_objects: list[str] = Field(default_factory=list)


class BlueprintRelation(_StrictModel):
    subject: str = Field(min_length=1)
    relation: str = Field(min_length=1)
    object: str = Field(min_length=1)
    rationale: str = Field(min_length=1)


class BlueprintAnalysis(_StrictModel):
    schema_version: Literal["1.0"] = "1.0"
    summary: str = Field(min_length=1)
    room_count: int = Field(ge=1)
    enclosure: Literal["enclosed", "open_surface", "mixed"]
    zones: list[BlueprintZone] = Field(min_length=1)
    circulation: list[str] = Field(default_factory=list)
    spatial_relations: list[BlueprintRelation] = Field(default_factory=list)
    ambiguities: list[str] = Field(default_factory=list)

    @field_validator("circulation", mode="before")
    @classmethod
    def normalize_circulation(cls, value: Any) -> Any:
        """Accept the common labeled-object form emitted by multimodal models."""

        if value is None:
            return []
        if isinstance(value, str):
            return [value]
        if not isinstance(value, dict):
            return value
        normalized: list[str] = []
        for raw_label, raw_entries in value.items():
            label = str(raw_label).replace("_", " ").strip()
            entries = raw_entries if isinstance(raw_entries, list) else [raw_entries]
            for entry in entries:
                if entry is None:
                    continue
                text = (
                    entry
                    if isinstance(entry, str)
                    else json.dumps(entry, ensure_ascii=False, sort_keys=True)
                )
                normalized.append(f"{label}: {text}" if label else text)
        return normalized


class CaseDesignContract(_StrictModel):
    schema_version: Literal["1.0", "1.1"] = "1.1"
    status: Literal["frozen"] = "frozen"
    created_at: str
    prompt_sha256: str
    task_sha256: str
    blueprint_path: str
    blueprint_sha256: str
    blueprint_analysis_path: str
    blueprint_analysis_sha256: str
    dependency_graph_path: str
    dependency_graph_sha256: str
    metric_layout_spec_path: str | None = None
    metric_layout_spec_sha256: str | None = None
    graph_id: str
    node_ids: list[str]


class BlueprintClient(Protocol):
    def generate_image(
        self,
        prompt: str,
        output: Path,
        *,
        size: str = "1024x1024",
        quality: str = "high",
    ) -> Path: ...

    def analyze_image(self, source: Path, prompt: str) -> str: ...


def _sha256_bytes(value: bytes) -> str:
    return hashlib.sha256(value).hexdigest()


def _sha256_file(path: Path) -> str:
    return _sha256_bytes(path.read_bytes())


def _canonical_sha256(value: dict[str, Any]) -> str:
    return _sha256_bytes(
        json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode(
            "utf-8"
        )
    )


def _parse_object(text: str) -> dict[str, Any]:
    start = text.find("{")
    end = text.rfind("}")
    if start < 0 or end < start:
        raise ValueError("Blueprint Agent returned no JSON object")
    value = json.loads(text[start : end + 1])
    if not isinstance(value, dict):
        raise ValueError("Blueprint Agent output must be a JSON object")
    return value


def prepare_case_blueprint(
    case_root: Path,
    prompt: str,
    *,
    client: BlueprintClient | None = None,
) -> tuple[Path, BlueprintAnalysis]:
    """Generate the case-level drawing once, then read it with a multimodal Agent."""

    design_root = case_root.resolve() / "case_design"
    image_path = design_root / "blueprint.png"
    analysis_path = design_root / "blueprint_analysis.json"
    prompt_hash = _sha256_bytes(prompt.encode("utf-8"))
    identity_path = design_root / "blueprint_identity.json"
    if image_path.is_file() and analysis_path.is_file() and identity_path.is_file():
        identity = json.loads(identity_path.read_text(encoding="utf-8"))
        if identity.get("prompt_sha256") != prompt_hash:
            raise ValueError("frozen blueprint prompt differs from case prompt")
        if identity.get("blueprint_sha256") != _sha256_file(image_path):
            raise ValueError("frozen blueprint image hash mismatch")
        return image_path, BlueprintAnalysis.model_validate_json(
            analysis_path.read_text(encoding="utf-8")
        )
    selected_client = client or GenerativeClient(RelaySettings.from_env())
    design_root.mkdir(parents=True, exist_ok=True)
    drawing_prompt = f"""Create one precise top-down architectural blueprint for this scene request.
Use a white drafting background, dark dimensionless wall lines, labeled functional zones,
simple furniture footprints, door/window symbols, support-object labels, source-to-target
arrows, and a clearly marked robot circulation route. Do not use perspective rendering,
decorative illustration, people, logos, or invented numeric dimensions. The drawing is an
Agent design artifact that will constrain downstream scene Agents.

Original design request:
{prompt}
"""
    if not image_path.exists():
        selected_client.generate_image(
            drawing_prompt, image_path, size="1536x1024", quality="high"
        )
    elif not image_path.is_file():
        raise RuntimeError("case blueprint path exists but is not a file")
    if identity_path.exists() and not analysis_path.exists():
        raise RuntimeError("case blueprint identity exists without its analysis")
    analysis_prompt = f"""You are the second-level Blueprint Analysis Agent. Read both the
original design text below and the attached Agent-generated drawing. Return exactly one JSON
object with keys schema_version, summary, room_count, enclosure, zones, circulation,
spatial_relations, ambiguities. schema_version is "1.0". enclosure is enclosed, open_surface,
or mixed. zones is a non-empty array of objects with zone_id, purpose, relative_location,
required_objects. circulation is an array of strings, never an object. spatial_relations
contains subject, relation, object, rationale. Preserve
semantic object names from the text. Do not treat decorative marks as required objects and do
not invent metric dimensions absent from the original text.

Original design text:
{prompt}
"""
    analysis = BlueprintAnalysis.model_validate(
        _parse_object(selected_client.analyze_image(image_path, analysis_prompt))
    )
    atomic_write_text(analysis_path, analysis.model_dump_json(indent=2) + "\n")
    atomic_write_text(
        identity_path,
        json.dumps(
            {
                "schema_version": "1.0",
                "prompt_sha256": prompt_hash,
                "blueprint_sha256": _sha256_file(image_path),
                "generation_order": [
                    "text_prompt",
                    "blueprint_image_agent",
                    "text_plus_blueprint_multimodal_agent",
                ],
            },
            indent=2,
            sort_keys=True,
        )
        + "\n",
    )
    return image_path, analysis


def freeze_case_design_contract(
    case_root: Path,
    prompt: str,
    task: dict[str, Any],
    context_config: dict[str, Any],
    *,
    client: BlueprintClient | None = None,
) -> CaseDesignContract:
    """Freeze blueprint and scene DAG above every Supervisor version."""

    design_root = case_root.resolve() / "case_design"
    contract_path = design_root / "contract.json"
    task_hash = _canonical_sha256(task)
    if contract_path.is_file():
        contract = CaseDesignContract.model_validate_json(
            contract_path.read_text(encoding="utf-8")
        )
        verify_case_design_contract(contract_path, prompt=prompt, task=task)
        layout_config = context_config.get("metric_layout") or {}
        if isinstance(layout_config, dict) and bool(layout_config.get("enabled")):
            if not contract.metric_layout_spec_path:
                raise ValueError(
                    "existing frozen design contract has no metric layout; use a new case_id"
                )
        return contract

    layout_config = context_config.get("metric_layout") or {}
    if not isinstance(layout_config, dict):
        raise ValueError("scene_config.metric_layout must be an object")
    selected_client = client
    if bool(layout_config.get("enabled")) and selected_client is None:
        selected_client = GenerativeClient(RelaySettings.from_env())
    blueprint_path, _analysis = prepare_case_blueprint(
        case_root, prompt, client=selected_client
    )
    graph = compile_scene_dependency_graph(task, context_config)
    graph_path = design_root / "scene_dependency_graph.json"
    atomic_write_text(graph_path, graph.model_dump_json(indent=2) + "\n")
    metric_layout = prepare_metric_layout_spec(
        design_root,
        blueprint_path,
        prompt,
        task,
        context_config,
        client=selected_client,  # type: ignore[arg-type]
    )
    analysis_path = design_root / "blueprint_analysis.json"
    contract = CaseDesignContract(
        created_at=datetime.now(UTC).isoformat(),
        prompt_sha256=_sha256_bytes(prompt.encode("utf-8")),
        task_sha256=task_hash,
        blueprint_path=blueprint_path.relative_to(design_root).as_posix(),
        blueprint_sha256=_sha256_file(blueprint_path),
        blueprint_analysis_path=analysis_path.relative_to(design_root).as_posix(),
        blueprint_analysis_sha256=_sha256_file(analysis_path),
        dependency_graph_path=graph_path.relative_to(design_root).as_posix(),
        dependency_graph_sha256=_sha256_file(graph_path),
        metric_layout_spec_path=(
            metric_layout[0].relative_to(design_root).as_posix()
            if metric_layout is not None
            else None
        ),
        metric_layout_spec_sha256=(
            _sha256_file(metric_layout[0]) if metric_layout is not None else None
        ),
        graph_id=graph.graph_id,
        node_ids=sorted(node.node_id for node in graph.nodes),
    )
    atomic_write_text(contract_path, contract.model_dump_json(indent=2) + "\n")
    return contract


def verify_case_design_contract(
    contract_path: Path,
    *,
    prompt: str | None = None,
    task: dict[str, Any] | None = None,
) -> tuple[CaseDesignContract, SceneDependencyGraph, BlueprintAnalysis]:
    contract_path = contract_path.resolve()
    contract = CaseDesignContract.model_validate_json(
        contract_path.read_text(encoding="utf-8")
    )
    root = contract_path.parent
    files = {
        contract.blueprint_path: contract.blueprint_sha256,
        contract.blueprint_analysis_path: contract.blueprint_analysis_sha256,
        contract.dependency_graph_path: contract.dependency_graph_sha256,
    }
    if bool(contract.metric_layout_spec_path) != bool(contract.metric_layout_spec_sha256):
        raise ValueError("frozen metric layout path/hash must be present together")
    if contract.metric_layout_spec_path and contract.metric_layout_spec_sha256:
        files[contract.metric_layout_spec_path] = contract.metric_layout_spec_sha256
    for relative, expected in files.items():
        path = (root / relative).resolve()
        if not path.is_relative_to(root) or not path.is_file():
            raise FileNotFoundError(f"case design artifact is missing or escapes root: {relative}")
        if _sha256_file(path) != expected:
            raise ValueError(f"frozen case design artifact hash mismatch: {relative}")
    if prompt is not None and _sha256_bytes(prompt.encode("utf-8")) != contract.prompt_sha256:
        raise ValueError("case prompt differs from frozen design contract")
    if task is not None and _canonical_sha256(task) != contract.task_sha256:
        raise ValueError("case task differs from frozen design contract")
    graph = SceneDependencyGraph.model_validate_json(
        (root / contract.dependency_graph_path).read_text(encoding="utf-8")
    )
    if graph.graph_id != contract.graph_id or sorted(
        node.node_id for node in graph.nodes
    ) != contract.node_ids:
        raise ValueError("frozen DAG identity differs from design contract")
    analysis = BlueprintAnalysis.model_validate_json(
        (root / contract.blueprint_analysis_path).read_text(encoding="utf-8")
    )
    if contract.metric_layout_spec_path:
        metric_layout = MetricLayoutSpec.model_validate_json(
            (root / contract.metric_layout_spec_path).read_text(encoding="utf-8")
        )
        if metric_layout.source_blueprint_sha256 != contract.blueprint_sha256:
            raise ValueError("frozen metric layout references a different blueprint hash")
    return contract, graph, analysis


def validate_repair_plan_against_contract(
    contract_path: Path,
    repair_plan: Any,
) -> None:
    """Reject version-local repairs that attempt to rewrite frozen DAG topology."""

    contract, graph, _analysis = verify_case_design_contract(contract_path)
    payload = (
        repair_plan.model_dump(mode="json")
        if hasattr(repair_plan, "model_dump")
        else repair_plan
    )
    if not isinstance(payload, dict) or not isinstance(payload.get("steps"), list):
        raise ValueError("repair plan must contain a steps array")
    known_entities = {node.entity_id for node in graph.nodes if node.entity_id}
    topology_keys = {
        "add_node",
        "remove_node",
        "node_id",
        "nodes",
        "depends_on",
        "dependencies",
        "dependency_graph",
        "graph_id",
        "recompile_dag",
    }
    metric_pose_keys = {
        "metric_layout_spec",
        "center_xy_m",
        "yaw_deg",
        "footprint_m",
        "zone_polygon_xy_m",
        "route_polygon_xy_m",
        "robot_start_xy_m",
        "keep_out_regions",
        "translation",
        "rotation_wxyz",
    }

    def nested_keys(value: Any) -> set[str]:
        if isinstance(value, dict):
            mapping_keys = {str(key) for key in value}
            for child in value.values():
                mapping_keys.update(nested_keys(child))
            return mapping_keys
        if isinstance(value, list):
            list_keys: set[str] = set()
            for child in value:
                list_keys.update(nested_keys(child))
            return list_keys
        return set()
    for index, step in enumerate(payload["steps"]):
        if not isinstance(step, dict):
            raise ValueError(f"repair step {index} must be an object")
        unknown = set(step.get("entity_ids") or []) - known_entities
        if unknown:
            raise ValueError(
                f"repair step {index} references entities outside frozen DAG: "
                + ", ".join(sorted(unknown))
            )
        parameters = step.get("parameters") or {}
        if not isinstance(parameters, dict):
            raise ValueError(f"repair step {index} parameters must be an object")
        forbidden_keys = topology_keys | (
            metric_pose_keys if contract.metric_layout_spec_path else set()
        )
        forbidden = forbidden_keys & nested_keys(parameters)
        if forbidden:
            target = (
                "frozen DAG topology"
                if forbidden <= topology_keys
                else "frozen design geometry/topology"
            )
            raise ValueError(
                f"repair step {index} attempts to mutate {target}: "
                + ", ".join(sorted(forbidden))
            )
