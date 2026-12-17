# Kiyora configuration contract

Kiyora reads one optional TOML file plus process environment variables. Precedence,
from lowest to highest, is:

1. built-in defaults
2. `kiyora.toml`
3. `KIYORA_*` environment variables
4. runtime database settings where an existing API already reads them

The default config file is `$XDG_CONFIG_HOME/kiyora/kiyora.toml`, or
`~/.config/kiyora/kiyora.toml` when `XDG_CONFIG_HOME` is unset. Set
`KIYORA_CONFIG` to choose another file. Relative paths in TOML resolve from the
TOML file's directory; relative environment paths resolve from the process
working directory. Invalid TOML, booleans, or integer values fail startup rather
than falling back. A repository `.env` is not loaded implicitly; use the explicit
legacy migration below or export `KIYORA_*` variables in the service environment.

## Roots

| Root | Default | Override |
| --- | --- | --- |
| config | `$XDG_CONFIG_HOME/kiyora/kiyora.toml` | `KIYORA_CONFIG` |
| mutable data | `$XDG_DATA_HOME/kiyora` | `KIYORA_DATA_DIR` / `[paths].data_dir` |
| mutable state | `$XDG_STATE_HOME/kiyora` | `KIYORA_STATE_DIR` / `[paths].state_dir` |
| cache | `$XDG_CACHE_HOME/kiyora` | `KIYORA_CACHE_DIR` / `[paths].cache_dir` |
| bundled assets | package checkout/install root | `KIYORA_ASSETS_DIR` / `[paths].assets_dir` |

The bundled asset root contains `workflows/`, `templates/`, `static/`,
`studio/templates/`, `studio/samples/`, `loras/`, and the default
`backends.json`. Packaging and hardware tooling must derive packaged-file
lookups from this root. They must not assume the current checkout.

Derived defaults:

- inputs: `<data>/inputs`
- outputs: `<data>/outputs`
- models: `<data>/models`
- ComfyUI inputs: `~/.local/share/ai/inputs` until the T005 service handoff
- recipes: `<data>/recipes.json`
- database: `<state>/kiyora.db`
- logs and error artifacts: `<state>/logs`
- assistant state: `<state>/chat`
- assistant workspaces: `<state>/workspaces`
- staged Guide runtimes: `<state>/guide`

Every derived path has an explicit `KIYORA_*` and `[paths]` or feature-section
override documented by `app.config`.

`LOOM_*` values are not runtime defaults. Legacy stock assistant IDs remain
accepted by the assistant resolver, but Loom data and environment migration is
an explicit operator action.

Portable service commands are opt-in. If `KIYORA_COMFY_COMMAND` /
`KIYORA_LLM_COMMAND` or the matching TOML array is absent, `kiyora start` can
still serve the UI and adopt already-running endpoints, while `kiyora up`
reports that the start command is not configured instead of relying on a
personal script.

## Example

```toml
[paths]
data_dir = "data"
state_dir = "state"
assets_dir = "/opt/kiyora/share"

[server]
host = "127.0.0.1"
port = 7860

[comfyui]
url = "http://127.0.0.1:8188"
command = ["/opt/ComfyUI/.venv/bin/python", "main.py", "--listen", "127.0.0.1"]

[llm]
url = "http://127.0.0.1:8080"
command = ["/opt/llama.cpp/llama-server", "-m", "/models/prompt.gguf"]

[models]
directory = "/var/lib/kiyora/models"

[assistant]
model_guide = "opencode/deepseek-v4.1-flash-free"
admin = true

[security]
webhook_secret = "replace-me"
allow_private_callbacks = false
```

## Explicit legacy migration

Run the copy-only migration with no Kiyora services active:

```bash
python -m app.migration \
  --source /path/to/legacy/data \
  --legacy-config /path/to/legacy/.env
```

`--data-dir` and `--state-dir` can be supplied for a controlled destination.
The operation:

- requires the source to contain a readable `loom.db`
- copies `loom.db` (and SQLite sidecars) to `<state>/kiyora.db`
- rewrites migrated upload paths that point inside the legacy data directory
- copies `logs/` to the state root
- copies `chat/` to the assistant state root
- copies the remaining data tree to the data root
- converts supported `LOOM_*` settings in the explicitly supplied legacy config
  into canonical `kiyora.toml` sections, stored from first creation with mode
  `0600`
- accepts the standard repo-local legacy DB/input/output/log/recipe/chat layout
  beneath the supplied `--source`; refuses documented legacy path overrides
  that would select a different history or media tree instead of silently
  migrating the wrong files
- never deletes or rewrites the source
- writes `<state>/.kiyora-migration-v1.json` only after staged copying succeeds
- refuses any destination containing files unless the marker identifies the
  same source, SQLite fingerprint, and data/state destination pair, with every
  recorded migrated output still present
- refuses an existing `kiyora.toml` unless it exactly matches the generated
  migration config and is owner-only
- refuses overlapping source/data/state roots, linked SQLite inputs, and a
  destination that does not match the app's runtime DB/media roots
- treats a rerun of that same migration as an idempotent no-op

The converted config is created before staged roots are committed. If that
exclusive write fails, no data/state destination is committed. If root commit
fails, newly created config is removed and committed roots are rolled back; a
pre-existing owner-only identical config is preserved. After a successful
commit, rollback is manual and source-preserving: stop Kiyora, verify the marker
source and digest, and remove only the newly created data/state roots. Preserve
any pre-existing identical config unless the operator intentionally reverts it.
Never remove the legacy source as a rollback step.
