# Contributing

By submitting a contribution (a pull request, patch or issue attachment) you
agree that it is licensed under the [Apache License 2.0](LICENSE), the same
licence as the project, and that you have the right to submit it.

Before opening a pull request:

```bash
.venv/bin/ruff check .
.venv/bin/pytest -q -n auto -m critical   # what CI's Validate runs (~10 s)
.venv/bin/pytest -q               # full suite, run it when you touch setup,
                                  # launcher, runtime or packaging code
```

## Tests

CI's **Validate** job is the required gate and stays well under a minute: lint, the
`critical` tests (run in parallel with `-n auto`, so tests must not share state), a syntax check of every `static/*.js` and a package build.
**Operations** covers what it takes to install, launch and package Kiyora (launcher
and setup scripts, the installed wheel, model handling, overlays, runtime
supervision). It runs for any change that one of the named areas in
`scripts/ci_applicability.py` covers, including unlisted paths, and the CI log prints
which area and path asked for it. Only root docs and a few leaf app modules that
critical tests cover directly skip it, as does frontend work other than
`static/app.js` and `templates/index.html`, which the installed-wheel smoke serves
(Validate runs the syntax check and the UI harness). Run it on demand from the Actions tab
(`run_operations`) or locally with `pytest -m "not critical"`. Budgets: a job is
capped at 5 minutes and a test step at 2.

Pick the cheapest layer that catches the failure:

| Failure to catch | Layer |
|---|---|
| Pure logic, a transformation, a fixture or fake's semantics | In-process unit test, `critical` if it guards a core path |
| A real API route, DB write or job lifecycle | In-process API test against `TestClient` and a temp DB, `critical` |
| Launcher, setup, packaging or sandbox behaviour that needs a subprocess | Operations suite |
| Live ComfyUI, a GPU, a model or a paid backend | Not CI: run it by hand and say so |

Rules for new tests:

- Test what a caller can observe and name the test after the behaviour. Search
  first, and extend or parametrize an existing test before adding another.
- Keep setup cheap: no `sleep` as synchronisation (wait on the condition, with a
  timeout), no network, no real model.
- A test that takes over a second, or runs a subprocess, goes in the Operations
  tier (not `critical`) and states why in its docstring.
- To add a module to the critical tier, add it to `tests/critical_modules.py`.
  Keep that tier fast, in-process and under ~30 s.
- Optional-extra suites (the MCP SDK tests) install the extra from a lock in
  Validate and fail rather than skip when `CI` is set. Test shared tool policy
  against the plain HTTP fake (`tests/fake_kiyora.py`) and keep only the SDK
  boundary in the SDK-gated module. Fixtures close the clients they create.
- Remove a test only when a measured overlap shows a cheaper test catches the
  same regression, and replace before you delete. Line coverage alone does not
  prove that: it only points at candidates.

Keep changes small and focused, keep the frontend vanilla JS/CSS (no build
step), and update `README.md` and `AGENTS.md` when behaviour changes.
