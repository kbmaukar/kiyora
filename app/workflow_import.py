from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath
from typing import Any, Literal

ImportFormat = Literal["api", "ui"]
InputKind = Literal["image", "video", "audio", "mask"]


class WorkflowImportError(ValueError):
    def __init__(
        self,
        message: str,
        *,
        code: str,
        details: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(message)
        self.code = code
        self.details = details or {}


@dataclass(frozen=True)
class ImportDiagnostic:
    code: str
    message: str
    node_id: str | None = None
    severity: Literal["error", "warning"] = "error"

    def as_dict(self) -> dict[str, Any]:
        return {
            "code": self.code,
            "severity": self.severity,
            "message": self.message,
            "node_id": self.node_id,
        }


@dataclass(frozen=True)
class WorkflowInput:
    id: str
    node_id: str
    name: str
    kind: InputKind
    required: bool = True

    def as_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "node_id": self.node_id,
            "name": self.name,
            "kind": self.kind,
            "required": self.required,
        }


@dataclass(frozen=True)
class WorkflowImport:
    format: ImportFormat
    graph: dict[str, dict[str, Any]]
    inputs: tuple[WorkflowInput, ...]
    nodes: tuple[str, ...]
    diagnostics: tuple[ImportDiagnostic, ...] = field(default_factory=tuple)
    overlay_handoff: dict[str, Any] = field(default_factory=lambda: {
        "enabled": False,
        "executable": False,
        "install_requested": False,
        "requires_server_policy": True,
        "requires_profile_validation": True,
    })

    def as_dict(self) -> dict[str, Any]:
        return {
            "format": self.format,
            "graph": self.graph,
            "inputs": [item.as_dict() for item in self.inputs],
            "node_count": len(self.nodes),
            "nodes": list(self.nodes),
            "diagnostics": [item.as_dict() for item in self.diagnostics],
            "overlay_handoff": dict(self.overlay_handoff),
        }


@dataclass(frozen=True)
class OverlayWorkflowCandidate:
    profile: dict[str, Any]
    workflow: dict[str, dict[str, Any]]
    validation: dict[str, Any]

    def as_dict(self) -> dict[str, Any]:
        return {
            "profile": dict(self.profile),
            "workflow": self.workflow,
            "validation": dict(self.validation),
            "enabled": False,
            "executable": False,
            "install_requested": False,
        }


def overlay_candidate(
    imported: WorkflowImport,
    *,
    profile_id: str | None = None,
    name: str,
    kind: str = "image",
    description: str = "",
    rating: str = "public",
    id: str | None = None,
) -> OverlayWorkflowCandidate:
    identifier = (profile_id or id or "").strip()
    label = (name or "").strip()
    selected_kind = (kind or "").strip()
    selected_rating = (rating or "").strip()
    if not identifier or not label:
        raise WorkflowImportError(
            "Overlay profile id and name are required.",
            code="OVERLAY_PROFILE_INVALID",
        )
    if selected_kind not in {"image", "video"}:
        raise WorkflowImportError(
            f"Unsupported overlay profile kind: {selected_kind or 'empty'}",
            code="OVERLAY_PROFILE_KIND_UNSUPPORTED",
        )
    if selected_rating not in {"public", "sfw", "nsfw"}:
        raise WorkflowImportError(
            f"Unsupported overlay rating: {selected_rating or 'empty'}",
            code="OVERLAY_PROFILE_RATING_UNSUPPORTED",
        )
    blockers = [
        item.as_dict()
        for item in imported.diagnostics
        if item.severity == "error"
    ]
    input_spec = None
    detected_input_targets = [
        item.as_dict() for item in imported.inputs
    ]
    if len(imported.inputs) == 1:
        item = imported.inputs[0]
        input_spec = {
            "kind": item.kind,
            "node": item.node_id,
            "input": item.name,
        }
    elif len(imported.inputs) > 1:
        kinds = sorted({item.kind for item in imported.inputs})
        blockers.append({
            "code": "OVERLAY_INPUT_MAPPING_UNSUPPORTED",
            "severity": "error",
            "message": (
                "Multiple or mixed loader targets cannot be represented by "
                "the existing workflow profile input schema."
            ),
            "node_id": None,
            "kinds": kinds,
        })
    model_references = _model_references(imported.graph)
    profile = {
        "id": identifier,
        "name": label,
        "description": description.strip(),
        "kind": selected_kind,
        "rating": selected_rating,
        "origin": "overlay",
        "enabled": False,
        "requires_models": model_references["requirements"],
        "input": input_spec,
    }
    return OverlayWorkflowCandidate(
        profile=profile,
        workflow=imported.graph,
        validation={
            "graph_valid": not blockers,
            "ready_for_server_validation": not blockers,
            "ready_for_enable": False,
            "blocked": bool(blockers),
            "blockers": blockers,
            "requires_server_rating_policy": True,
            "requires_profile_validation": True,
            "requires_model_validation": True,
            "requires_explicit_enable": True,
            "input_mapping": {
                "supported": len(imported.inputs) <= 1,
                "detected_targets": detected_input_targets,
                "blocker_code": (
                    "OVERLAY_INPUT_MAPPING_UNSUPPORTED"
                    if len(imported.inputs) > 1
                    else None
                ),
            },
            "models": model_references,
        },
    )


_MODEL_INPUTS = {
    "CheckpointLoaderSimple": {"ckpt_name": "checkpoint"},
    "CheckpointLoader": {"ckpt_name": "checkpoint"},
    "VAELoader": {"vae_name": "vae"},
    "UNETLoader": {"unet_name": "unet"},
    "CLIPLoader": {"clip_name": "clip"},
    "DualCLIPLoader": {"clip_name1": "clip", "clip_name2": "clip"},
    "LoraLoader": {"lora_name": "lora"},
    "LoraLoaderModelOnly": {"lora_name": "lora"},
    "UpscaleModelLoader": {"model_name": "upscale"},
}


def _model_references(
    graph: dict[str, dict[str, Any]],
) -> dict[str, Any]:
    references: list[dict[str, Any]] = []
    requirements: list[str] = []
    for node_id, node in graph.items():
        inputs = node.get("inputs") or {}
        class_spec = _MODEL_INPUTS.get(node["class_type"], {})
        for input_name, model_kind in class_spec.items():
            value = inputs.get(input_name)
            if not isinstance(value, str) or not value.strip():
                continue
            reference = {
                "node_id": node_id,
                "input": input_name,
                "kind": model_kind,
                "value": value,
                "resolution": "unresolved",
            }
            relative, reason = _model_requirement_path(model_kind, value)
            if relative and relative not in requirements:
                requirements.append(relative)
            if relative:
                reference["resolution"] = "path"
                reference["requirement"] = relative
            else:
                reference["resolution_reason"] = reason
            references.append(reference)
    return {
        "references": references,
        "requirements": requirements,
        "resolution": "unresolved",
        "server_validation_required": True,
    }


def _model_requirement_path(
    kind: str,
    value: str,
) -> tuple[str | None, str | None]:
    directories = {
        "checkpoint": "checkpoints",
        "vae": "vae",
        "unet": "diffusion_models",
        "clip": "clip",
        "lora": "loras",
        "upscale": "upscale_models",
    }
    directory = directories.get(kind)
    if directory is None:
        return None, f"Unknown model kind alias: {kind}"
    safe = _safe_model_relative_path(value)
    if safe is None:
        return None, "Unsafe or noncanonical loader path."
    if kind == "clip":
        return None, "CLIP loader directory aliases require authoritative metadata."
    return f"{directory}/{safe}", None


def _safe_model_relative_path(value: str) -> str | None:
    text = value
    reserved = {
        "CON", "PRN", "AUX", "NUL",
        *(f"COM{number}" for number in range(1, 10)),
        *(f"LPT{number}" for number in range(1, 10)),
    }
    invalid_chars = set('<>:"|?*')
    if (
        not text
        or "\\" in text
        or text.startswith("/")
        or "//" in text
        or text.endswith("/")
        or any(ord(char) < 32 for char in text)
    ):
        return None
    parts = text.split("/")
    if (
        text != text.strip()
        or not parts
        or any(part in {"", ".", ".."} for part in parts)
        or any(
            part.endswith((" ", "."))
            or part.split(".", 1)[0].upper() in reserved
            or any(char in invalid_chars for char in part)
            for part in parts
        )
    ):
        return None
    path = PurePosixPath(text)
    if path.as_posix() != text:
        return None
    return text


_INPUT_CLASSES: dict[str, tuple[InputKind, tuple[str, ...]]] = {
    "LoadImage": ("image", ("image",)),
    "LoadImageMask": ("mask", ("image", "mask")),
    "LoadImageOutput": ("image", ("image",)),
    "VHS_LoadVideo": ("video", ("video", "video_path")),
    "VHS_LoadVideoPath": ("video", ("video_path", "video")),
    "LoadVideo": ("video", ("video", "video_path")),
    "LoadAudio": ("audio", ("audio", "audio_path")),
}


def import_workflow(
    source: str | Path | dict[str, Any],
    node_definitions: dict[str, Any],
) -> WorkflowImport:
    """Validate a Comfy API/UI workflow without executing or installing it."""
    raw = _load_source(source)
    definitions = _validate_node_definitions(node_definitions)
    detected = _detect_format(raw)
    graph = (
        _validate_api_graph(raw, definitions)
        if detected == "api"
        else _convert_ui_graph(raw, definitions)
    )
    graph = _validate_api_graph(graph, definitions)
    inputs = tuple(_detect_inputs(graph, definitions))
    diagnostics = tuple(_graph_warnings(graph, definitions, inputs))
    return WorkflowImport(
        format=detected,
        graph=graph,
        inputs=inputs,
        nodes=tuple(sorted(graph, key=_node_sort_key)),
        diagnostics=diagnostics,
    )


def _load_source(source: str | Path | dict[str, Any]) -> dict[str, Any]:
    if isinstance(source, dict):
        raw = source
    elif isinstance(source, Path):
        try:
            raw = json.loads(source.read_text(encoding="utf-8"))
        except OSError as exc:
            raise WorkflowImportError(
                f"Could not read workflow: {exc}",
                code="WORKFLOW_READ_FAILED",
            ) from exc
        except json.JSONDecodeError as exc:
            raise WorkflowImportError(
                f"Workflow JSON is malformed at line {exc.lineno}, column {exc.colno}.",
                code="WORKFLOW_JSON_MALFORMED",
            ) from exc
    elif isinstance(source, str):
        try:
            raw = json.loads(source)
        except json.JSONDecodeError as exc:
            raise WorkflowImportError(
                f"Workflow JSON is malformed at line {exc.lineno}, column {exc.colno}.",
                code="WORKFLOW_JSON_MALFORMED",
            ) from exc
    else:
        raise WorkflowImportError(
            "Workflow root must be a JSON object.",
            code="WORKFLOW_ROOT_INVALID",
        )
    if not isinstance(raw, dict):
        raise WorkflowImportError(
            "Workflow root must be a JSON object.",
            code="WORKFLOW_ROOT_INVALID",
        )
    return raw


def _validate_node_definitions(node_definitions: dict[str, Any]) -> dict[str, Any]:
    if not isinstance(node_definitions, dict):
        raise WorkflowImportError(
            "Runtime node definitions must be an object.",
            code="NODE_DEFINITIONS_INVALID",
        )
    for name, definition in node_definitions.items():
        if not isinstance(name, str) or not isinstance(definition, dict):
            raise WorkflowImportError(
                "Runtime node definitions must map node class names to objects.",
                code="NODE_DEFINITIONS_INVALID",
            )
    return node_definitions


def _detect_format(raw: dict[str, Any]) -> ImportFormat:
    if "nodes" in raw and "links" in raw:
        return "ui"
    if not raw:
        raise WorkflowImportError(
            "Workflow graph is empty.",
            code="WORKFLOW_GRAPH_EMPTY",
        )
    if all(
        isinstance(node, dict) and isinstance(node.get("class_type"), str)
        for node in raw.values()
    ):
        return "api"
    raise WorkflowImportError(
        "Workflow is neither a recognized Comfy API graph nor a supported UI graph.",
        code="WORKFLOW_FORMAT_UNSUPPORTED",
    )


def _validate_api_graph(
    raw: dict[str, Any],
    definitions: dict[str, Any],
) -> dict[str, dict[str, Any]]:
    if not raw:
        raise WorkflowImportError(
            "Workflow graph is empty.",
            code="WORKFLOW_GRAPH_EMPTY",
        )
    graph: dict[str, dict[str, Any]] = {}
    missing: list[ImportDiagnostic] = []
    for node_id, node in raw.items():
        identifier = str(node_id)
        if not identifier or not isinstance(node, dict):
            raise WorkflowImportError(
                f"Node {identifier!r} is not an object.",
                code="WORKFLOW_NODE_INVALID",
                details={"node_id": identifier},
            )
        class_type = node.get("class_type")
        inputs = node.get("inputs", {})
        if not isinstance(class_type, str) or not class_type:
            raise WorkflowImportError(
                f"Node {identifier} has no class_type.",
                code="WORKFLOW_CLASS_MISSING",
                details={"node_id": identifier},
            )
        if not isinstance(inputs, dict):
            raise WorkflowImportError(
                f"Node {identifier} inputs must be an object.",
                code="WORKFLOW_INPUTS_INVALID",
                details={"node_id": identifier},
            )
        if class_type not in definitions:
            missing.append(ImportDiagnostic(
                "NODE_TYPE_MISSING",
                f"Runtime does not define node class {class_type}.",
                identifier,
            ))
        graph[identifier] = {
            "class_type": class_type,
            "inputs": dict(inputs),
        }
    if missing:
        missing_text = "; ".join(item.message for item in missing)
        raise WorkflowImportError(
            missing_text,
            code="WORKFLOW_NODES_MISSING",
            details={"diagnostics": [item.as_dict() for item in missing]},
        )
    for node_id, node in graph.items():
        for input_name, value in node["inputs"].items():
            if (
                isinstance(value, list)
                and len(value) == 2
                and str(value[0]) in graph
                and not (
                    isinstance(value[1], int)
                    and not isinstance(value[1], bool)
                    and value[1] >= 0
                )
            ):
                raise WorkflowImportError(
                    f"Node {node_id} input {input_name} has invalid link slot "
                    f"{value[1]!r}.",
                    code="WORKFLOW_LINK_SLOT_INVALID",
                    details={
                        "node_id": node_id,
                        "input": input_name,
                        "source_node_id": str(value[0]),
                    },
                )
            link = _api_link(value)
            if link is None:
                continue
            source_id, source_slot = link
            source_id = str(source_id)
            if source_id not in graph:
                raise WorkflowImportError(
                    f"Node {node_id} input {input_name} references missing node "
                    f"{source_id}.",
                    code="WORKFLOW_LINK_TARGET_MISSING",
                    details={
                        "node_id": node_id,
                        "input": input_name,
                        "source_node_id": source_id,
                    },
                )
            source_definition = definitions[graph[source_id]["class_type"]]
            output_names = source_definition.get("output") or []
            if isinstance(output_names, list) and source_slot >= len(output_names):
                raise WorkflowImportError(
                    f"Node {node_id} input {input_name} references invalid output "
                    f"slot {value[1]} on node {source_id}.",
                    code="WORKFLOW_LINK_SLOT_INVALID",
                    details={
                        "node_id": node_id,
                        "input": input_name,
                        "source_node_id": source_id,
                        "source_slot": source_slot,
                    },
                )
            target_declaration = _input_declaration(
                definitions[node["class_type"]],
                input_name,
            )
            target_type = (
                str(target_declaration[0]).upper()
                if isinstance(target_declaration, list)
                and target_declaration
                else None
            )
            source_types = source_definition.get("output") or []
            source_type = (
                str(source_types[source_slot]).upper()
                if isinstance(source_types, list)
                and 0 <= source_slot < len(source_types)
                else None
            )
            if not source_type or not target_type:
                raise WorkflowImportError(
                    f"Could not validate socket type for node {node_id} input "
                    f"{input_name}; unsupported without runtime type metadata.",
                    code="WORKFLOW_SOCKET_TYPE_UNSUPPORTED",
                    details={
                        "node_id": node_id,
                        "input": input_name,
                        "source_node_id": source_id,
                        "source_slot": source_slot,
                    },
                )
            if not _socket_types_compatible(source_type, target_type):
                raise WorkflowImportError(
                    f"Node {source_id} output {source_type} is incompatible with "
                    f"node {node_id} input {input_name} ({target_type}).",
                    code="WORKFLOW_SOCKET_TYPE_MISMATCH",
                    details={
                        "node_id": node_id,
                        "input": input_name,
                        "target_type": target_type,
                        "source_node_id": source_id,
                        "source_slot": source_slot,
                        "source_type": source_type,
                    },
                )
    _validate_acyclic(graph)
    return graph


def _validate_acyclic(graph: dict[str, dict[str, Any]]) -> None:
    visiting: set[str] = set()
    visited: set[str] = set()

    def visit(node_id: str) -> None:
        if node_id in visited:
            return
        if node_id in visiting:
            raise WorkflowImportError(
                f"Workflow contains a graph cycle at node {node_id}.",
                code="WORKFLOW_GRAPH_CYCLE",
                details={"node_id": node_id},
            )
        visiting.add(node_id)
        for value in graph[node_id]["inputs"].values():
            link = _api_link(value)
            if link is not None:
                source_id = str(link[0])
                if source_id in graph:
                    visit(source_id)
        visiting.remove(node_id)
        visited.add(node_id)

    for identifier in graph:
        visit(identifier)


def _api_link(value: Any) -> tuple[str | int, int] | None:
    if not isinstance(value, list) or len(value) != 2:
        return None
    node_id, slot = value
    if (
        isinstance(node_id, (str, int))
        and not isinstance(node_id, bool)
        and isinstance(slot, int)
        and not isinstance(slot, bool)
        and slot >= 0
    ):
        return node_id, slot
    return None


def _socket_types_compatible(source: str, target: str) -> bool:
    source_values = {source} if "|" not in source else set(source.split("|"))
    target_values = {target} if "|" not in target else set(target.split("|"))
    if "*" in source_values or "*" in target_values:
        return True
    return bool(source_values & target_values)


def _convert_ui_graph(
    raw: dict[str, Any],
    definitions: dict[str, Any],
) -> dict[str, dict[str, Any]]:
    nodes = raw.get("nodes")
    links = raw.get("links")
    if not isinstance(nodes, list) or not isinstance(links, list):
        raise WorkflowImportError(
            "UI workflow requires nodes and links arrays.",
            code="WORKFLOW_UI_STRUCTURE_INVALID",
        )
    if not nodes:
        raise WorkflowImportError(
            "Workflow graph is empty.",
            code="WORKFLOW_GRAPH_EMPTY",
        )
    source_by_link: dict[int, tuple[str, int]] = {}
    target_by_link: dict[int, tuple[str, str]] = {}
    ui_nodes: dict[str, dict[str, Any]] = {}
    linked_input_ids: set[tuple[str, str]] = set()
    descriptor_links: dict[int, tuple[str, int, str]] = {}
    link_ids: list[int] = []
    for link in links:
        if (
            isinstance(link, list)
            and len(link) > 0
            and isinstance(link[0], int)
        ):
            link_ids.append(link[0])
    if len(link_ids) != len(set(link_ids)):
        duplicate = next(
            link_id for link_id in link_ids
            if link_ids.count(link_id) > 1
        )
        raise WorkflowImportError(
            f"UI link id {duplicate} is duplicated.",
            code="WORKFLOW_UI_LINK_DUPLICATE",
            details={"link_id": duplicate},
        )
    for node in nodes:
        if not isinstance(node, dict):
            raise WorkflowImportError(
                "Every UI node must be an object.",
                code="WORKFLOW_UI_NODE_INVALID",
            )
        node_id = node.get("id")
        class_type = node.get("type")
        if not isinstance(node_id, (str, int)) or not isinstance(class_type, str):
            raise WorkflowImportError(
                "UI node must have id and type.",
                code="WORKFLOW_UI_NODE_INVALID",
            )
        identifier = str(node_id)
        if identifier in ui_nodes:
            raise WorkflowImportError(
                f"UI node id {identifier} is duplicated.",
                code="WORKFLOW_UI_NODE_DUPLICATE",
                details={"node_id": identifier},
            )
        if class_type not in definitions:
            raise WorkflowImportError(
                f"Runtime does not define node class {class_type}.",
                code="WORKFLOW_NODES_MISSING",
                details={
                    "diagnostics": [
                        ImportDiagnostic(
                            "NODE_TYPE_MISSING",
                            f"Runtime does not define node class {class_type}.",
                            identifier,
                        ).as_dict()
                    ]
                },
            )
        ui_nodes[identifier] = node
        mode = node.get("mode", 0)
        if not isinstance(mode, int) or isinstance(mode, bool) or mode != 0:
            raise WorkflowImportError(
                f"UI node {identifier} has unsupported mode {mode!r}; "
                "bypassed/non-executing modes cannot be imported.",
                code="WORKFLOW_UI_MODE_UNSUPPORTED",
                details={"node_id": identifier, "mode": mode},
            )
        ui_inputs = node.get("inputs") or []
        if not isinstance(ui_inputs, list):
            raise WorkflowImportError(
                f"UI node {identifier} inputs are malformed.",
                code="WORKFLOW_UI_NODE_INVALID",
                details={"node_id": identifier},
            )
        for slot, descriptor in enumerate(ui_inputs):
            if not isinstance(descriptor, dict):
                raise WorkflowImportError(
                    f"UI node {identifier} input descriptor {slot} is malformed.",
                    code="WORKFLOW_UI_NODE_INVALID",
                    details={"node_id": identifier, "slot": slot},
                )
            name = descriptor.get("name")
            if not isinstance(name, str):
                raise WorkflowImportError(
                    f"UI node {identifier} input descriptor {slot} has no name.",
                    code="WORKFLOW_UI_NODE_INVALID",
                    details={"node_id": identifier, "slot": slot},
                )
            link_id = descriptor.get("link")
            if link_id is not None and (
                not isinstance(link_id, int)
                or isinstance(link_id, bool)
            ):
                raise WorkflowImportError(
                    f"UI node {identifier} input {name} has invalid link id.",
                    code="WORKFLOW_UI_LINK_INVALID",
                    details={"node_id": identifier, "input": name},
                )
            if link_id is not None:
                if link_id in descriptor_links:
                    raise WorkflowImportError(
                        f"UI link id {link_id} is referenced by multiple input "
                        "descriptors.",
                        code="WORKFLOW_UI_LINK_DUPLICATE_TARGET",
                        details={"link_id": link_id},
                    )
                descriptor_links[link_id] = (identifier, slot, name)

    for link in links:
        if (
            not isinstance(link, list)
            or len(link) < 5
            or not isinstance(link[0], int)
            or not isinstance(link[1], (str, int))
            or not isinstance(link[2], int)
            or not isinstance(link[3], (str, int))
            or not isinstance(link[4], int)
        ):
            raise WorkflowImportError(
                "UI link entries must be [link_id, source_id, source_slot, "
                "target_id, target_slot, ...].",
                code="WORKFLOW_UI_LINK_INVALID",
            )
        link_id, source_id, source_slot, target_id, target_slot = link[:5]
        source_by_link[link_id] = (str(source_id), source_slot)
        target_node = ui_nodes.get(str(target_id))
        if target_node is None or str(source_id) not in ui_nodes:
            raise WorkflowImportError(
                f"UI link {link_id} references a missing node.",
                code="WORKFLOW_LINK_TARGET_MISSING",
            )
        target_inputs = target_node.get("inputs") or []
        if not isinstance(target_inputs, list):
            raise WorkflowImportError(
                f"UI node {target_id} inputs are malformed.",
                code="WORKFLOW_UI_NODE_INVALID",
                details={"node_id": str(target_id)},
            )
        definition = definitions[str(target_node["type"])]
        if not 0 <= target_slot < len(target_inputs):
            raise WorkflowImportError(
                f"UI link {link_id} target slot {target_slot} is not present "
                f"in the node descriptor list.",
                code="WORKFLOW_UI_LINK_UNSUPPORTED",
                details={"node_id": str(target_id), "link_id": link_id},
            )
        descriptor = target_inputs[target_slot]
        if not isinstance(descriptor, dict):
            raise WorkflowImportError(
                f"UI node {target_id} descriptor {target_slot} is malformed.",
                code="WORKFLOW_UI_NODE_INVALID",
                details={"node_id": str(target_id), "slot": target_slot},
            )
        target_name = descriptor.get("name")
        if not isinstance(target_name, str) or target_name not in {
            *_ordered_input_names(definition)
        }:
            raise WorkflowImportError(
                f"UI node {target_id} descriptor name {target_name!r} is not "
                "declared by the runtime.",
                code="WORKFLOW_UI_LINK_UNSUPPORTED",
                details={"node_id": str(target_id), "link_id": link_id},
            )
        declaration = _input_declaration(definition, target_name)
        runtime_type = (
            str(declaration[0]).upper()
            if isinstance(declaration, list) and declaration
            else None
        )
        descriptor_type = str(descriptor.get("type") or "").upper()
        if runtime_type is None or runtime_type != descriptor_type:
            raise WorkflowImportError(
                f"UI link {link_id} descriptor type {descriptor_type!r} "
                f"disagrees with runtime type {runtime_type!r} for {target_name}.",
                code="WORKFLOW_UI_LINK_METADATA_MISMATCH",
                details={
                    "node_id": str(target_id),
                    "link_id": link_id,
                    "expected_name": target_name,
                    "expected_type": runtime_type,
                },
            )
        target_key = (str(target_id), target_name)
        if target_key in linked_input_ids:
            raise WorkflowImportError(
                f"Multiple UI links target node {target_id} input {target_name}.",
                code="WORKFLOW_UI_LINK_DUPLICATE_TARGET",
                details={
                    "node_id": str(target_id),
                    "input": target_name,
                },
            )
        linked_input_ids.add(target_key)
        if descriptor.get("link") != link_id:
            raise WorkflowImportError(
                f"UI link {link_id} does not match node {target_id} descriptor "
                f"slot {target_slot}.",
                code="WORKFLOW_UI_LINK_METADATA_MISMATCH",
                details={
                    "node_id": str(target_id),
                    "link_id": link_id,
                    "expected_name": target_name,
                },
            )
        if descriptor_links.get(link_id) != (
            str(target_id),
            target_slot,
            target_name,
        ):
            raise WorkflowImportError(
                f"UI link {link_id} has conflicting descriptor metadata.",
                code="WORKFLOW_UI_LINK_METADATA_MISMATCH",
                details={
                    "node_id": str(target_id),
                    "link_id": link_id,
                    "expected_name": target_name,
                },
            )
        target_by_link[link_id] = (str(target_id), target_name)

    for link_id, (node_id, _slot, name) in descriptor_links.items():
        target = target_by_link.get(link_id)
        if target is None or target != (node_id, name):
            raise WorkflowImportError(
                f"UI node {node_id} input {name} declares link {link_id} "
                "but no matching link record exists.",
                code="WORKFLOW_UI_LINK_REFERENCE_MISSING",
                details={"node_id": node_id, "input": name, "link_id": link_id},
            )

    graph: dict[str, dict[str, Any]] = {}
    for node_id, node in ui_nodes.items():
        definition = definitions[str(node["type"])]
        values = _ui_widget_values(
            node,
            definition,
            {
                input_name
                for target_id, input_name in target_by_link.values()
                if target_id == node_id
            },
        )
        inputs: dict[str, Any] = values
        for link_id, (target_id, input_name) in target_by_link.items():
            if target_id == node_id:
                inputs[input_name] = list(source_by_link[link_id])
        graph[node_id] = {"class_type": str(node["type"]), "inputs": inputs}
    return graph


def _input_name_by_slot(definition: dict[str, Any], slot: int) -> str | None:
    ordered = _ordered_input_names(definition)
    return ordered[slot] if 0 <= slot < len(ordered) else None


def _ui_widget_values(
    node: dict[str, Any],
    definition: dict[str, Any],
    linked_inputs: set[str],
) -> dict[str, Any]:
    widgets = node.get("widgets_values") or []
    if not isinstance(widgets, list):
        raise WorkflowImportError(
            f"UI node {node.get('id')} widgets_values is malformed.",
            code="WORKFLOW_UI_WIDGETS_INVALID",
            details={"node_id": str(node.get("id"))},
        )
    required = _ordered_widget_names(definition)
    widget_names = [name for name in required if name not in linked_inputs]
    if len(widgets) != len(widget_names):
        raise WorkflowImportError(
            f"UI node {node.get('id')} widget count does not match the runtime "
            "definition's widget inputs.",
            code="WORKFLOW_UI_WIDGETS_UNSUPPORTED",
            details={"node_id": str(node.get("id"))},
        )
    values = dict(zip(widget_names, widgets, strict=False))
    _validate_widget_types(node, definition, values)
    return values


def _validate_widget_types(
    node: dict[str, Any],
    definition: dict[str, Any],
    values: dict[str, Any],
) -> None:
    for name, value in values.items():
        declaration = _input_declaration(definition, name)
        if not isinstance(declaration, list) or not declaration:
            raise WorkflowImportError(
                f"UI widget {name} on node {node.get('id')} has no runtime type.",
                code="WORKFLOW_UI_WIDGET_TYPE_UNSUPPORTED",
                details={"node_id": str(node.get("id")), "input": name},
            )
        declared_type_raw = declaration[0]
        declared_type = str(declared_type_raw).upper()
        enum_values = (
            [str(item) for item in declared_type_raw]
            if isinstance(declared_type_raw, list)
            and all(isinstance(item, (str, int, float)) for item in declared_type_raw)
            else None
        )
        valid = {
            "INT": isinstance(value, int) and not isinstance(value, bool),
            "FLOAT": (
                isinstance(value, (int, float))
                and not isinstance(value, bool)
            ),
            "STRING": isinstance(value, str),
            "BOOLEAN": isinstance(value, bool),
            "COMBO": isinstance(value, str),
        }.get(declared_type, True)
        if enum_values is not None:
            valid = str(value) in enum_values
        if not valid:
            raise WorkflowImportError(
                f"UI widget {name} on node {node.get('id')} does not match "
                f"runtime type {declared_type}.",
                code="WORKFLOW_UI_WIDGET_TYPE_INVALID",
                details={
                    "node_id": str(node.get("id")),
                    "input": name,
                    "expected_type": declared_type,
                },
            )


def _input_declaration(
    definition: dict[str, Any],
    name: str,
) -> Any:
    spec = definition.get("input") or {}
    for category in ("required", "optional"):
        items = spec.get(category) or {}
        if isinstance(items, dict) and name in items:
            return items[name]
    return None


def _ordered_input_names(definition: dict[str, Any]) -> list[str]:
    spec = definition.get("input")
    if not isinstance(spec, dict):
        raise WorkflowImportError(
            "Runtime node definition has no input mapping.",
            code="NODE_DEFINITION_INPUTS_UNSUPPORTED",
        )
    result: list[str] = []
    for category in ("required", "optional"):
        values = spec.get(category) or {}
        if not isinstance(values, dict):
            raise WorkflowImportError(
                "Runtime node definition input category is malformed.",
                code="NODE_DEFINITION_INPUTS_UNSUPPORTED",
            )
        result.extend(str(key) for key in values)
    return result


def _ordered_widget_names(definition: dict[str, Any]) -> list[str]:
    spec = definition.get("input") or {}
    metadata = definition.get("input_order")
    socket_types = {"IMAGE", "MASK", "MODEL", "CLIP", "VAE", "LATENT", "AUDIO", "VIDEO"}
    widgets: list[str] = []
    category_names: dict[str, list[str]] = {}
    category_order: dict[str, list[str]] = {}
    for category in ("required", "optional"):
        values = spec.get(category) or {}
        if not isinstance(values, dict):
            continue
        default_names = list(values)
        category_names[category] = default_names
        declared: Any = None
        if isinstance(metadata, dict):
            declared = metadata.get(category)
        elif isinstance(metadata, list) and category == "required":
            declared = metadata
        if declared is not None:
            if (
                not isinstance(declared, list)
                or len(declared) != len(default_names)
                or {str(item) for item in declared} != set(default_names)
                or len({str(item) for item in declared}) != len(declared)
            ):
                raise WorkflowImportError(
                    f"Runtime input_order for {category} inputs is malformed "
                    "or does not exactly cover the category.",
                    code="NODE_DEFINITION_INPUT_ORDER_INVALID",
                )
            category_order[category] = [str(item) for item in declared]
        else:
            category_order[category] = default_names
    for category in ("required", "optional"):
        values = spec.get(category) or {}
        for name, declaration in values.items():
            if not isinstance(declaration, list) or not declaration:
                continue
            declared_type = str(declaration[0]).upper()
            if declared_type in socket_types:
                continue
            declaration_options = declaration[1] if len(declaration) > 1 else {}
            force_input = (
                isinstance(declaration_options, dict)
                and declaration_options.get("forceInput") is True
            )
            if force_input or (
                declared_type not in {
                "INT", "FLOAT", "STRING", "BOOLEAN", "COMBO"
                }
                and not (
                    isinstance(declaration[0], list)
                    and declaration[0]
                )
            ):
                continue
            widgets.append(str(name))
    return [
        name
        for category in ("required", "optional")
        for name in category_order.get(category, category_names.get(category, []))
        if name in widgets
    ]


def _detect_inputs(
    graph: dict[str, dict[str, Any]],
    definitions: dict[str, Any],
) -> list[WorkflowInput]:
    found: list[WorkflowInput] = []
    for node_id, node in graph.items():
        class_type = node["class_type"]
        spec = _INPUT_CLASSES.get(class_type)
        if spec is None:
            continue
        kind, candidates = spec
        runtime_inputs = set(_ordered_input_names(definitions[class_type]))
        name = next(
            (candidate for candidate in candidates if candidate in runtime_inputs),
            None,
        )
        if name is None:
            continue
        found.append(WorkflowInput(
            id=f"{node_id}:{name}",
            node_id=node_id,
            name=name,
            kind=kind,
        ))
    return sorted(
        found,
        key=lambda item: (*_node_sort_key(item.node_id), item.name),
    )


def _graph_warnings(
    graph: dict[str, dict[str, Any]],
    definitions: dict[str, Any],
    inputs: tuple[WorkflowInput, ...],
) -> list[ImportDiagnostic]:
    diagnostics: list[ImportDiagnostic] = []
    for node_id, node in graph.items():
        definition = definitions[node["class_type"]]
        required = (definition.get("input") or {}).get("required") or {}
        if not isinstance(required, dict):
            continue
        for name in required:
            if name not in node["inputs"]:
                diagnostics.append(ImportDiagnostic(
                    "NODE_INPUT_UNBOUND",
                    f"Node {node_id} required input {name} is unbound.",
                    node_id,
                    "warning",
                ))
    if not inputs:
        diagnostics.append(ImportDiagnostic(
            "WORKFLOW_INPUTS_NONE",
            "No supported media input node was detected.",
            severity="warning",
        ))
    return diagnostics


def _node_sort_key(value: str) -> tuple[int, int | str]:
    return (0, int(value)) if value.isdigit() else (1, value)
