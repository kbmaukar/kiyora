from __future__ import annotations

import asyncio

from app import config, db, titles


def test_fallback_title_is_short_and_clean():
    assert titles.fallback_title("  a red fox in snow.  ") == "A red fox in snow"
    long = " ".join(["word"] * 40)
    title = titles.fallback_title(long)
    assert len(title) <= 73
    assert title.endswith("…")


def test_clean_title_strips_prefix_and_quotes():
    assert titles.clean_title('Title: "Night Market"', "x") == "Night Market"
    assert titles.clean_title("<think}\n\n</think\n\nNight Market", "x") == "Night Market"
    assert titles.clean_title("", "a tiny brass key") == "A tiny brass key"
    assert titles.clean_title("   ", "") == "Untitled"


def test_decorate_marks_rerun_and_revision_titles():
    assert titles.decorate("Night Market", "retry") == "Rerun · Night Market"
    assert titles.decorate("Night Market", "revise") == "Revised · Night Market"
    assert titles.decorate("Night Market", "revise-image") == "Revised image · Night Market"
    assert titles.decorate("Night Market", "revise-video") == "Revised video · Night Market"
    assert titles.decorate("Night Market", "ui") == "Night Market"
    assert titles.decorate("Rerun · Night Market", "retry") == "Rerun · Night Market"


def test_summarize_falls_back_without_llm(monkeypatch):
    monkeypatch.setattr(config, "TITLE_LLM", False)
    assert asyncio.run(titles.summarize("a quiet harbour at dawn")) == "A quiet harbour at dawn"


def test_summarize_and_store_updates_job(temp_db, monkeypatch):
    monkeypatch.setattr(config, "TITLE_LLM", False)
    db.create_job({
        "id": "t" * 32, "profile": "sdxl_fast", "prompt": "a quiet harbour at dawn",
        "created_at": db.now_iso(),
    })
    asyncio.run(titles.summarize_and_store("t" * 32, "a quiet harbour at dawn"))
    assert db.get_job("t" * 32)["title"] == "A quiet harbour at dawn"
