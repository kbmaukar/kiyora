# Contributing

By submitting a contribution (a pull request, patch or issue attachment) you
agree that it is licensed under the [Apache License 2.0](LICENSE), the same
licence as the project, and that you have the right to submit it.

Before opening a pull request:

```bash
.venv/bin/ruff check .
.venv/bin/pytest -q -m critical   # what CI's Validate runs (~30 s)
.venv/bin/pytest -q               # full suite, run it when you touch setup,
                                  # launcher, runtime or packaging code
```

CI's **Validate** job stays around a minute: lint, the `critical` tests, a JS
syntax check and a package build. The **Extended** job runs the rest of the
suite when setup, launcher, runtime or workflow paths change, or on demand from
the Actions tab. To put a test in the critical tier, add its module to
`CRITICAL_MODULES` in `tests/conftest.py`; keep that tier fast, in-process and
free of timing assumptions.

Keep changes small and focused, keep the frontend vanilla JS/CSS (no build
step), and update `README.md` and `AGENTS.md` when behaviour changes.
