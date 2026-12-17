from __future__ import annotations

import sqlite3

from fastapi.testclient import TestClient


def _upload(db, tmp_path, upload_id: str, name: str, kind: str = "image") -> dict:
    path = tmp_path / "inputs" / name
    path.write_bytes(b"not a real image")
    return db.create_upload({
        "id": upload_id,
        "original_name": name,
        "stored_name": name,
        "path": str(path),
        "mime": "image/png" if kind == "image" else "video/mp4",
        "size": path.stat().st_size,
        "kind": kind,
        "created_at": db.now_iso(),
    })


def _job_row(db, job_id: str) -> dict:
    row = db.get_job(job_id)
    assert row is not None
    return row


def test_inputs_are_stored_and_exposed_by_snapshot(temp_db_for_api, tmp_path, monkeypatch):
    import app.main as main
    from app import db

    upload = _upload(db, tmp_path, "a" * 32, "first.png")
    monkeypatch.setattr(main.manager, "wake", lambda: None)

    with TestClient(main.app) as client:
        monkeypatch.setattr(main.backends.backends["local"], "check_models", False)
        response = client.post("/api/jobs", json={
            "profile": "flux3_edit",
            "prompt": "a brass key",
            "inputs": [upload["id"]],
        })
        assert response.status_code == 200, response.text
        job = response.json()

    assert job["input_id"] == upload["id"]
    assert job["inputs"] == [{
        "id": upload["id"],
        "kind": "image",
        "original_name": "first.png",
        "url": f"/media/inputs/{upload['id']}",
    }]

    row = _job_row(db, job["id"])
    assert row["inputs"] == [upload["id"]]
    assert row["input_id"] == upload["id"]


def test_input_order_is_preserved_in_storage(temp_db_for_api, tmp_path):
    from app import db
    from app.jobs import snapshot

    first = _upload(db, tmp_path, "a" * 32, "first.png")
    second = _upload(db, tmp_path, "b" * 32, "second.png")
    row = db.create_job({
        "id": "o" * 32,
        "profile": "sdxl_fast",
        "prompt": "stored order",
        "status": "succeeded",
        "inputs": [second["id"], first["id"]],
        "created_at": db.now_iso(),
    })

    assert row["inputs"] == [second["id"], first["id"]]
    assert [item["id"] for item in snapshot(row)["inputs"]] == [second["id"], first["id"]]


def test_inputs_beyond_the_profile_limit_are_rejected(temp_db_for_api, tmp_path, monkeypatch):
    import app.main as main
    from app import db

    uploads = [
        _upload(db, tmp_path, letter * 32, f"{letter}.png")
        for letter in "abcde"
    ]
    monkeypatch.setattr(main.manager, "wake", lambda: None)

    with TestClient(main.app) as client:
        monkeypatch.setattr(main.backends.backends["local"], "check_models", False)
        no_refs = client.post("/api/jobs", json={
            "profile": "sdxl_fast",
            "prompt": "two refs",
            "inputs": [uploads[0]["id"], uploads[1]["id"]],
        })
        assert no_refs.status_code == 400
        assert "does not take reference images" in no_refs.json()["detail"]

        over_cap = client.post("/api/jobs", json={
            "profile": "flux3_edit",
            "prompt": "five refs",
            "inputs": [upload["id"] for upload in uploads],
        })
        assert over_cap.status_code == 400
        assert "accepts up to 2 image inputs" in over_cap.json()["detail"]


def test_multiple_inputs_are_accepted_on_edit_profiles(temp_db_for_api, tmp_path, monkeypatch):
    import app.main as main
    from app import db

    first = _upload(db, tmp_path, "a" * 32, "first.png")
    second = _upload(db, tmp_path, "b" * 32, "second.png")
    monkeypatch.setattr(main.manager, "wake", lambda: None)

    with TestClient(main.app) as client:
        monkeypatch.setattr(main.backends.backends["local"], "check_models", False)
        response = client.post("/api/jobs", json={
            "profile": "flux3_edit",
            "prompt": "combine them",
            "inputs": [second["id"], first["id"]],
        })
        assert response.status_code == 200, response.text
        job = response.json()

    assert [item["id"] for item in job["inputs"]] == [second["id"], first["id"]]
    assert job["input_id"] == second["id"]
    assert _job_row(db, job["id"])["inputs"] == [second["id"], first["id"]]


def test_input_kind_must_match_the_profile(temp_db_for_api, tmp_path, monkeypatch):
    import app.main as main
    from app import db

    image = _upload(db, tmp_path, "i" * 32, "ok.png")
    video = _upload(db, tmp_path, "v" * 32, "clip.mp4", kind="video")
    monkeypatch.setattr(main.manager, "wake", lambda: None)

    with TestClient(main.app) as client:
        monkeypatch.setattr(main.backends.backends["local"], "check_models", False)
        response = client.post("/api/jobs", json={
            "profile": "flux3_edit",
            "prompt": "wrong kind",
            "inputs": [image["id"], video["id"]],
        })
        assert response.status_code == 400
        assert "needs an uploaded image" in response.json()["detail"]

        video_only = client.post("/api/jobs", json={
            "profile": "vace_edit",
            "prompt": "wrong kind",
            "inputs": [image["id"]],
        })
        assert video_only.status_code == 400
        assert "needs an uploaded video" in video_only.json()["detail"]


def test_legacy_input_id_still_populates_inputs(temp_db_for_api, tmp_path, monkeypatch):
    import app.main as main
    from app import db

    upload = _upload(db, tmp_path, "c" * 32, "legacy.png")
    monkeypatch.setattr(main.manager, "wake", lambda: None)

    with TestClient(main.app) as client:
        monkeypatch.setattr(main.backends.backends["local"], "check_models", False)
        response = client.post("/api/jobs", json={
            "profile": "flux3_edit",
            "prompt": "a brass key",
            "input_id": upload["id"],
        })
        assert response.status_code == 200, response.text
        job = response.json()

    assert job["input_id"] == upload["id"]
    assert job["inputs"] == [{
        "id": upload["id"],
        "kind": "image",
        "original_name": "legacy.png",
        "url": f"/media/inputs/{upload['id']}",
    }]
    assert _job_row(db, job["id"])["inputs"] == [upload["id"]]


def test_unknown_input_is_rejected(temp_db_for_api, monkeypatch):
    import app.main as main

    monkeypatch.setattr(main.manager, "wake", lambda: None)

    with TestClient(main.app) as client:
        monkeypatch.setattr(main.backends.backends["local"], "check_models", False)
        response = client.post("/api/jobs", json={
            "profile": "flux3_edit",
            "prompt": "a brass key",
            "inputs": ["f" * 32],
        })
    assert response.status_code == 400
    assert "Uploaded input not found" in response.json()["detail"]


def test_parent_job_is_validated_and_stored(temp_db_for_api, monkeypatch):
    import app.main as main
    from app import db

    parent = db.create_job({
        "id": "p" * 32,
        "profile": "sdxl_fast",
        "prompt": "parent",
        "status": "succeeded",
        "created_at": db.now_iso(),
    })
    monkeypatch.setattr(main.manager, "wake", lambda: None)

    with TestClient(main.app) as client:
        missing = client.post("/api/jobs", json={
            "profile": "sdxl_fast",
            "prompt": "child",
            "parent_id": "z" * 32,
        })
        assert missing.status_code == 400
        assert "Parent job not found" in missing.json()["detail"]

        response = client.post("/api/jobs", json={
            "profile": "sdxl_fast",
            "prompt": "child",
            "parent_id": parent["id"],
        })
        assert response.status_code == 200, response.text
        child = response.json()

    assert child["parent_id"] == parent["id"]
    assert _job_row(db, child["id"])["parent_id"] == parent["id"]


def test_retry_keeps_inputs_and_parent(temp_db_for_api, tmp_path, monkeypatch):
    import app.main as main
    from app import db

    upload = _upload(db, tmp_path, "d" * 32, "ref.png")
    parent = db.create_job({
        "id": "q" * 32,
        "profile": "sdxl_fast",
        "prompt": "parent",
        "status": "succeeded",
        "outputs": ["parent.png"],
        "created_at": db.now_iso(),
    })
    monkeypatch.setattr(main.manager, "wake", lambda: None)

    with TestClient(main.app) as client:
        monkeypatch.setattr(main.backends.backends["local"], "check_models", False)
        child = client.post("/api/jobs", json={
            "profile": "flux3_edit",
            "prompt": "child",
            "inputs": [upload["id"]],
            "parent_id": parent["id"],
        }).json()
        retried = client.post(f"/api/jobs/{child['id']}/retry", json={})
        assert retried.status_code == 200, retried.text
        rerun = retried.json()
        assert rerun["inputs"][0]["id"] == upload["id"]
        assert rerun["parent_id"] == parent["id"]
        assert rerun["source"] == "retry"

        db.delete_job(parent["id"], allowed_statuses=("succeeded",))
        orphan = client.post(f"/api/jobs/{child['id']}/retry", json={})
        assert orphan.status_code == 200, orphan.text
        assert orphan.json()["parent_id"] is None


def test_migration_adds_inputs_and_parent_id(tmp_path, monkeypatch):
    from app import config, db

    monkeypatch.setattr(config, "DB_PATH", tmp_path / "old.db")
    with sqlite3.connect(config.DB_PATH) as conn:
        conn.execute(
            """
            CREATE TABLE jobs (
                id TEXT PRIMARY KEY,
                profile TEXT NOT NULL,
                prompt TEXT NOT NULL,
                status TEXT NOT NULL DEFAULT 'queued',
                created_at TEXT NOT NULL
            )
            """
        )
        conn.execute(
            "INSERT INTO jobs (id, profile, prompt, status, created_at) "
            "VALUES ('old', 'sdxl_fast', 'legacy', 'succeeded', '2026-01-01')"
        )

    db.init_db()

    with db.connect() as conn:
        columns = {row["name"] for row in conn.execute("PRAGMA table_info(jobs)")}
    assert {"inputs", "parent_id"} <= columns

    row = db.get_job("old")
    assert row is not None
    assert row["inputs"] == []
    assert row["parent_id"] is None
