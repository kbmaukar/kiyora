# Operations

Commands, services and host nuances. `AGENTS.md` points here for anything beyond
the everyday commands.

## Commands

```bash
kiyora start [-p PORT]  # start the portable UI (default 7860)
                        # (KIYORA_NO_BROWSER=1 skips opening)
kiyora up              # start the UI plus explicitly configured services
kiyora status          # Kiyora / ComfyUI / LLM readiness
kiyora stop [--force]  # stop the UI, keep services
kiyora restart [-p PORT]
kiyora free [--llm]    # unload ComfyUI's cached models (+ stop the LLM)
kiyora-wsl comfy            # start ComfyUI
kiyora-wsl llm              # start the local standard Qwen3-8B prompt enhancer
kiyora doctor           # GPU, RAM, mount, model and service checks
kiyora logs [ui|comfy|llm]  # follow a log (default: the Kiyora app log)
kiyora ask [--admin] "…"  # assistant from the terminal
kiyora mcp            # MCP server for external agents (kiyora[mcp] extra)
kiyora lora ...         # search/add/add-local/verify/remove/convert LoRAs
kiyora kira list        # list Kira workspace clones and branches
kiyora kira land <ref>  # fetch a Kira branch into the repo and show the diff
.venv/bin/pytest -q   # full test suite
.venv/bin/pytest -q -n auto -m critical  # CI Validate tier (fast, parallel)
.venv/bin/pytest -q -m "not critical"  # CI Operations suite (install, launch, packaging)
.venv/bin/ruff check . # lint
```

One-port URLs through nginx on `127.0.0.1:80`: `/` → Kiyora, `/llm/` → prompt
LLM, `/comfy/` → ComfyUI (config: `/etc/nginx/sites-available/kiyora`). The
custom `-p` port is direct-only; the proxy target stays `7860`.

The header shows the **Local │ Paid** scope switch, the **Create │ Studio**
view toggle, and one read-only Ready/Starting/Partial/Offline/Error pill, which
becomes a blinking Generating while the queue is busy. Assistant and Docs are
icon buttons beside Settings.
**Settings → Services** holds three inline service pills (Stack, ComfyUI, LLM);
the first toggles both services, the others toggle one. Starting is asynchronous:
the pills and the header settle only after each health probe succeeds. The
service-status row has amber **Restart Kiyora** and red **Stop Kiyora** buttons;
stopping keeps services up and shows a full-page "Kiyora stopped" notice telling
the user they can close the tab (`#kiyora-stopped`; the page also raises it when
health checks fail outside the restart flow).

## Host nuances

- **Do not put models on `/mnt/c` or `/mnt/e`.** 9p mmap reads are ~100× slower.
  Models live on an ext4 VHDX mounted at `/mnt/ai`, with
  `~/.local/share/ai/models` as a symlink. I/O must stay on ext4.
- **FLUX 3 attention patch:** `/home/dev/.local/opt/ComfyUI/custom_nodes/comfyui_disable_ck_int8_attention`
  disables the checkpoint's INT8 attention kernel, which cannot launch on the
  561.09/CUDA 12.6 driver. Remove it after upgrading to a CUDA 13+ driver.
- **Windows/WSL:** portable `kiyora` does not assume a model disk or personal
  attach script. Configure service commands explicitly or start external
  services separately; managed setup remains a later checkpoint.
- **Restarting the app kills in-flight jobs** and marks them `interrupted`.
- **UI token:** if `KIYORA_UI_TOKEN` is set, every `/api/*` call needs
  `X-API-Token` (the frontend stores `?token=` in localStorage).
- **Remote inputs:** a remote job uploads each reference through ComfyUI's
  `/upload/image` and fetches outputs through `/view`; only local jobs copy
  into `COMFY_INPUT_DIR`. Paid image-edit profiles depend on this.
- **LoRA compatibility has two axes:** key format (fix with `kiyora lora convert`)
  and architecture (block count). Qwen-Image 1.0 has 60 transformer blocks,
  2.1 has 32. A converted 1.0 LoRA on a 2.1 model silently drops blocks. Always
  confirm `N patches attached` with zero `lora key not loaded` warnings.
