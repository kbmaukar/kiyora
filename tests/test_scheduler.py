from __future__ import annotations


def _mk(dbmod, job_id, profile, created, status="queued"):
    dbmod.create_job({"id": job_id, "profile": profile, "prompt": "x", "created_at": created})


def test_scheduler_prefers_same_profile_as_last_finished(temp_db):
    # last finished job was sdxl; a newer wan job is queued after an older sdxl one
    _mk(temp_db, "old-sdxl", "sdxl_fast", "2026-01-01T00:00:00+00:00")
    _mk(temp_db, "new-wan", "wan_t2v", "2026-01-01T00:00:02+00:00")
    temp_db.update_job("old-sdxl", status="succeeded", completed_at="2026-01-01T00:00:01+00:00")
    _mk(temp_db, "next-sdxl", "sdxl_fast", "2026-01-01T00:00:03+00:00")

    claimed = temp_db.claim_next_job()
    assert claimed["id"] == "next-sdxl"


def test_scheduler_falls_back_to_fifo_without_history(temp_db):
    _mk(temp_db, "a", "sdxl_fast", "2026-01-01T00:00:00+00:00")
    _mk(temp_db, "b", "wan_t2v", "2026-01-01T00:00:01+00:00")
    assert temp_db.claim_next_job()["id"] == "a"


def test_scheduler_stays_fifo_when_nothing_matches(temp_db):
    _mk(temp_db, "a", "sdxl_fast", "2026-01-01T00:00:00+00:00")
    temp_db.update_job("a", status="succeeded", completed_at="2026-01-01T00:00:01+00:00")
    _mk(temp_db, "b", "wan_t2v", "2026-01-01T00:00:02+00:00")
    _mk(temp_db, "c", "flux3_edit", "2026-01-01T00:00:03+00:00")
    assert temp_db.claim_next_job()["id"] == "b"
