from __future__ import annotations

import copy
import json
from pathlib import Path

import pytest
from PIL import Image

from app.editor_contract import (
    CANDIDATE_PROFILE,
    EditorContractError,
    inspect_editor_image,
    validate_editor_request,
)

FIXTURE = Path(__file__).parent / "fixtures" / "editor_capability_contract.json"


def _fixture() -> dict:
    return json.loads(FIXTURE.read_text(encoding="utf-8"))


def _images(
    tmp_path: Path,
    *,
    source_size: tuple[int, int] = (640, 480),
    mask_size: tuple[int, int] = (640, 480),
    source_mode: str = "RGB",
    mask_mode: str = "RGB",
    mask_all_zero: bool = False,
):
    source = tmp_path / "source.png"
    source_color = (10, 20, 30, 128) if source_mode == "RGBA" else (10, 20, 30)
    Image.new(source_mode, source_size, source_color).save(source)
    mask = tmp_path / "mask.png"
    mask_image = Image.new("L", mask_size, 0)
    if not mask_all_zero:
        mask_image.paste(255, (10, 10, min(30, mask_size[0]), min(30, mask_size[1])))
    if mask_mode == "RGB":
        mask_image = mask_image.convert("RGB")
    mask_image.save(mask)
    return source, mask


def _request() -> dict:
    return copy.deepcopy(_fixture()["request"])


def test_contract_fixture_matches_offline_normalization(tmp_path):
    source, mask = _images(tmp_path)
    actual = validate_editor_request(
        _request(),
        uploads={"source-upload": source, "mask-upload": mask},
    )

    expected = _fixture()["responses"]["normalized_request"]
    assert actual == expected


@pytest.mark.parametrize(
    ("mutation", "field"),
    [
        (lambda request: request["editor"].update(operation=[]), "editor.operation"),
        (lambda request: request["editor"].update(operation={}), "editor.operation"),
        (lambda request: request["editor"].update(source=[]), "editor.source"),
        (lambda request: request["editor"].pop("geometry"), "editor.geometry"),
        (
            lambda request: request["editor"]["geometry"]["canvas"].pop("height"),
            "editor.geometry.canvas.height",
        ),
    ],
)
def test_malformed_request_structures_are_typed_before_media(
    tmp_path,
    mutation,
    field,
):
    request = _request()
    mutation(request)
    read_attempts: list[Path] = []

    class UnexpectedPath:
        def __fspath__(self):
            read_attempts.append(tmp_path / "unexpected")
            return str(tmp_path / "unexpected")

    uploads = {
        "source-upload": UnexpectedPath(),
        "mask-upload": UnexpectedPath(),
    }

    with pytest.raises(EditorContractError) as caught:
        validate_editor_request(request, uploads=uploads)

    assert caught.value.as_dict()["status"] == 422
    assert caught.value.as_dict()["error"]["code"] == "EDITOR_FIELD_INVALID"
    assert caught.value.as_dict()["error"]["field"] == field
    assert read_attempts == []


def test_non_object_request_is_a_typed_contract_error():
    with pytest.raises(EditorContractError) as caught:
        validate_editor_request([], uploads={})  # type: ignore[arg-type]

    assert caught.value.as_dict() == {
        "status": 422,
        "error": {
            "code": "EDITOR_FIELD_INVALID",
            "detail": "request must be an object",
            "field": "request",
        },
    }


@pytest.mark.parametrize("which", ["source", "mask"])
def test_over_budget_headers_are_rejected_before_pixel_transpose(
    tmp_path,
    monkeypatch,
    which,
):
    source, mask = _images(
        tmp_path,
        source_size=(1537, 2) if which == "source" else (32, 24),
        mask_size=(1537, 24) if which == "mask" else (32, 24),
    )
    request = _request()
    request["editor"]["source"].update({"width": 32, "height": 24})
    request["editor"]["mask"].update({"width": 32, "height": 24})
    request["editor"]["geometry"]["canvas"].update({"width": 32, "height": 24})
    transposed: list[bool] = []

    monkeypatch.setattr(
        "PIL.ImageOps.exif_transpose",
        lambda image: transposed.append(True) or image,
    )
    with pytest.raises(EditorContractError) as caught:
        validate_editor_request(
            request,
            uploads={"source-upload": source, "mask-upload": mask},
        )

    assert caught.value.code in {
        "EDITOR_IMAGE_TOO_LARGE",
        "EDITOR_CANVAS_TOO_LARGE",
    }
    assert transposed == []


def test_corrupt_image_headers_are_actionable_contract_errors(tmp_path):
    source, mask = _images(tmp_path)
    source.write_bytes(b"not-an-image")

    with pytest.raises(EditorContractError) as caught:
        validate_editor_request(
            _request(),
            uploads={"source-upload": source, "mask-upload": mask},
        )

    assert caught.value.as_dict() == {
        "status": 422,
        "error": {
            "code": "EDITOR_IMAGE_INVALID",
            "detail": "Upload is not a decodable image",
            "field": "editor.source.upload_id",
        },
    }


def test_oversized_png_is_rejected_before_pillow_pixel_load(
    tmp_path,
    monkeypatch,
):
    from PIL.PngImagePlugin import PngImageFile

    source = tmp_path / "oversized.png"
    Image.new("RGB", (1537, 24), (0, 0, 0)).save(source)
    loads: list[bool] = []
    original_load = PngImageFile.load

    def fail_load(image):
        loads.append(True)
        raise AssertionError("oversized PNG pixels were decoded")

    monkeypatch.setattr(PngImageFile, "load", fail_load)
    try:
        with pytest.raises(EditorContractError) as caught:
            inspect_editor_image(source, field="editor.source.upload_id")
    finally:
        monkeypatch.setattr(PngImageFile, "load", original_load)

    assert caught.value.code == "EDITOR_IMAGE_TOO_LARGE"
    assert loads == []


def test_exif_axis_swap_is_budgeted_before_pixel_transpose(
    tmp_path,
    monkeypatch,
):
    source = tmp_path / "oriented-wide.png"
    image = Image.new("RGB", (24, 1537), (0, 0, 0))
    exif = Image.Exif()
    exif[274] = 6
    image.save(source, exif=exif)
    transposed: list[bool] = []
    monkeypatch.setattr(
        "PIL.ImageOps.exif_transpose",
        lambda image: transposed.append(True) or image,
    )

    with pytest.raises(EditorContractError) as caught:
        inspect_editor_image(source, field="editor.source.upload_id")

    assert caught.value.code == "EDITOR_IMAGE_TOO_LARGE"
    assert transposed == []


def test_shipped_edit_profiles_are_not_misrepresented_as_mask_capable():
    from app.workflows import ProfileRegistry

    registry = ProfileRegistry()
    registry.reload()
    fixture_profiles = {
        item["id"]: item for item in _fixture()["profiles"]
    }

    for profile_id, expected_inputs in (
        ("sdxl_edit", 1),
        ("flux3_edit", 2),
    ):
        profile = registry.get(profile_id, check_models=False)
        assert profile.max_inputs() == expected_inputs
        assert profile.input_kind() == "image"
        node_types = {
            str(node.get("class_type") or "")
            for node in profile.workflow.values()
            if isinstance(node, dict)
        }
        assert not any("mask" in node_type.lower() for node_type in node_types)
        assert "VAEEncodeForInpaint" not in node_types
        assert fixture_profiles[profile_id]["mask_input"] is False
        assert fixture_profiles[profile_id]["editor_advertised"] is False

    candidate = fixture_profiles[CANDIDATE_PROFILE]
    sdxl = registry.get("sdxl_edit", check_models=False)
    assert candidate["runtime_basis"]["checkpoint"] in sdxl.requires_models
    assert candidate["runtime_basis"]["lora"] in sdxl.requires_models
    assert candidate["editor_advertised"] is False
    assert registry.profiles[CANDIDATE_PROFILE].enabled is False
    assert CANDIDATE_PROFILE not in {
        profile["id"] for profile in registry.public_list(mode="local")
    }


def test_exif_orientation_defines_declared_pixel_dimensions(tmp_path):
    source = tmp_path / "oriented.png"
    image = Image.new("RGB", (30, 20), (10, 20, 30))
    exif = Image.Exif()
    exif[274] = 6
    image.save(source, exif=exif)
    mask = tmp_path / "mask.png"
    Image.new("L", (20, 30), 0).resize((20, 30)).save(mask)
    Image.eval(Image.open(mask), lambda value: 255).save(mask)

    info = inspect_editor_image(source)
    assert (info.width, info.height) == (20, 30)
    assert info.exif_orientation == 6
    request = _request()
    request["editor"]["source"].update({"width": 20, "height": 30})
    request["editor"]["mask"].update({"width": 20, "height": 30})
    request["editor"]["geometry"]["canvas"].update({"width": 20, "height": 30})
    normalized = validate_editor_request(
        request,
        uploads={"source-upload": source, "mask-upload": mask},
    )
    assert normalized["source"]["width"] == 20
    assert normalized["source"]["height"] == 30


@pytest.mark.parametrize(
    ("mutation", "code"),
    [
        (lambda request: request.update(profile="sdxl_edit"), "EDITOR_PROFILE_UNSUPPORTED"),
        (
            lambda request: (
                request["editor"]["source"].update(width=639),
                request["editor"]["mask"].update(width=639),
                request["editor"]["geometry"]["canvas"].update(width=639),
            ),
            "EDITOR_IMAGE_SIZE_CHANGED",
        ),
        (
            lambda request: request["editor"]["mask"].update(polarity="white-preserves"),
            "EDITOR_MASK_POLARITY_UNSUPPORTED",
        ),
    ],
)
def test_contract_validation_errors_match_fixture(tmp_path, mutation, code):
    source, mask = _images(tmp_path)
    request = _request()
    mutation(request)

    with pytest.raises(EditorContractError) as caught:
        validate_editor_request(
            request,
            uploads={"source-upload": source, "mask-upload": mask},
        )

    actual = caught.value.as_dict()
    expected = next(
        item for item in _fixture()["responses"]["errors"]
        if item["error"]["code"] == code
    )
    assert actual == expected


def test_inpaint_rejects_nonzero_offset_before_implementation(tmp_path):
    source, mask = _images(tmp_path, mask_size=(641, 480))
    request = _request()
    request["editor"]["mask"].update({"width": 641, "height": 480})
    request["editor"]["geometry"]["canvas"].update({"width": 641, "height": 480})
    request["editor"]["geometry"]["source_offset"].update({"x": 1})

    with pytest.raises(EditorContractError) as caught:
        validate_editor_request(
            request,
            uploads={"source-upload": source, "mask-upload": mask},
        )

    assert caught.value.as_dict() == next(
        item for item in _fixture()["responses"]["errors"]
        if item["error"]["code"] == "EDITOR_GEOMETRY_UNSUPPORTED"
    )


def test_empty_mask_is_actionable(tmp_path):
    source, empty_mask = _images(tmp_path, mask_all_zero=True)
    with pytest.raises(EditorContractError) as empty:
        validate_editor_request(
            _request(),
            uploads={"source-upload": source, "mask-upload": empty_mask},
        )
    assert empty.value.as_dict() == next(
        item for item in _fixture()["responses"]["errors"]
        if item["error"]["code"] == "EDITOR_MASK_EMPTY"
    )

def test_expansion_is_parked_as_draft_geometry(tmp_path):
    request = _request()
    request["editor"]["operation"] = "expand"

    with pytest.raises(EditorContractError) as caught:
        validate_editor_request(request, uploads={})

    assert caught.value.as_dict() == next(
        item for item in _fixture()["responses"]["errors"]
        if item["error"]["code"] == "EDITOR_OPERATION_NOT_AVAILABLE"
    )
    assert _fixture()["operations"]["expand"]["status"] == "parked-draft"


def test_transparent_source_is_parked_not_silently_flattened(tmp_path):
    source, mask = _images(tmp_path, source_mode="RGBA")
    with pytest.raises(EditorContractError) as caught:
        validate_editor_request(
            _request(),
            uploads={"source-upload": source, "mask-upload": mask},
        )

    assert caught.value.as_dict() == next(
        item for item in _fixture()["responses"]["errors"]
        if item["error"]["code"] == "EDITOR_ALPHA_UNSUPPORTED"
    )
    assert _fixture()["pending"]["transparency"]
