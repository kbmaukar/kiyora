from __future__ import annotations

import copy
import io
import json
from dataclasses import replace
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from PIL import Image

from app import editor_inpaint
from app.workflows import WorkflowError


def _upload(db, path: Path, upload_id: str) -> dict:
    return db.create_upload({
        "id": upload_id,
        "original_name": path.name,
        "stored_name": path.name,
        "path": str(path),
        "mime": "image/png",
        "size": path.stat().st_size,
        "kind": "image",
        "created_at": db.now_iso(),
    })


def _images(
    tmp_path: Path,
    *,
    source_size: tuple[int, int] = (64, 48),
    mask_size: tuple[int, int] = (64, 48),
):
    source = tmp_path / "source.png"
    mask = tmp_path / "mask.png"
    Image.new("RGB", source_size, (10, 20, 30)).save(source)
    mask_image = Image.new("L", mask_size, 0)
    mask_image.paste(255, (16, 8, 32, 24))
    mask_image.save(mask)
    return source, mask


def _editor() -> dict:
    return {
        "operation": "inpaint",
        "source": {
            "upload_id": "source-upload",
            "width": 64,
            "height": 48,
        },
        "mask": {
            "upload_id": "mask-upload",
            "width": 64,
            "height": 48,
            "polarity": "white-edits-black-preserves",
            "coordinate_space": "upright-canvas-pixels",
        },
        "geometry": {
            "canvas": {"width": 64, "height": 48},
            "source_offset": {"x": 0, "y": 0},
        },
    }


def _object_info() -> dict:
    fixture = {
        "CheckpointLoaderSimple": {},
        "LoadImage": {},
        "LoadImageMask": {
            "input": {
                "required": {
                    "image": ["COMBO"],
                    "channel": [
                        "COMBO",
                        {"options": ["red", "green", "blue", "alpha"]},
                    ],
                }
            }
        },
        "LoraLoader": {},
        "CLIPTextEncode": {},
        "VAEEncodeForInpaint": {
            "input": {
                "required": {
                    "pixels": ["IMAGE"],
                    "vae": ["VAE"],
                    "mask": ["MASK"],
                    "grow_mask_by": ["INT"],
                }
            }
        },
        "KSampler": {},
        "VAEDecode": {},
        "SaveImage": {},
    }
    return copy.deepcopy(fixture)


def _enable_candidate(main, monkeypatch):
    main.registry.reload()
    profile = main.registry.profiles["sdxl_inpaint"]
    monkeypatch.setitem(
        main.registry.profiles,
        profile.id,
        replace(profile, enabled=True),
    )
    monkeypatch.setattr(main.backends.backends["local"], "check_models", False)
    monkeypatch.setattr(main.manager, "wake", lambda: None)
    return main.registry.profiles[profile.id]


class RuntimeClient:
    def __init__(self, definitions):
        self.definitions = definitions
        self.payload: bytes | None = None
        self.uploaded: list[Path] = []
        self.submitted = None
        self.object_info_calls = 0

    async def object_info(self, *, timeout=None):
        self.object_info_calls += 1
        return self.definitions

    async def upload_image(self, path, name):
        self.uploaded.append(Path(path))
        return name

    async def submit(self, workflow, client_id):
        self.submitted = workflow
        return "prompt-1"

    async def view(self, filename, subfolder="", type_="output"):
        assert self.payload is not None
        return self.payload

    async def close(self):
        return None


def test_candidate_profile_is_disabled_and_unadvertised(temp_db_for_api):
    import app.main as main

    main.registry.reload()
    candidate = main.registry.profiles["sdxl_inpaint"]
    assert candidate.enabled is False
    assert candidate.max_inputs() == 2
    assert candidate.id not in {
        item["id"] for item in main.registry.public_list(mode="local")
    }
    with pytest.raises(WorkflowError, match="disabled"):
        main.registry.get(candidate.id, check_models=False)


def test_runtime_node_contract_rejects_missing_inpaint_sockets():
    valid = _object_info()
    editor_inpaint.require_runtime_nodes(valid)

    missing_node = copy.deepcopy(valid)
    missing_node.pop("VAEEncodeForInpaint")
    with pytest.raises(WorkflowError, match="VAEEncodeForInpaint"):
        editor_inpaint.require_runtime_nodes(missing_node)

    missing_socket = copy.deepcopy(valid)
    missing_socket["VAEEncodeForInpaint"]["input"]["required"].pop("mask")
    with pytest.raises(WorkflowError, match="missing inputs: mask"):
        editor_inpaint.require_runtime_nodes(missing_socket)

    malformed = copy.deepcopy(valid)
    malformed["VAEEncodeForInpaint"]["input"]["required"] = None
    with pytest.raises(WorkflowError, match="malformed required input schema"):
        editor_inpaint.require_runtime_nodes(malformed)

    missing_grow = copy.deepcopy(valid)
    missing_grow["VAEEncodeForInpaint"]["input"]["required"].pop("grow_mask_by")
    with pytest.raises(WorkflowError, match="missing inputs: grow_mask_by"):
        editor_inpaint.require_runtime_nodes(missing_grow)

    unsupported_channel = copy.deepcopy(valid)
    unsupported_channel["LoadImageMask"]["input"]["required"]["channel"] = [
        "COMBO",
        {"options": ["alpha"]},
    ]
    with pytest.raises(WorkflowError, match="does not advertise channel red"):
        editor_inpaint.require_runtime_nodes(unsupported_channel)

    invalid_channel = copy.deepcopy(valid)
    invalid_channel["LoadImageMask"]["input"]["required"]["channel"] = None
    with pytest.raises(WorkflowError, match="channel input is malformed"):
        editor_inpaint.require_runtime_nodes(invalid_channel)

    invalid_mask_type = copy.deepcopy(valid)
    invalid_mask_type["VAEEncodeForInpaint"]["input"]["required"]["mask"] = [
        "IMAGE"
    ]
    with pytest.raises(WorkflowError, match="mask input is incompatible"):
        editor_inpaint.require_runtime_nodes(invalid_mask_type)

    grow_out_of_bounds = copy.deepcopy(valid)
    grow_out_of_bounds["VAEEncodeForInpaint"]["input"]["required"][
        "grow_mask_by"
    ] = ["INT", {"min": 0, "max": 4}]
    with pytest.raises(WorkflowError, match="grow_mask_by value 6"):
        editor_inpaint.require_runtime_nodes(grow_out_of_bounds)


def test_candidate_graph_wires_distinct_source_mask_nodes():
    from app.workflows import ProfileRegistry

    registry = ProfileRegistry()
    registry.reload()
    profile = registry.profiles["sdxl_inpaint"]
    workflow, values = editor_inpaint.build_workflow(
        profile,
        job_id="inpaint",
        prompt="replace selected sky",
        negative="blurry",
        params={"seed": 7, "steps": 5, "cfg": 1.0, "editor": {}},
        source_filename="source.png",
        mask_filename="mask.png",
    )

    assert workflow["45"]["class_type"] == "LoadImage"
    assert workflow["45"]["inputs"]["image"] == "source.png"
    assert workflow["47"]["class_type"] == "LoadImageMask"
    assert workflow["47"]["inputs"] == {
        "image": "mask.png",
        "channel": "red",
    }
    assert workflow["46"]["inputs"]["pixels"] == ["45", 0]
    assert workflow["46"]["inputs"]["mask"] == ["47", 0]
    assert workflow["3"]["inputs"]["latent_image"] == ["46", 0]
    assert values["editor"] is not None


def test_api_preflights_runtime_before_enqueue(
    temp_db_for_api,
    tmp_path,
    monkeypatch,
):
    import app.main as main
    from app import db

    source, mask = _images(tmp_path)
    _upload(db, source, "source-upload")
    _upload(db, mask, "mask-upload")
    definitions = _object_info()
    definitions.pop("LoadImageMask")
    client = RuntimeClient(definitions)

    with TestClient(main.app) as app:
        _enable_candidate(main, monkeypatch)
        monkeypatch.setattr(main.backends.backends["local"], "_client", client)
        response = app.post(
            "/api/jobs",
            json={
                "profile": "sdxl_inpaint",
                "prompt": "replace the selected sky",
                "contract": "kiyora-editor-v1",
                "editor": _editor(),
            },
        )

    assert response.status_code == 400
    assert "LoadImageMask" in response.json()["detail"]
    assert db.list_jobs() == []


def test_api_queues_candidate_with_normal_upload_provenance_and_policy(
    temp_db_for_api,
    tmp_path,
    monkeypatch,
):
    import app.main as main
    from app import db

    source, mask = _images(tmp_path)
    source_record = _upload(db, source, "source-upload")
    mask_record = _upload(db, mask, "mask-upload")
    client = RuntimeClient(_object_info())

    with TestClient(main.app) as app:
        profile = _enable_candidate(main, monkeypatch)
        monkeypatch.setattr(main.backends.backends["local"], "_client", client)
        response = app.post(
            "/api/jobs",
            json={
                "profile": profile.id,
                "prompt": "replace the selected sky",
                "contract": "kiyora-editor-v1",
                "editor": _editor(),
            },
        )

    assert response.status_code == 200, response.text
    job = db.get_job(response.json()["id"])
    assert job["profile"] == "sdxl_inpaint"
    assert job["mode"] == "local"
    assert job["inputs"] == [source_record["id"], mask_record["id"]]
    assert job["input_id"] == source_record["id"]
    assert job["policy_rating"] == "public"
    assert job["policy_origin"] == "core"
    assert job["params"]["editor"]["source_upload_id"] == source_record["id"]
    assert job["params"]["editor"]["mask_upload_id"] == mask_record["id"]
    assert job["params"]["editor"]["operation"] == "inpaint"
    assert job["status"] == "queued"

    with TestClient(main.app) as app:
        _enable_candidate(main, monkeypatch)
        monkeypatch.setattr(main.backends.backends["local"], "_client", client)
        retried = app.post(f"/api/jobs/{job['id']}/retry")
    assert retried.status_code == 200, retried.text
    retry = db.get_job(retried.json()["id"])
    assert retry["inputs"] == [source_record["id"], mask_record["id"]]
    assert retry["params"]["editor"]["mask_upload_id"] == mask_record["id"]
    assert retry["params"]["editor"]["contract"] == "kiyora-editor-v1"


def test_api_rejects_non_latent_dimensions_before_enqueue(
    temp_db_for_api,
    tmp_path,
    monkeypatch,
):
    import app.main as main
    from app import db

    source, mask = _images(tmp_path, source_size=(65, 48), mask_size=(65, 48))
    _upload(db, source, "source-upload")
    _upload(db, mask, "mask-upload")
    request = _editor()
    for section in ("source", "mask"):
        request[section]["width"] = 65
    request["geometry"]["canvas"]["width"] = 65

    with TestClient(main.app) as app:
        _enable_candidate(main, monkeypatch)
        monkeypatch.setattr(
            main.backends.backends["local"],
            "_client",
            RuntimeClient(_object_info()),
        )
        response = app.post(
            "/api/jobs",
            json={
                "profile": "sdxl_inpaint",
                "prompt": "replace region",
                "contract": "kiyora-editor-v1",
                "editor": request,
            },
        )

    assert response.status_code == 422
    assert response.json()["error"] == {
        "code": "EDITOR_LATENT_ALIGNMENT_UNSUPPORTED",
        "detail": "Image and mask dimensions must be divisible by 8",
        "field": "editor.source.size",
    }
    assert db.list_jobs() == []


def test_unsupported_operation_rejects_before_runtime_probe(
    temp_db_for_api,
    tmp_path,
    monkeypatch,
):
    import app.main as main
    from app import db

    source, mask = _images(tmp_path)
    _upload(db, source, "source-upload")
    _upload(db, mask, "mask-upload")
    client = RuntimeClient(_object_info())
    editor = _editor()
    editor["operation"] = "expand"

    with TestClient(main.app) as app:
        _enable_candidate(main, monkeypatch)
        monkeypatch.setattr(main.backends.backends["local"], "_client", client)
        response = app.post(
            "/api/jobs",
            json={
                "profile": "sdxl_inpaint",
                "prompt": "expand canvas",
                "contract": "kiyora-editor-v1",
                "editor": editor,
            },
        )

    fixture = json.loads(
        (
            Path(__file__).parent
            / "fixtures"
            / "editor_capability_contract.json"
        ).read_text(encoding="utf-8")
    )
    expected = next(
        item
        for item in fixture["responses"]["errors"]
        if item["error"]["code"] == "EDITOR_OPERATION_NOT_AVAILABLE"
    )
    assert response.status_code == expected["status"]
    assert response.json() == expected
    assert client.object_info_calls == 0
    assert db.list_jobs() == []


@pytest.mark.parametrize("version", [None, "incompatible-version"])
def test_client_editor_contract_version_is_not_replaced(
    temp_db_for_api,
    tmp_path,
    monkeypatch,
    version,
):
    import app.main as main
    from app import db

    source, mask = _images(tmp_path)
    _upload(db, source, "source-upload")
    _upload(db, mask, "mask-upload")
    client = RuntimeClient(_object_info())
    payload = {
        "profile": "sdxl_inpaint",
        "prompt": "replace region",
        "editor": _editor(),
    }
    if version is not None:
        payload["contract"] = version

    with TestClient(main.app) as app:
        _enable_candidate(main, monkeypatch)
        monkeypatch.setattr(main.backends.backends["local"], "_client", client)
        response = app.post(
            "/api/jobs",
            json=payload,
        )

    assert response.status_code == 422
    assert response.json() == {
        "status": 422,
        "error": {
            "code": "EDITOR_CONTRACT_UNSUPPORTED",
            "detail": "contract must be kiyora-editor-v1",
            "field": "editor.contract",
        },
    }
    assert client.object_info_calls == 0
    assert db.list_jobs() == []


def test_fixture_valid_request_posts_and_retry_preserves_top_level_contract(
    temp_db_for_api,
    monkeypatch,
):
    import app.main as main
    from app import config, db

    fixture = json.loads(
        (
            Path(__file__).parent
            / "fixtures"
            / "editor_capability_contract.json"
        ).read_text(encoding="utf-8")
    )
    request = copy.deepcopy(fixture["request"])
    source = config.INPUT_DIR / "source.png"
    mask = config.INPUT_DIR / "mask.png"
    Image.new("RGB", (640, 480), (10, 20, 30)).save(source)
    Image.new("L", (640, 480), 255).save(mask)
    _upload(db, source, "source-upload")
    _upload(db, mask, "mask-upload")
    client = RuntimeClient(_object_info())

    with TestClient(main.app) as app:
        _enable_candidate(main, monkeypatch)
        monkeypatch.setattr(main.backends.backends["local"], "_client", client)
        created = app.post("/api/jobs", json=request)
        assert created.status_code == 200, created.text
        job = db.get_job(created.json()["id"])
        assert job["params"]["editor"]["contract"] == request["contract"]
        retried = app.post(f"/api/jobs/{job['id']}/retry")

    assert retried.status_code == 200, retried.text
    retry = db.get_job(retried.json()["id"])
    assert retry["params"]["editor"]["contract"] == request["contract"]


def test_normal_retry_preserves_null_editor_params(
    temp_db_for_api,
    monkeypatch,
):
    import app.main as main
    from app import db

    monkeypatch.setattr(main.manager, "wake", lambda: None)
    original = db.create_job({
        "id": "ordinary-job",
        "profile": "sdxl_fast",
        "prompt": "ordinary prompt",
        "params": {"editor": None, "width": 1024, "seed": 7},
        "status": "succeeded",
        "created_at": db.now_iso(),
    })

    with TestClient(main.app) as app:
        response = app.post(f"/api/jobs/{original['id']}/retry")

    assert response.status_code == 200, response.text
    retried = db.get_job(response.json()["id"])
    assert retried["profile"] == "sdxl_fast"
    assert retried["params"]["editor"] is None
    assert retried["params"]["width"] == 1024
    assert retried["params"]["seed"] == 7


def test_malformed_candidate_retry_metadata_uses_editor_error_path(
    temp_db_for_api,
    monkeypatch,
):
    import app.main as main
    from app import db

    original = db.create_job({
        "id": "candidate-job",
        "profile": "sdxl_inpaint",
        "prompt": "inpaint",
        "params": {"editor": None},
        "status": "succeeded",
        "policy_rating": "public",
        "policy_origin": "core",
        "created_at": db.now_iso(),
    })

    with TestClient(main.app) as app:
        _enable_candidate(main, monkeypatch)
        response = app.post(f"/api/jobs/{original['id']}/retry")

    assert response.status_code == 422
    assert response.json()["error"] == {
        "code": "EDITOR_METADATA_INVALID",
        "detail": "Stored inpaint editor metadata is missing or malformed",
        "field": "job.params.editor",
    }


def test_exif_preparation_preserves_source_bytes_and_alignment(
    temp_db_for_api,
    tmp_path,
    monkeypatch,
):
    import app.main as main
    from app import db

    source = tmp_path / "oriented.png"
    image = Image.new("RGB", (48, 64), (10, 20, 30))
    exif = Image.Exif()
    exif[274] = 6
    image.save(source, exif=exif)
    mask = tmp_path / "mask.png"
    Image.new("L", (64, 48), 255).save(mask)
    before = source.read_bytes()
    _upload(db, source, "source-upload")
    _upload(db, mask, "mask-upload")
    editor = _editor()

    with TestClient(main.app) as app:
        _enable_candidate(main, monkeypatch)
        monkeypatch.setattr(
            main.backends.backends["local"],
            "_client",
            RuntimeClient(_object_info()),
        )
        response = app.post(
            "/api/jobs",
            json={
                "profile": "sdxl_inpaint",
                "prompt": "replace region",
                "contract": "kiyora-editor-v1",
                "editor": editor,
            },
        )
    assert response.status_code == 200, response.text

    prepared_source, prepared_mask = editor_inpaint.prepare_uploads(
        response.json()["id"],
        source_path=source,
        mask_path=mask,
    )
    try:
        with Image.open(prepared_source) as image:
            assert image.size == (64, 48)
            assert image.mode == "RGB"
        with Image.open(prepared_mask) as image:
            assert image.size == (64, 48)
            assert image.mode == "L"
        assert source.read_bytes() == before
    finally:
        editor_inpaint.remove_prepared(prepared_source.parent)


def test_composite_preserves_black_uses_white_and_blends_soft_pixels(
    tmp_path,
):
    source = tmp_path / "source.png"
    mask = tmp_path / "mask.png"
    generated = tmp_path / "generated.png"
    Image.new("RGB", (64, 48), (10, 20, 30)).save(source)
    mask_image = Image.new("L", (64, 48), 0)
    mask_image.putpixel((0, 0), 0)
    mask_image.putpixel((1, 0), 255)
    mask_image.putpixel((2, 0), 128)
    mask_image.save(mask)
    Image.new("RGB", (64, 48), (210, 220, 230)).save(generated)
    original = source.read_bytes()
    generated_bytes = generated.read_bytes()

    result = editor_inpaint.composite_output(
        source_path=source,
        mask_path=mask,
        generated=generated_bytes,
    )
    with Image.open(io.BytesIO(result)) as output:
        assert output.getpixel((0, 0)) == (10, 20, 30)
        assert output.getpixel((1, 0)) == (210, 220, 230)
        expected = Image.composite(
            Image.new("RGB", (1, 1), (210, 220, 230)),
            Image.new("RGB", (1, 1), (10, 20, 30)),
            Image.new("L", (1, 1), 128),
        ).getpixel((0, 0))
        assert output.getpixel((2, 0)) == expected
    assert source.read_bytes() == original


def test_composite_rejects_wrong_generated_dimensions(tmp_path):
    source, mask = _images(tmp_path)
    generated = io.BytesIO()
    Image.new("RGB", (32, 24), (200, 200, 200)).save(generated, "PNG")
    with pytest.raises(WorkflowError, match="dimensions"):
        editor_inpaint.composite_output(
            source_path=source,
            mask_path=mask,
            generated=generated.getvalue(),
        )


@pytest.mark.asyncio
async def test_save_outputs_composites_before_publication(
    temp_db_for_api,
    tmp_path,
):
    import app.main as main
    from app import config, db
    from app.jobs import JobManager

    source, mask = _images(tmp_path)
    source_before = source.read_bytes()
    source_record = _upload(db, source, "source-upload")
    mask_record = _upload(db, mask, "mask-upload")
    job = db.create_job({
        "id": "inpaint-job",
        "profile": "sdxl_inpaint",
        "prompt": "replace region",
        "status": "running",
        "policy_rating": "public",
        "policy_origin": "core",
        "backend": "local",
        "mode": "local",
        "inputs": [source_record["id"], mask_record["id"]],
        "params": {
            "editor": {
                "source_upload_id": source_record["id"],
                "mask_upload_id": mask_record["id"],
            }
        },
    })
    generated = io.BytesIO()
    Image.new("RGB", (64, 48), (210, 220, 230)).save(generated, "PNG")

    class Client:
        async def view(self, filename, subfolder="", type_="output"):
            return generated.getvalue()

    class Backend:
        id = "local"

        def __init__(self):
            self.is_local = True
            self._client = Client()

        def client(self):
            return self._client

    worker = JobManager(main.registry, main.backends, main.lora_registry)
    worker._owned_outputs[job["id"]] = set()
    entry = {
        "outputs": {
            "9": {
                "images": [
                    {
                        "filename": "generated.png",
                        "subfolder": "",
                        "type": "output",
                    }
                ]
            }
        }
    }
    outputs = await worker._save_outputs(job["id"], entry, Backend())

    assert len(outputs) == 1
    output_path = config.OUTPUT_DIR / outputs[0]
    with Image.open(output_path) as output:
        assert output.getpixel((0, 0)) == (10, 20, 30)
        assert output.getpixel((16, 8)) == (210, 220, 230)
    assert source.read_bytes() == source_before


@pytest.mark.asyncio
async def test_worker_prepares_upright_inputs_and_submits_candidate_graph(
    temp_db_for_api,
    tmp_path,
    monkeypatch,
):
    import app.main as main
    from app import config, db
    from app.jobs import JobManager
    from app.schemas import JobCreate

    source = tmp_path / "oriented.png"
    image = Image.new("RGB", (48, 64), (10, 20, 30))
    exif = Image.Exif()
    exif[274] = 6
    image.save(source, exif=exif)
    mask = tmp_path / "mask.png"
    Image.new("L", (64, 48), 255).save(mask)
    source_before = source.read_bytes()
    _upload(db, source, "source-upload")
    _upload(db, mask, "mask-upload")
    main.registry.reload()
    main.lora_registry.load()
    main.backends.load()
    candidate = _enable_candidate(main, monkeypatch)
    client = RuntimeClient(_object_info())
    monkeypatch.setattr(main.backends.backends["local"], "_client", client)
    monkeypatch.setattr(config, "COMFY_INPUT_DIR", tmp_path / "comfy-input")

    job = main._make_job(JobCreate(
        profile=candidate.id,
        prompt="replace region",
        contract="kiyora-editor-v1",
        editor=_editor(),
    ))
    db.update_job(job["id"], status="running")
    worker = JobManager(main.registry, main.backends, main.lora_registry)

    async def monitor(*args, **kwargs):
        return {"outputs": {}}, {}

    async def save_outputs(*args, **kwargs):
        return [f"{job['id']}/generated.png"]

    async def no_delivery(*args, **kwargs):
        return None

    monkeypatch.setattr(worker, "_monitor", monitor)
    monkeypatch.setattr(worker, "_save_outputs", save_outputs)
    monkeypatch.setattr("app.jobs.notifiers.deliver", no_delivery)
    monkeypatch.setattr("app.jobs.webhooks.deliver", no_delivery)
    row = db.get_job(job["id"])
    assert row is not None
    await worker._run(row)

    assert client.submitted is not None
    assert client.submitted["45"]["inputs"]["image"] == "source-upload.png"
    assert client.submitted["47"]["inputs"]["image"] == "mask-upload.png"
    assert client.submitted["46"]["inputs"]["mask"] == ["47", 0]
    with Image.open(config.COMFY_INPUT_DIR / "source-upload.png") as prepared:
        assert prepared.size == (64, 48)
        assert prepared.mode == "RGB"
    with Image.open(config.COMFY_INPUT_DIR / "mask-upload.png") as prepared:
        assert prepared.size == (64, 48)
        assert prepared.mode == "L"
    assert source.read_bytes() == source_before
    assert not (config.INPUT_DIR / ".kiyora-editor").exists() or not any(
        (config.INPUT_DIR / ".kiyora-editor").iterdir()
    )
    assert db.get_job(job["id"])["status"] == "succeeded"


@pytest.mark.asyncio
async def test_prepared_cleanup_failure_does_not_stop_later_jobs(
    temp_db_for_api,
    tmp_path,
    monkeypatch,
):
    import app.main as main
    from app import config, db
    from app.jobs import JobManager
    from app.schemas import JobCreate

    source, mask = _images(tmp_path)
    _upload(db, source, "source-upload")
    _upload(db, mask, "mask-upload")
    main.registry.reload()
    main.lora_registry.load()
    main.backends.load()
    candidate = _enable_candidate(main, monkeypatch)
    client = RuntimeClient(_object_info())
    monkeypatch.setattr(main.backends.backends["local"], "_client", client)
    monkeypatch.setattr(config, "COMFY_INPUT_DIR", tmp_path / "comfy-input")
    worker = JobManager(main.registry, main.backends, main.lora_registry)

    async def monitor(*args, **kwargs):
        return {"outputs": {}}, {}

    async def save_outputs(*args, **kwargs):
        first_id = next(iter(worker._owned_outputs))
        return [f"{first_id}/generated.png"]

    async def no_delivery(*args, **kwargs):
        return None

    monkeypatch.setattr(worker, "_monitor", monitor)
    monkeypatch.setattr(worker, "_save_outputs", save_outputs)
    monkeypatch.setattr("app.jobs.notifiers.deliver", no_delivery)
    monkeypatch.setattr("app.jobs.webhooks.deliver", no_delivery)
    real_remove = editor_inpaint.remove_prepared
    removals = 0

    def fail_once(path):
        nonlocal removals
        removals += 1
        if removals == 1:
            raise PermissionError("injected prepared cleanup failure")
        real_remove(path)

    monkeypatch.setattr(editor_inpaint, "remove_prepared", fail_once)
    first = main._make_job(JobCreate(
        profile=candidate.id,
        prompt="first",
        contract="kiyora-editor-v1",
        editor=_editor(),
    ))
    db.update_job(first["id"], status="running")
    await worker._run(db.get_job(first["id"]))
    assert db.get_job(first["id"])["status"] == "succeeded"
    assert "prepared_input_cleanup_error" in db.get_job(first["id"])["metrics"]

    second = main._make_job(JobCreate(
        profile=candidate.id,
        prompt="second",
        contract="kiyora-editor-v1",
        editor=_editor(),
    ))
    db.update_job(second["id"], status="running")
    await worker._run(db.get_job(second["id"]))
    assert db.get_job(second["id"])["status"] == "succeeded"
    assert client.submitted is not None


def test_prep_failure_preserves_original_cause(
    tmp_path,
    monkeypatch,
):
    source = tmp_path / "source.png"
    mask = tmp_path / "mask.png"
    source.write_bytes(b"invalid-image")
    Image.new("L", (64, 48), 255).save(mask)

    monkeypatch.setattr(
        editor_inpaint,
        "remove_prepared",
        lambda directory: (_ for _ in ()).throw(
            PermissionError("injected cleanup failure")
        ),
    )
    with pytest.raises(Exception) as caught:
        editor_inpaint.prepare_uploads(
            "job-id",
            source_path=source,
            mask_path=mask,
        )

    assert "cleanup failed" in str(caught.value)
    assert "identify image file" in str(caught.value)
    assert isinstance(caught.value.__cause__, Exception)
