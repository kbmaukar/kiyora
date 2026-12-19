# Contributing

By submitting a contribution (a pull request, patch or issue attachment) you
agree that it is licensed under the [Apache License 2.0](LICENSE), the same
licence as the project, and that you have the right to submit it.

Before opening a pull request:

```bash
.venv/bin/ruff check .
.venv/bin/pytest -q -n auto -m critical   # the fast tier CI requires
.venv/bin/pytest -q                       # everything, when you touch setup, launcher or packaging
```

## Tests

Tests should be proportionate: enough to catch a real regression in the behaviour you
changed, no more. CI is lean on purpose, so the required check stays well under a
minute, and the suite should stay that way as it grows.

- **Match the test to the risk.** A small change to well-covered logic needs a small
  test, or none if an existing one already fails without it. Reserve heavier tests for
  core paths and for failures that are costly or hard to notice.
- **Use the cheapest layer that catches the failure:** a unit test first, then an
  in-process API test with a temp database. Anything that needs a subprocess, an
  installed wheel or the launcher is slower and belongs outside the fast tier. Live
  ComfyUI, GPUs, models and paid backends are not CI: run them by hand and say so.
- **Test what a caller can observe.** Name the test after the behaviour, and extend or
  parametrize an existing test before adding another.
- **Keep tests fast and independent.** Wait on conditions rather than sleeping, use no
  network or real models, and share no state, because the fast tier runs in parallel.
- **Remove a test only when something cheaper provably covers it,** and replace it
  before deleting it.

CI has a required **Validate** job (lint, the `critical` tests, a build) and a
conditional **Operations** job for install, launch and packaging. Which paths trigger
which is described in `scripts/ci_applicability.py`, and the fast tier in
`tests/critical_modules.py`.

Keep changes small and focused, keep the frontend vanilla JS/CSS (no build step), and
update `README.md` and the matching doc when behaviour changes.
