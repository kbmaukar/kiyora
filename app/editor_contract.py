from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any
from warnings import catch_warnings, simplefilter

from PIL import Image, ImageChops, ImageOps

CONTRACT_ID = "kiyora-editor-v1"
POLARITY = "white-edits-black-preserves"
COORDINATE_SPACE = "upright-canvas-pixels"
MAX_PIXELS = 1_048_576
MAX_SIDE = 1536
CANDIDATE_PROFILE = "sdxl_inpaint"
SUPPORTED_OPERATIONS = frozenset({"inpaint", "erase", "expand"})
ACTIVE_OPERATIONS = frozenset({"inpaint", "erase"})


@dataclass(frozen=True)
class EditorImageInfo:
    width: int
    height: int
    mode: str
    format: str
    exif_orientation: int
    has_transparency: bool

    def as_dict(self) -> dict[str, Any]:
        return {
            "width": self.width,
            "height": self.height,
            "mode": self.mode,
            "format": self.format,
            "exif_orientation": self.exif_orientation,
            "has_transparency": self.has_transparency,
        }


@dataclass(frozen=True)
class EditorImageHeader:
    width: int
    height: int
    mode: str
    format: str
    exif_orientation: int
    has_transparency: bool


class EditorContractError(ValueError):
    def __init__(self, status: int, code: str, detail: str, field: str) -> None:
        super().__init__(detail)
        self.status = status
        self.code = code
        self.detail = detail
        self.field = field

    def as_dict(self) -> dict[str, Any]:
        return {
            "status": self.status,
            "error": {
                "code": self.code,
                "detail": self.detail,
                "field": self.field,
            },
        }


def _fail(status: int, code: str, detail: str, field: str) -> EditorContractError:
    return EditorContractError(status, code, detail, field)


def _validate_image_budget(width: int, height: int, field: str) -> None:
    if width * height > MAX_PIXELS or max(width, height) > MAX_SIDE:
        raise _fail(
            422,
            "EDITOR_IMAGE_TOO_LARGE",
            f"Image exceeds {MAX_PIXELS} pixels or a {MAX_SIDE}-pixel side",
            field,
        )


def _image_header(
    path: str | Path,
    field: str,
) -> EditorImageHeader:
    try:
        source = Path(path)
        if not source.is_file():
            raise _fail(
                404,
                "EDITOR_UPLOAD_NOT_FOUND",
                "Image upload not found",
                field,
            )
        with catch_warnings():
            simplefilter("error", Image.DecompressionBombWarning)
            with Image.open(source) as image:
                raw_width, raw_height = image.size
                _validate_image_budget(raw_width, raw_height, field)
                orientation = int(image.getexif().get(274, 1) or 1)
                if orientation not in set(range(1, 9)):
                    raise _fail(
                        422,
                        "EDITOR_IMAGE_INVALID",
                        "Image has an invalid EXIF orientation",
                        field,
                    )
                width, height = raw_width, raw_height
                if orientation in {5, 6, 7, 8}:
                    width, height = height, width
                _validate_image_budget(width, height, field)
                return EditorImageHeader(
                    width=width,
                    height=height,
                    mode=image.mode,
                    format=str(image.format or ""),
                    exif_orientation=orientation,
                    has_transparency=(
                        image.mode in {"LA", "RGBA"}
                        or "transparency" in image.info
                    ),
                )
    except EditorContractError:
        raise
    except (Image.DecompressionBombError, Image.DecompressionBombWarning):
        raise _fail(
            422,
            "EDITOR_IMAGE_TOO_LARGE",
            "Image exceeds the supported pixel budget",
            field,
        ) from None
    except (OSError, ValueError, TypeError) as exc:
        raise _fail(
            422,
            "EDITOR_IMAGE_INVALID",
            "Upload is not a decodable image",
            field,
        ) from exc


def inspect_editor_image(
    path: str | Path,
    *,
    field: str = "upload_id",
) -> EditorImageInfo:
    header = _image_header(path, field)
    try:
        with Image.open(path) as image:
            upright = ImageOps.exif_transpose(image)
            return EditorImageInfo(
                width=upright.width,
                height=upright.height,
                mode=upright.mode,
                format=str(upright.format or image.format or ""),
                exif_orientation=header.exif_orientation,
                has_transparency=(
                    upright.mode in {"LA", "RGBA"}
                    or "transparency" in upright.info
                ),
            )
    except (OSError, ValueError, Image.DecompressionBombError) as exc:
        raise _fail(
            422,
            "EDITOR_IMAGE_INVALID",
            "Upload is not a decodable image",
            field,
        ) from exc


def _expect_object(value: Any, field: str) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise _fail(422, "EDITOR_FIELD_INVALID", f"{field} must be an object", field)
    return value


def _expect_int(value: Any, field: str, *, minimum: int = 0) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < minimum:
        raise _fail(
            422,
            "EDITOR_FIELD_INVALID",
            f"{field} must be an integer >= {minimum}",
            field,
        )
    return value


def _expect_string(value: Any, field: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise _fail(
            422,
            "EDITOR_FIELD_INVALID",
            f"{field} must be a non-empty string",
            field,
        )
    return value.strip()


def _declared_size(value: Any, field: str) -> tuple[int, int]:
    data = _expect_object(value, field)
    return (
        _expect_int(data.get("width"), f"{field}.width", minimum=1),
        _expect_int(data.get("height"), f"{field}.height", minimum=1),
    )


def _expected_size(
    value: Any,
    actual: EditorImageInfo | EditorImageHeader,
    field: str,
) -> tuple[int, int]:
    width, height = _declared_size(value, field)
    if (width, height) != (actual.width, actual.height):
        raise _fail(
            409,
            "EDITOR_IMAGE_SIZE_CHANGED",
            f"{field} size does not match the current upload",
            f"{field}.size",
        )
    return width, height


def _validate_source(info: EditorImageHeader, field: str) -> None:
    if info.has_transparency:
        raise _fail(
            422,
            "EDITOR_ALPHA_UNSUPPORTED",
            "Transparent source images are not supported by the inpaint candidate",
            f"{field}.upload_id",
        )
    _validate_image_budget(info.width, info.height, f"{field}.upload_id")


def _mask_details(path: str | Path) -> tuple[int, int]:
    try:
        with Image.open(path) as raw:
            image = ImageOps.exif_transpose(raw).convert("RGBA")
            red, green, blue, alpha = image.split()
            if alpha.getextrema() != (255, 255):
                raise _fail(
                    422,
                    "EDITOR_MASK_ALPHA",
                    "Mask must be opaque; encode edit strength in grayscale",
                    "editor.mask.upload_id",
                )
            if ImageChops.difference(red, green).getbbox() or ImageChops.difference(
                green, blue
            ).getbbox():
                raise _fail(
                    422,
                    "EDITOR_MASK_NOT_GRAYSCALE",
                    "Mask pixels must have equal red, green and blue values",
                    "editor.mask.upload_id",
                )
            extrema = red.getextrema()
            return extrema
    except EditorContractError:
        raise
    except (OSError, ValueError) as exc:
        raise _fail(
            422,
            "EDITOR_IMAGE_INVALID",
            "Mask is not a decodable image",
            "editor.mask.upload_id",
        ) from exc


def validate_editor_request(
    request: dict[str, Any],
    *,
    uploads: dict[str, str | Path],
) -> dict[str, Any]:
    request = _expect_object(request, "request")
    if request.get("contract") != CONTRACT_ID:
        raise _fail(
            422,
            "EDITOR_CONTRACT_UNSUPPORTED",
            f"contract must be {CONTRACT_ID}",
            "editor.contract",
        )
    if request.get("profile") != CANDIDATE_PROFILE:
        raise _fail(
            422,
            "EDITOR_PROFILE_UNSUPPORTED",
            f"Profile must be {CANDIDATE_PROFILE} for masked editing",
            "profile",
        )

    editor = _expect_object(request.get("editor"), "editor")
    operation = _expect_string(editor.get("operation"), "editor.operation")
    if operation not in SUPPORTED_OPERATIONS:
        raise _fail(
            422,
            "EDITOR_FIELD_INVALID",
            "operation must be inpaint, erase or expand",
            "editor.operation",
        )
    if operation not in ACTIVE_OPERATIONS:
        raise _fail(
            409,
            "EDITOR_OPERATION_NOT_AVAILABLE",
            f"{operation} is draft-only and not available for execution",
            "editor.operation",
        )

    source = _expect_object(editor.get("source"), "editor.source")
    mask = _expect_object(editor.get("mask"), "editor.mask")
    source_id = _expect_string(source.get("upload_id"), "editor.source.upload_id")
    mask_id = _expect_string(mask.get("upload_id"), "editor.mask.upload_id")
    if source_id == mask_id:
        raise _fail(
            422,
            "EDITOR_UPLOADS_IDENTICAL",
            "Source and mask must be different uploads",
            "editor.mask.upload_id",
        )
    if mask.get("polarity") != POLARITY:
        raise _fail(
            422,
            "EDITOR_MASK_POLARITY_UNSUPPORTED",
            f"mask polarity must be {POLARITY}",
            "editor.mask.polarity",
        )
    if mask.get("coordinate_space") != COORDINATE_SPACE:
        raise _fail(
            422,
            "EDITOR_COORDINATES_UNSUPPORTED",
            f"coordinate space must be {COORDINATE_SPACE}",
            "editor.mask.coordinate_space",
        )

    geometry = _expect_object(editor.get("geometry"), "editor.geometry")
    canvas = _expect_object(geometry.get("canvas"), "editor.geometry.canvas")
    source_offset = _expect_object(
        geometry.get("source_offset"),
        "editor.geometry.source_offset",
    )
    source_width, source_height = _declared_size(source, "editor.source")
    mask_width, mask_height = _declared_size(mask, "editor.mask")
    canvas_width = _expect_int(
        canvas.get("width"),
        "editor.geometry.canvas.width",
        minimum=1,
    )
    canvas_height = _expect_int(
        canvas.get("height"),
        "editor.geometry.canvas.height",
        minimum=1,
    )
    source_x = _expect_int(
        source_offset.get("x"),
        "editor.geometry.source_offset.x",
    )
    source_y = _expect_int(
        source_offset.get("y"),
        "editor.geometry.source_offset.y",
    )
    _expect_string(request.get("prompt"), "prompt")

    _validate_image_budget(
        source_width,
        source_height,
        "editor.source.size",
    )
    _validate_image_budget(mask_width, mask_height, "editor.mask.size")
    if canvas_width * canvas_height > MAX_PIXELS or max(canvas_width, canvas_height) > MAX_SIDE:
        raise _fail(
            422,
            "EDITOR_CANVAS_TOO_LARGE",
            f"Canvas exceeds {MAX_PIXELS} pixels or a {MAX_SIDE}-pixel side",
            "editor.geometry.canvas",
        )
    if (mask_width, mask_height) != (canvas_width, canvas_height):
        raise _fail(
            422,
            "EDITOR_MASK_SIZE_MISMATCH",
            "Mask size must equal the target canvas",
            "editor.mask.size",
        )
    if (
        source_x + source_width > canvas_width
        or source_y + source_height > canvas_height
    ):
        raise _fail(
            422,
            "EDITOR_SOURCE_OUT_OF_BOUNDS",
            "Source rectangle must fit inside the target canvas",
            "editor.geometry.source_offset",
        )
    if operation in {"inpaint", "erase"} and (
        canvas_width,
        canvas_height,
        source_x,
        source_y,
    ) != (source_width, source_height, 0, 0):
        raise _fail(
            422,
            "EDITOR_GEOMETRY_UNSUPPORTED",
            "Inpaint and erase require the source dimensions with zero offset",
            "editor.geometry",
        )

    if not isinstance(uploads, dict):
        raise _fail(
            422,
            "EDITOR_FIELD_INVALID",
            "uploads must be an object",
            "uploads",
        )
    if source_id not in uploads or mask_id not in uploads:
        raise _fail(
            404,
            "EDITOR_UPLOAD_NOT_FOUND",
            "Image upload not found",
            "editor.upload_id",
        )

    source_path = uploads[source_id]
    mask_path = uploads[mask_id]
    source_header = _image_header(source_path, "editor.source.upload_id")
    mask_header = _image_header(mask_path, "editor.mask.upload_id")
    _validate_source(source_header, "editor.source")
    _expected_size(source, source_header, "editor.source")
    _expected_size(mask, mask_header, "editor.mask")
    source_info = inspect_editor_image(source_path, field="editor.source.upload_id")
    mask_info = inspect_editor_image(mask_path, field="editor.mask.upload_id")
    mask_min, mask_max = _mask_details(mask_path)
    if mask_max == 0:
        raise _fail(
            422,
            "EDITOR_MASK_EMPTY",
            "Mask must contain at least one non-black edit pixel",
            "editor.mask.upload_id",
        )

    return {
        "contract": CONTRACT_ID,
        "profile": CANDIDATE_PROFILE,
        "operation": operation,
        "source": source_info.as_dict(),
        "mask": {
            **mask_info.as_dict(),
            "minimum": mask_min,
            "maximum": mask_max,
            "polarity": POLARITY,
            "coordinate_space": COORDINATE_SPACE,
        },
        "geometry": {
            "canvas": {"width": canvas_width, "height": canvas_height},
            "source_offset": {"x": source_x, "y": source_y},
        },
    }
