from __future__ import annotations

import io
import uuid
from contextlib import suppress
from pathlib import Path
from typing import Any

from PIL import Image, ImageOps

from . import config
from .editor_contract import CANDIDATE_PROFILE as CANDIDATE_PROFILE
from .editor_contract import (
    EditorContractError,
    validate_editor_request,
)
from .workflows import Profile, WorkflowError

LATENT_MULTIPLE = 8
REQUIRED_NODE_TYPES = frozenset({
    "CheckpointLoaderSimple",
    "LoadImage",
    "LoadImageMask",
    "LoraLoader",
    "CLIPTextEncode",
    "VAEEncodeForInpaint",
    "KSampler",
    "VAEDecode",
    "SaveImage",
})


def _editor_error(code: str, detail: str, field: str) -> EditorContractError:
    return EditorContractError(422, code, detail, field)


def validate_request_inputs(
    request: dict[str, Any],
    uploads: dict[str, dict[str, Any]],
) -> dict[str, Any]:
    paths = {
        upload_id: record["path"]
        for upload_id, record in uploads.items()
        if isinstance(record, dict) and isinstance(record.get("path"), str)
    }
    normalized = validate_editor_request(request, uploads=paths)
    if normalized["operation"] != "inpaint":
        raise _editor_error(
            "EDITOR_OPERATION_NOT_AVAILABLE",
            "This profile currently supports inpaint only",
            "editor.operation",
        )
    source = normalized["source"]
    mask = normalized["mask"]
    if (
        source["width"] % LATENT_MULTIPLE
        or source["height"] % LATENT_MULTIPLE
        or mask["width"] % LATENT_MULTIPLE
        or mask["height"] % LATENT_MULTIPLE
    ):
        raise _editor_error(
            "EDITOR_LATENT_ALIGNMENT_UNSUPPORTED",
            f"Image and mask dimensions must be divisible by {LATENT_MULTIPLE}",
            "editor.source.size",
        )
    return normalized


def job_request(
    *,
    contract: str | None,
    prompt: str,
    profile_id: str,
    editor: dict[str, Any],
) -> dict[str, Any]:
    return {
        "contract": contract,
        "profile": profile_id,
        "prompt": prompt,
        "editor": editor,
    }


def editor_upload_ids(editor: dict[str, Any]) -> list[str]:
    source = editor.get("source")
    mask = editor.get("mask")
    source_id = (
        source.get("upload_id")
        if isinstance(source, dict) and isinstance(source.get("upload_id"), str)
        else ""
    )
    mask_id = (
        mask.get("upload_id")
        if isinstance(mask, dict) and isinstance(mask.get("upload_id"), str)
        else ""
    )
    return [value for value in (source_id.strip(), mask_id.strip()) if value]


def editor_from_params(params: dict[str, Any]) -> dict[str, Any] | None:
    stored = params.get("editor")
    if not isinstance(stored, dict):
        return None
    source = stored.get("source")
    mask = stored.get("mask")
    geometry = stored.get("geometry")
    if not all(isinstance(item, dict) for item in (source, mask, geometry)):
        return None
    source_id = stored.get("source_upload_id")
    mask_id = stored.get("mask_upload_id")
    if not isinstance(source_id, str) or not isinstance(mask_id, str):
        return None
    return {
        "operation": stored.get("operation"),
        "source": {
            "upload_id": source_id,
            "width": source.get("width"),
            "height": source.get("height"),
        },
        "mask": {
            "upload_id": mask_id,
            "width": mask.get("width"),
            "height": mask.get("height"),
            "polarity": mask.get("polarity"),
            "coordinate_space": mask.get("coordinate_space"),
        },
        "geometry": geometry,
    }


def retry_request(params: Any) -> tuple[str, dict[str, Any]]:
    if not isinstance(params, dict):
        raise EditorContractError(
            422,
            "EDITOR_METADATA_INVALID",
            "Stored inpaint editor metadata is missing or malformed",
            "job.params.editor",
        )
    stored = params.get("editor")
    editor = editor_from_params(params)
    if not isinstance(stored, dict) or editor is None:
        raise EditorContractError(
            422,
            "EDITOR_METADATA_INVALID",
            "Stored inpaint editor metadata is missing or malformed",
            "job.params.editor",
        )
    contract = stored.get("contract")
    if not isinstance(contract, str) or not contract:
        raise EditorContractError(
            422,
            "EDITOR_METADATA_INVALID",
            "Stored inpaint editor metadata is missing or malformed",
            "job.params.editor",
        )
    return contract, editor


def _required_inputs(definitions: dict[str, Any], node_type: str) -> dict[str, Any]:
    node = definitions.get(node_type)
    if not isinstance(node, dict):
        raise WorkflowError(f"Inpaint runtime node {node_type} is malformed")
    input_spec = node.get("input")
    if not isinstance(input_spec, dict):
        raise WorkflowError(
            f"Inpaint runtime node {node_type} has a malformed input schema"
        )
    required = input_spec.get("required")
    if not isinstance(required, dict):
        raise WorkflowError(
            f"Inpaint runtime node {node_type} has a malformed required input schema"
        )
    return required


def _optional_inputs(definitions: dict[str, Any], node_type: str) -> dict[str, Any]:
    node = definitions.get(node_type)
    if not isinstance(node, dict):
        raise WorkflowError(f"Inpaint runtime node {node_type} is malformed")
    input_spec = node.get("input")
    if not isinstance(input_spec, dict):
        return {}
    optional = input_spec.get("optional")
    return optional if isinstance(optional, dict) else {}


def _socket_type(node_type: str, input_name: str, spec: Any) -> str:
    if not isinstance(spec, list) or not spec:
        raise WorkflowError(
            f"Inpaint runtime {node_type} {input_name} input is malformed"
        )
    socket_type = spec[0]
    if not isinstance(socket_type, str) or not socket_type:
        raise WorkflowError(
            f"Inpaint runtime {node_type} {input_name} input is malformed"
        )
    return socket_type


def _choice_options(spec: Any) -> list[str] | None:
    if not isinstance(spec, list) or not spec:
        return None
    if len(spec) > 1 and isinstance(spec[1], dict):
        options = spec[1].get("options")
        if isinstance(options, list) and all(
            isinstance(item, str) for item in options
        ):
            return options
    if (
        len(spec) > 1
        and isinstance(spec[1], list)
        and all(isinstance(item, str) for item in spec[1])
    ):
        return spec[1]
    return None


def require_runtime_nodes(definitions: Any) -> None:
    if not isinstance(definitions, dict):
        raise WorkflowError("Inpaint runtime returned invalid node definitions")
    missing = sorted(REQUIRED_NODE_TYPES - definitions.keys())
    if missing:
        raise WorkflowError(
            "Inpaint runtime is missing required node types: " + ", ".join(missing)
        )
    inpaint_required = _required_inputs(definitions, "VAEEncodeForInpaint")
    inpaint_optional = _optional_inputs(definitions, "VAEEncodeForInpaint")
    expected_inputs = {"pixels", "vae", "mask", "grow_mask_by"}
    available_inputs = inpaint_required.keys() | inpaint_optional.keys()
    missing_inputs = sorted(expected_inputs - available_inputs)
    if missing_inputs:
        raise WorkflowError(
            "Inpaint runtime VAEEncodeForInpaint is incompatible; missing inputs: "
            + ", ".join(missing_inputs)
        )
    for input_name, expected_type in (
        ("pixels", "IMAGE"),
        ("vae", "VAE"),
        ("mask", "MASK"),
    ):
        actual_type = _socket_type(
            "VAEEncodeForInpaint",
            input_name,
            inpaint_required.get(input_name)
            or inpaint_optional.get(input_name),
        )
        if actual_type != expected_type:
            raise WorkflowError(
                f"Inpaint runtime VAEEncodeForInpaint {input_name} input "
                f"is incompatible (expected {expected_type})"
            )
    mask_inputs = _required_inputs(definitions, "LoadImageMask")
    if "image" not in mask_inputs or "channel" not in mask_inputs:
        raise WorkflowError(
            "Inpaint runtime LoadImageMask is incompatible; "
            "image and channel inputs are required"
        )
    if _socket_type("LoadImageMask", "image", mask_inputs["image"]) != "COMBO":
        raise WorkflowError(
            "Inpaint runtime LoadImageMask image input is incompatible"
        )
    channel_type = _socket_type(
        "LoadImageMask",
        "channel",
        mask_inputs["channel"],
    )
    if channel_type != "COMBO":
        raise WorkflowError(
            "Inpaint runtime LoadImageMask channel input is incompatible"
        )
    channel_options = _choice_options(mask_inputs["channel"])
    if channel_options is None or "red" not in channel_options:
        raise WorkflowError(
            "Inpaint runtime LoadImageMask does not advertise channel red"
        )
    grow_spec = (
        inpaint_required.get("grow_mask_by")
        or inpaint_optional.get("grow_mask_by")
    )
    if _socket_type(
        "VAEEncodeForInpaint",
        "grow_mask_by",
        grow_spec,
    ) != "INT":
        raise WorkflowError(
            "Inpaint runtime VAEEncodeForInpaint grow_mask_by input is incompatible"
        )
    bounds = grow_spec[1] if len(grow_spec) > 1 else None
    if isinstance(bounds, dict):
        minimum = bounds.get("min")
        maximum = bounds.get("max")
        if (
            (isinstance(minimum, int) and minimum > 6)
            or (isinstance(maximum, int) and maximum < 6)
        ):
            raise WorkflowError(
                f"Inpaint runtime rejects grow_mask_by value 6: "
                f"advertised bounds {minimum}..{maximum}"
            )
    elif bounds is not None:
        raise WorkflowError(
            "Inpaint runtime VAEEncodeForInpaint grow_mask_by bounds are malformed"
        )


def build_workflow(
    profile: Profile,
    *,
    job_id: str,
    prompt: str,
    negative: str,
    params: dict[str, Any],
    source_filename: str,
    mask_filename: str,
) -> tuple[dict[str, Any], dict[str, Any]]:
    from .workflows import build_workflow as build_base_workflow

    workflow, values = build_base_workflow(
        profile,
        job_id,
        prompt,
        negative,
        params,
        source_filename,
    )
    mask_node = workflow.get("47")
    inpaint_node = workflow.get("46")
    if not isinstance(mask_node, dict) or not isinstance(inpaint_node, dict):
        raise WorkflowError("Inpaint candidate workflow is missing mask nodes")
    mask_node.setdefault("inputs", {})["image"] = mask_filename
    inpaint_node.setdefault("inputs", {})["mask"] = ["47", 0]
    return workflow, values


def _prepared_dir(job_id: str) -> Path:
    path = (
        config.INPUT_DIR
        / ".kiyora-editor"
        / f"{job_id}-{uuid.uuid4().hex}"
    )
    path.mkdir(parents=True, mode=0o700, exist_ok=False)
    return path


def prepare_uploads(
    job_id: str,
    *,
    source_path: str | Path,
    mask_path: str | Path,
) -> tuple[Path, Path]:
    target = _prepared_dir(job_id)
    try:
        with Image.open(source_path) as raw_source:
            source = ImageOps.exif_transpose(raw_source).convert("RGB")
        with Image.open(mask_path) as raw_mask:
            mask = ImageOps.exif_transpose(raw_mask).convert("L")
        prepared_source = target / f"source-{uuid.uuid4().hex}.png"
        prepared_mask = target / f"mask-{uuid.uuid4().hex}.png"
        source.save(prepared_source, format="PNG")
        mask.save(prepared_mask, format="PNG")
        return prepared_source, prepared_mask
    except Exception as exc:
        try:
            remove_prepared(target)
        except Exception as cleanup_exc:
            raise WorkflowError(
                f"{exc}; prepared input cleanup failed: {cleanup_exc}"
            ) from exc
        raise


def remove_prepared(directory: str | Path) -> None:
    path = Path(directory)
    for item in path.iterdir() if path.is_dir() else ():
        with suppress(FileNotFoundError):
            item.unlink()
    with suppress(FileNotFoundError):
        path.rmdir()


def composite_output(
    *,
    source_path: str | Path,
    mask_path: str | Path,
    generated: bytes,
) -> bytes:
    with Image.open(source_path) as raw_source:
        source = ImageOps.exif_transpose(raw_source).convert("RGB")
    with Image.open(mask_path) as raw_mask:
        mask = ImageOps.exif_transpose(raw_mask).convert("L")
    with Image.open(io.BytesIO(generated)) as raw_generated:
        generated_image = raw_generated.convert("RGB")
    if source.size != mask.size:
        raise WorkflowError("Inpaint source and mask dimensions no longer match")
    if generated_image.size != source.size:
        raise WorkflowError(
            "Inpaint renderer returned dimensions that do not match the source"
        )
    output = Image.composite(generated_image, source, mask)
    encoded = io.BytesIO()
    output.save(encoded, format="PNG", optimize=False)
    return encoded.getvalue()
