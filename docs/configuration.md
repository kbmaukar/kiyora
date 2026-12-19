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
than falling back. A repository `.env` is not loaded implicitly; export `KIYORA_*`
variables in the service environment.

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
