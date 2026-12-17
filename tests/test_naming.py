from __future__ import annotations

import re

from app import naming


def test_download_name_uses_title_and_timestamp():
    job = {
        "title": "Lone Lighthouse Dusk",
        "prompt": "a lighthouse",
        "created_at": "2026-01-02T03:04:05+00:00",
    }
    name = naming.download_name(job, "abc_00001_.png")
    assert re.fullmatch(
        r"kiyora_v01_lone-lighthouse-dusk_\d{8}-\d{6}\.png", name
    )


def test_download_name_falls_back_to_prompt_and_keeps_extension():
    job = {"prompt": "a quiet harbour at dawn", "created_at": "2026-01-02T03:04:05Z"}
    name = naming.download_name(job, "x.mp4")
    assert name.startswith("kiyora_v01_a-quiet-harbour-at-dawn_")
    assert name.endswith(".mp4")


def test_download_name_numbers_multiple_outputs():
    job = {"title": "Study", "created_at": "2026-01-02T03:04:05Z"}
    first = naming.download_name(job, "a.png", index=0, total=2)
    second = naming.download_name(job, "b.png", index=1, total=2)
    assert "_01.png" in first
    assert "_02.png" in second
    assert first.startswith("kiyora_v01_study_")


def test_slug_cleans_accents_and_punctuation():
    job = {"title": "Café — Night & Day!", "created_at": "2026-01-02T03:04:05Z"}
    name = naming.download_name(job, "x.png")
    assert name.startswith("kiyora_v01_cafe-night-day_")


def test_download_name_marks_rerun_and_revision():
    base = {"title": "Night Market", "created_at": "2026-01-02T03:04:05Z"}
    assert naming.download_name({**base, "source": "retry"}, "x.png").startswith(
        "kiyora_v01_rerun-night-market_"
    )
    assert naming.download_name({**base, "source": "revise-image"}, "x.png").startswith(
        "kiyora_v01_revised-image-night-market_"
    )
