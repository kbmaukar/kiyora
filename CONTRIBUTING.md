# Contributing

By submitting a contribution (a pull request, patch or issue attachment) you
agree that it is licensed under the [Apache License 2.0](LICENSE), the same
licence as the project, and that you have the right to submit it.

Before opening a pull request:

```bash
.venv/bin/ruff check .
.venv/bin/pytest -q
```

Keep changes small and focused, keep the frontend vanilla JS/CSS (no build
step), and update `README.md` and `AGENTS.md` when behaviour changes.
