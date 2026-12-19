# Kiyora

A local, lightweight prompt-to-media studio for ComfyUI. Prompt, drop an image or
video, pick a profile, and get results — no node graphs.

```
┌──────────────┐   HTTP/SSE   ┌──────────┐   REST + WS   ┌─────────┐
│  Browser UI  │ ───────────► │ FastAPI  │ ────────────► │ ComfyUI │
└──────────────┘              │  :7860   │               │  :8188  │
                              └────┬─────┘               └─────────┘
                                   │
                      SQLite ──────┤
                                   ├──► llama-server :8080 (prompt enhance)
                                   ├──► OpenCode CLI (assistant)
                                   └──► Discord / Telegram webhooks
```

- **Stack:** FastAPI · Jinja2 · vanilla JS · SQLite (WAL) · in-process worker
- **No build step** for the app itself: no Node bundler, Redis or Docker.
- **Single GPU job at a time** by design (target: RTX 4060 8 GB).
- **Localhost-only** by default.
- Optional **OpenCode assistant** with read-only guide and full admin modes.

> **Name:** the product is **Kiyora**. The Python package, `kiyora.db`,
> `KIYORA_*` environment variables, the `kiyora/` output prefix, and
> `X-Kiyora-*` webhook headers use the same name.

---

## Contents

- [Quick start](#quick-start)
- [Commands](#commands)
- [The interface](#the-interface)
- [How a job runs](#how-a-job-runs)
- [Stack lifecycle](#stack-lifecycle)
- [Profiles](#profiles)
- [Remote backends](#remote-backends)
- [Paid (remote GPU)](#paid-remote-gpu)
- [LoRAs](#loras)
- [Output presets](#output-presets)
- [Post-processing](#post-processing)
- [Recipes and Studio](#recipes-and-studio)
- [Assistant](#assistant)
- [Agents (MCP)](#agents-mcp)
- [Webhooks](#webhooks-for-remote-clients)
- [Notifications](#notifications)
- [Sending media in](#sending-media-in)
- [Metrics and logging](#metrics-and-logging)
- [Storage](#storage)
- [Configuration](#configuration-reference)
- [Security and exposure](#security-and-exposure)
- [API](#api)
- [Development](#development)
- [Troubleshooting](#troubleshooting)
- [Known limits](#known-limits)
- [License](#license)

---

## Quick start

```bash
kiyora start
```

`kiyora start` opens <http://127.0.0.1:7860> in your default browser (set
`KIYORA_NO_BROWSER=1` to skip that). The header shows the **Local │ Paid** switch and
one read-only status pill: **Ready** when ComfyUI and the LLM are both up,
otherwise **Starting…**, **Partial**, **Offline** or **Error**; it switches to
a blinking **Generating** while the queue is busy. The three service pills live in
**Settings → Services**: **Stack** starts or stops both, and **ComfyUI** / **LLM**
toggle one at a time. **Restart Kiyora** sits on the service-status row in amber
and red **Stop Kiyora** sits beside it; both keep the services up and interrupt any
queued or running job. Restart reloads the page once the app is back; stopping
covers the page with a **Kiyora stopped** notice so you know to close the tab
(`kiyora stop` from a terminal triggers the same notice).

The **Local │ Paid** switch beside the logo scopes the studio. **Local** is this
machine's GPU; **Paid** is any remote ComfyUI backend, metered or unmetered.
In Paid the header mark and the **Generate** button turn gold, a second
always-visible cue, and the profile picker is ordered cheapest first inside each
category. Switching re-scopes the profile catalogue, History, Metrics and the
budget section; the choice is kept in the address bar (`?mode=paid`) and in the
browser. A job's scope follows the backend it actually ran on, so the two
histories never mix. With no enabled remote backend (the shipped Vast stub is
disabled), Paid stays disabled and **Set up Paid** opens Settings → Paid. Adding
a backend to `backends.json` requires a Kiyora restart before the switch enables.

`kiyora start` starts the UI only. Use `kiyora up` when ComfyUI and LLM start
commands are configured.

### First-time install (one command)

Linux, macOS, or WSL: install for the current user under XDG data, with no
sudo and no system packages:

```bash
curl --proto '=https' --tlsv1.2 -LsSf \
  https://raw.githubusercontent.com/variable-hq/kiyora/main/install.sh | sh
```

The installer creates an isolated venv under `${XDG_DATA_HOME:-~/.local/share}/kiyora`,
links `kiyora` into `~/.local/bin`, and prints the PATH line if needed. Append
`--start` to launch the UI immediately:

```bash
curl --proto '=https' --tlsv1.2 -LsSf \
  https://raw.githubusercontent.com/variable-hq/kiyora/main/install.sh | sh -s -- --start
```

### First run

1. Run `kiyora start`; the UI is at <http://127.0.0.1:7860>.
2. Review and install a fitting public starter with `kiyora setup --plan`, then
   confirm with `kiyora setup --variant <variant-id>`.
3. Configure ComfyUI/LLM commands or endpoints in `kiyora.toml` or via
   `KIYORA_COMFY_COMMAND`, `KIYORA_LLM_COMMAND`, `KIYORA_COMFY_URL`,
   `KIYORA_LLM_URL`, then use `kiyora up` or an already-running ComfyUI.
4. Pick an available profile, type a prompt, and press **Generate**
   (`Ctrl/Cmd+Enter`). Missing models show which files are required.

Editable development remains available with `uv pip install --python .venv/bin/python -e '.[dev]'`.

---

## Commands

One portable command, `kiyora`.

| Command | What it does |
|---|---|
| `kiyora start [-p PORT]` | Start the UI and packaged assets; `--no-browser` or `KIYORA_NO_BROWSER=1` keeps it headless |
| `kiyora up [-p PORT]` | Start the UI, then explicitly configured ComfyUI + LLM commands |
| `kiyora status [--json]` | Readiness for the UI, ComfyUI and LLM |
| `kiyora stop [--force]` | Stop the UI; external services keep running |
| `kiyora restart [-p PORT]` | Restart the UI |
| `kiyora logs [ui\|comfy\|llm]` | Show a log; add `--follow` to tail it |
| `kiyora doctor` | Resolved package, path, asset and service diagnostics |
| `kiyora setup [--yes]` | Propose the fitting public starter setup and install after one confirmation |
| `kiyora models …` | List fit choices and run install, verify or repair operations to a terminal result |
| `kiyora free [--llm]` | Ask ComfyUI to unload cached models; `--llm` stops an owned LLM process too |
| `kiyora ask [--admin] "…"` | Kira from the terminal |
| `kiyora mcp [--transport stdio\|streamable-http]` | Serve Kiyora to external agents over MCP (needs `kiyora[mcp]`); see [docs/mcp.md](docs/mcp.md) |

Bare `kiyora` prints help. Setup uses the same server-side fit and SFW policy
checks as the Model Manager; `--override-exceeds-specs` requires an explicit
choice, while disk and runtime blockers cannot be overridden.

### One local entry point

nginx listens on `127.0.0.1:80` and fronts all three services, so you do not
have to remember ports:

| URL | Service |
|---|---|
| <http://127.0.0.1/> | Kiyora UI and API |
| <http://127.0.0.1/llm/> | Prompt LLM chat + OpenAI-compatible API |
| <http://127.0.0.1/comfy/> | ComfyUI node graph |

WebSockets (ComfyUI) and SSE (Kiyora) pass through. The site config is
`/etc/nginx/sites-available/kiyora` (copy of `deploy/nginx-kiyora.conf`); nginx
starts with systemd. A custom
`kiyora start -p PORT` changes the direct UI port only — the proxy stays on
`7860`, so use the direct URL in that case.

### Typical sessions

```bash
# Starting work
kiyora up                  # everything on

# Or: UI first, services from the header toggle
kiyora start

# Checking
kiyora status
kiyora doctor

# Finished
kiyora-wsl down                # refuses while a job is active unless --force
```

---

## The interface

**Header**

- **Local / Paid** — scopes profiles, History, Metrics and the budget section.
  Paid is disabled until a remote backend is configured and Kiyora restarted.
- **ComfyUI / LLM dots** — green = ready, amber = starting, grey = stopped,
  red = error. Click either one to toggle that service alone.
- **Assistant** — opens the chat drawer.
- **Create / Studio** — the header toggle switches between the prompt panel and
  the project workspace. The scope switch next to it picks Local or Paid.
- **Docs** — the README rendered in-app, plus a **Paths** tab with runtime folders and service endpoints.
- **Settings** — the global power toggle, free-memory and restart-Kiyora actions, live GPU/RAM usage, the assistant provider and studio notes, notifications, paid budget with backend health, recent ledger and confirm-to-spend (Paid scope), and the adult/NSFW policy.

**Create panel**

- **Profile** — what kind of job to run. Grouped **Image / Edit / Video / Utility**.
- **Prompt / Negative** — the description and exclusions.
- **Enhance prompt** — rewrites a short prompt with the assistant provider chosen in Settings → Assistant → Provider (local Qwen by default), the same one Chat uses.
- **Drop zone** — image or video input for edit/animate profiles. It is hidden
  when the selected profile does not use an input.
- **Presets** — quality/effort, aspect, creativity (per profile).
- **Advanced** — raw steps, CFG, width, height, seed, LoRA mode/weights. Model
  filenames sit behind a **Weights · Default / Custom** switch: Default sends no
  overrides, Custom reveals the editable paths.
- **Recipes** — a compact tray above Prompt for saved configurations; apply,
  save, import or manage from the item's icon menu without leaving Create.
- **Generate** — queues the job. `Ctrl/Cmd+Enter` works too.

**Result panel**

Live progress, the output, and actions. The header keeps **Download**,
**Open in folder**, **Delete** and **Re-run** as icons beside the left/right
result arrows; **Use as input**, **Upscale ×2**, **Save as recipe** (or
**Update recipe** when the result was generated with a selected recipe),
compare and **Stop** (running) or **Remove from queue** (queued) sit centered
under the media. A selected recipe's name appears beside the Result heading and
in Details. Finished jobs get a folded **Revise** section.

While a job runs, a live **GPU / VRAM / RAM** line sits under the progress bar.
After the sampler finishes, the bar switches to **decoding / finalizing** and
shows how long the decode has been running. If that phase passes five minutes,
an amber warning appears with a **Stop job** button — VAE decode has no progress
events of its own, so this is the only reliable signal that it is unusually
slow. The same live GPU/RAM meters are in the Metrics pane.

**Remove BG** is now a **Remove BG** profile. **Upscale ×4** is
available in the **Upscale** profile; the Results pane keeps the
faster ×2 shortcut.

Below the actions, **Details** shows exactly what produced the selected
result: the full prompt with an icon **Copy** button inside its box, the
negative prompt with its own copy icon, profile, presets, size, steps,
CFG/guidance, seed, frames, LoRAs with weights, session, backend, source and
duration. **Re-use** loads that profile, prompt and settings into the Create
pane in one click. This works for any job opened from History, not just the
latest one.

Downloads use a readable name: `kiyora_<vX.Y>_<model>_<title>_<YYYYMMDD>_<HHMMSS>.<ext>`
(for example `kiyora_v1.0_flux3_lone-lighthouse-dusk_20261212_183500.png`; the
model tag comes from the profile, see `MODEL_SHORT` in `app/naming.py`). Multiple
outputs get `_01`, `_02`, … before the extension. Rerun/revised jobs carry that
marker in the filename too (for example `kiyora_v1.0_flux3_rerun-…`).

The folded **Revise** section has two paths:

- **Re-run** in the header adds the text to the prompt and generates a fresh result.
- **Submit** uses the current output as **Ref 1** and applies the text to it
  (image → `flux3_edit` by default, video → `vace_edit`; Paid video results
  default to `vace_edit_paid`). Pick another edit
  profile in **Revise with**; add extra references with **Add reference** (up to
  the profile cap). **Compare when done** opens the A/B view against the original
  on success. **Submit** stays disabled until you type a change.

Leave the change empty to re-run the exact same prompt.

**History** — **Select** turns each row into a checkbox for batch work:
**Download** zips the selected outputs under their download names
(`POST /api/jobs/archive`), **Compare** opens two selected images in the A/B
view, and **Delete** removes the selection (running jobs are skipped). A taller
list of 12 jobs per page with thumbnails and a short
AI-generated title (hover for the full prompt). **Newer** / **Older** move
between pages. Re-runs and revisions are marked in the title: **Rerun · …**,
**Revised · …**, **Revised image · …** or **Revised video · …**. Click a job to
load it into Result with its prompt and settings. The small action button removes
a queued job, stops a running one, or deletes a finished result (and its output
files); deleting the result currently open advances to the next available one. **See all** opens a browser gallery of every output, with thumbnails and a filter
box. Clicking a thumbnail reopens that job in the Result pane; extra file chips
open inline. Each card has download, open-folder and delete actions in its
top-right corner.

**Compare** — hover any result image and click **Compare**, or use the ⇄ button
on a history row, to fill slots A and B. The modal switches between an overlay
with a draggable divider, side by side, and a difference blend, and lists the
prompt, seed, size, LoRA and duration rows that differ. **Compare with
reference** opens the same view against the image the job was built from.

**Metrics** — sits above Result with a clickable last-run chip (outcome and age,
or live progress while running; failures open their error log), four basics
(today's count plus success rate, average duration, queue, and P95 — Local only;
the Paid scope swaps P95 for the settled spend), GPU/RAM meters
and **Free memory**. Click the
**Metrics** heading to open `/metrics` for the full breakdown: success rate,
volume, per-profile success and duration, the last seven days, and recent jobs.

**Assistant** — guide/admin chat with optional screen capture. Press `Enter` to
send, `Shift+Enter` for a newline.

---

## How a job runs

1. The UI or API submits a job (`POST /api/jobs`).
2. The profile, presets, LoRA selection and input are validated and stored in
   SQLite. LoRA selection is recorded on the job.
3. A single in-process worker takes the job, renders the profile's ComfyUI graph
   and submits it to the chosen backend.
4. ComfyUI progress is streamed back over its websocket and forwarded to the UI
   as SSE.
5. Outputs are copied to `data/outputs/<job_id>/`, thumbnails are generated, and
   metrics are recorded.
6. Discord/Telegram notifications and an optional signed webhook are delivered.
7. Failures write an error artifact under the resolved state log directory and
   never stop the queue. On restart, interrupted jobs are marked failed rather than left hanging.
8. Queued jobs can be removed before they start, running jobs can be stopped,
   and finished jobs can be deleted together with their output directory.
9. **Submit** in the **Revise** section copies the current output into a new input upload
   (Ref 1), appends any extra references, and queues an edit job with the chosen
   profile (`flux3_edit` for images and `vace_edit_paid` for Paid clips). The new job records
   the original as its parent.

Re-run reproduces the same profile, params, seed and recorded LoRAs. Add text to
**Revise** to queue a new job with an additional direction.

---

## Stack lifecycle

### Normal use

- `kiyora start` starts the UI. Use the header toggle (or `kiyora up`) for services.
- ComfyUI and the LLM are detached process groups: restarting the Kiyora UI does
  **not** stop them.
- `kiyora-wsl down` stops services and the UI; `kiyora-wsl services stop` stops only the
  services and leaves the control surface up.
- Stopping while a job is queued or running is refused. Finish/cancel the job,
  or pass `--force` / `{"force": true}`.
- Logs: `~/.local/state/ai/comfyui.log`, `~/.local/state/ai/llm.log`,
  `~/.local/state/ai/kiyora.log`.

### Freeing GPU and RAM between runs

ComfyUI keeps the models from the last job pinned in VRAM and system RAM, and
the prompt LLM holds roughly 4-5 GB of RAM while idle. On an 8 GB card that is
often the difference between the next run fitting and hitting an OOM.

- `kiyora free` asks ComfyUI to unload cached models and empty its CUDA cache.
  The next job reloads them from `/mnt/ai` (ext4), usually in seconds.
- `kiyora free --llm` also stops the prompt LLM, returning its RAM. Enhance
  prompt fails with `503` and history titles fall back to the prompt text until
  the LLM is started again (`kiyora-wsl llm` or the **LLM** pill in Settings).
- The same action is **Free memory** in the Metrics pane. It is refused
  while a job is queued or running; the API accepts `force: true`.
- For long idle gaps, `kiyora-wsl services stop` returns everything, at the cost of
  a cold ComfyUI start (up to ~60 s).
- Optional ComfyUI tuning: `--cache-ram 2 6` caps how much idle model data
  stays cached in RAM (reloads cost disk time), and `--vram-headroom` keeps a
  little VRAM free for the Windows desktop. `--lowvram` is a no-op on
  ComfyUI 0.48 because dynamic VRAM is enabled by default.

### Windows / WSL

- Services do **not** autostart with WSL. One `kiyora start` per session is enough.
- The model disk is an ext4 VHDX on `E:`. `kiyora start` checks
  `/mnt/ai` first. If it is missing or stale after a reboot or `wsl --shutdown`,
  it re-triggers the elevated `WSL-AI-ModelDisk` task and remounts the disk. The
  check is a no-op (~4 ms) when the mount is healthy.
- Manual fallback, from an **elevated** Windows PowerShell:
  ```powershell
  wsl --mount --vhd "E:\WSL\ai-models.vhdx" --bare
  ```
  Then in Ubuntu:
  ```bash
  wsl.exe -u root -- systemctl start mnt-ai.mount
  ```
- The same task attaches the disk at each Windows logon. Logging off/on is
  gentler than `wsl --shutdown`.
- If the model disk is missing, the UI toggle reports a clear `409` instead of
  starting a broken ComfyUI.
- Reclaiming space on `C:` is optional. Use `diskpart` compaction, never
  `--allow-unsafe` sparse VHD (WSL disables it for data-safety reasons).

---

## Profiles

| ID | Name | Input | Model | Typical time |
|---|---|---|---|---|
| `sdxl_fast` | SDXL (Fast) | — | SDXL + Lightning, 1024² | **1 s warm / ~12 s cold** |
| `sdxl_photo` | SDXL (Juggernaut) | — | Juggernaut Ragnarok, 1024² | **~15–30 s** (30 steps) |
| `sdxl_edit` | SDXL (Edit) | image | SDXL + Lightning img2img | **~5–10 s** (5 steps) |
| `flux3_klein` | Flux 3 Klein | — | FLUX 3 Image Klein int8, 16-step | **~75 s** |
| `flux3_edit` | Flux 3 Klein (Ref) | image ×1–2 | same weights, reference edit | **~2–3 min** |
| `wan_t2v_paid` | Wan 2.2 14B | — | Wan 2.2 A14B high/low-noise fp8 on a paid host | provider-dependent |
| `wan_i2v_paid` | Wan 2.2 14B (I2V) | image | same A14B pair, image-to-video on a paid host | provider-dependent |
| `wan_t2v_paid_fast` | Wan 2.2 14B (Fast) | — | same A14B pair with the 4-step LightX2V LoRA pair baked in | provider-dependent |
| `wan_i2v_paid_fast` | Wan 2.2 14B (I2V Fast) | image | 4-step LightX2V image-to-video on a paid host | provider-dependent |
| `wan_t2v` | Wan 2.2 (T2V) | — | Wan 2.2 TI2V-5B Q8 GGUF | **~3–5 min** draft (480p, 25f, 8 steps) |
| `wan_i2v` | Wan 2.2 (I2V) | image | Wan 2.2 TI2V-5B Q8 GGUF I2V | **~1 min** draft (480p, 25f, 8 steps); **~1 h** at 720p/121f on 8 GB |
| `vace_edit` | Wan VACE (Edit) | video | Wan 2.1 VACE 1.3B | **~13.6 min** (512², 33f, 12 steps) |
| `vace_edit_paid` | Wan VACE 14B | video | Wan 2.1 VACE 14B restyle/edit on a paid host | provider-dependent |
| `remove_bg` | Remove BG | image | rembg u2net (CPU) | **~1–5 s** |
| `upscale` | Upscale | image | Real-ESRGAN 2×/4× | **~3 s** |

The Paid video profiles use a high-noise
and a low-noise model in series, 16 fps, with the step count split between the
two samplers; the `_fast` pair bakes the 4-step LightX2V LoRA into both and
locks CFG at 1.0 for cheap drafts. LoRAs selected in the picker chain into both
A14B models. `vace_edit_paid` is the 14B counterpart to `vace_edit` and is what
Paid-scope video revise uses. See the same guide for sizes and disk headroom.

`flux3_edit` takes up to two references.
Drop or pick them in order — **Ref 1** sets the composition and canvas — and
use the arrows to reorder. Requests above the cap are rejected before queueing.
On the 8 GB card a two-reference FLUX 3 edit takes about 3 minutes; three
references OOM at 16 steps.
Run `kiyora free` before switching model families or after another GPU job.

`sdxl_photo` uses the standard **Juggernaut Ragnarok** checkpoint without the
Lightning LoRA, so it uses ~30 steps.

`sdxl_edit` is img2img on the uploaded image: composition and size come from the
source, and **Edit strength** (denoise) sets how far it moves — about 0.35 for a
retouch, 0.55 for a restyle, 0.75 for a bigger reinterpretation. Crop to roughly
1024² before uploading for the best speed. The Advanced checkpoint picker swaps
in the standard Juggernaut checkpoint.

Lineup notes:

- `sdxl_fast` stays as the 4-step speed draft; `sdxl_photo` is the standard
  photoreal still profile.
- The old `qwen_image`, `flux_schnell` and `kontext_edit` profiles have been
  removed, along with their model files. `flux3_klein` + `flux3_edit` cover the
  current standard FLUX roles.
- The profile menu is grouped **Image / Edit / Video / Utility**; within each
  group it follows the manifest `order`.
- Video stays on Wan 5B Q8 + VACE 1.3B. The larger video models do not fit this
  GPU/RAM pair; see the video section.

"Warm" means the model is already resident. The first job after ComfyUI starts,
or after it evicts a model, also pays disk-load time.

Wan is the slow path on 8 GB. Both `wan_t2v` and `wan_i2v` now **default to a
480p draft** (848×480, 25 frames, 8 steps) and offer **Standard** and **Final**
720p presets. On this GPU a 720p / 121-frame clip is roughly an hour, and most
of that is VAE decode — not sampling. For quick tests use the draft. For
keepers, choose **Final**, start it, and let the decode run; the UI warns after
five minutes of post-sampling.

All three video profiles now decode with **VAEDecodeTiled** (256 px tiles,
64 px overlap, 64-frame temporal chunks) instead of a full-frame VAE decode.
That is the single biggest stability win on 8 GB: the VAE is where VRAM spikes,
not the sampler. Sampling still uses `uni_pc`; the draft presets keep frames
and steps low.

### FLUX 3 Klein weights

FLUX 3 Klein ships from a gated Hugging Face repo. The one-time setup is:

1. accept the FLUX Kommunity license on
   `black-forest-labs/flux-3-image-klein-comfy`;
2. create a **read** token and run `hf auth login`;
3. download `flux3-image-klein-int8-convrot.safetensors` (5.8 GB),
   `qwen3vl_4b_int8_convrot.safetensors` (4.9 GB) and `flux2-vae.safetensors`
   (0.34 GB) into `models/diffusion_models`, `models/text_encoders` and
   `models/vae`.

The token is only a download credential; inference is local. The optional Qwen3.5
9B prompt upsampler is not installed. Kiyora's **Enhance prompt** does the same job
with the local LLM. Both profiles run the distilled model at **16 steps, CFG 1**;
the edit profile resizes each of up to two references to about 1 MP and
samples from their latents.

### Which video models fit this box

| Model | Local on 8 GB / 19 GB? | Notes |
|---|---|---|
| **Wan 2.2 TI2V-5B Q8** | **Yes** | The 8 GB sweet spot. The Q8_0 GGUF is ~5.4 GB, and both Wan profiles use it. 480p drafts are the practical loop. |
| Wan 2.2 14B + LightX2V | No | Two 14B experts (high/low noise) plus the UMT5 encoder; even Q4 exceeds 19 GB of RAM. The official path asks for 80 GB. |
| LTX-2.3 22B | No | 29.5 GB FP8 + 9.5 GB Gemma encoder; ~60 GB RAM with a 16 GB card. Only realistic on a rented 24 GB+/64 GB GPU. |
| HunyuanVideo 1.5 | Marginal | 8.3B, 14 GB minimum with offload, ~25 GB RAM at 480p; slower than Wan 5B here. |

The realistic local split is **Wan 5B for T2V/I2V**, **VACE 1.3B for video
edit**, and **nothing larger until the paid GPU is configured**. LTX-2.3's
synchronized audio is attractive, but it belongs on the paid path, not this
GPU.

### Adding a profile

Create `workflows/<id>/` with two files — no Python changes needed:

```
workflows/my_profile/
├── manifest.json     # metadata, field definitions, param → node mapping
└── workflow.json     # ComfyUI API-format graph
```

`manifest.json`:

```json
{
  "id": "my_profile",
  "name": "My Profile",
  "description": "what it does",
  "kind": "image",
  "order": 50,
  "requires_models": ["checkpoints/foo.safetensors"],
  "input": {"node": "10", "input": "image", "kind": "image"},
  "params": {
    "prompt":   {"node": "2", "input": "text"},
    "negative": {"node": "3", "input": "text"},
    "seed":     {"node": "5", "input": "seed"},
    "filename_prefix": {"node": "9", "input": "filename_prefix"}
  },
  "defaults": {"steps": 20},
  "fields": [
    {"key": "steps", "label": "Steps", "type": "int", "default": 20,
     "min": 1, "max": 50, "advanced": true}
  ]
}
```

Rules:

- `workflow.json` must be **API format**
  (`{"node_id": {"class_type": ..., "inputs": {...}}}`).
- `params` maps a manifest key to `{"node": "<id>", "input": "<input name>"}`.
- `prompt` and `negative` are injected automatically.
- `input` wires an uploaded file into the graph (edit / I2V).
- `filename_prefix` is always namespaced to `kiyora/<job_id>`.
- `requires_models` paths are relative to `KIYORA_MODELS_DIR`.

After adding a profile, restart Kiyora or reload via:

```bash
curl -X POST http://127.0.0.1:7860/api/profiles/reload
```

There is currently no separate "Reload profiles" button; the header **Check**
only refreshes service health.

---

## Remote backends

Local is the default and stays self-contained. You can also point Kiyora at **any
remote ComfyUI instance** — an HF Inference Endpoint, HF Space, RunPod, or
another machine — while Kiyora keeps the queue, history, metrics and notifications.

Copy `backends.example.json` to `backends.json` (gitignored). It ships the local
backend plus the **disabled Vast.ai Paid stub**; the Paid section below covers
that entry. Any other remote ComfyUI is one object in the top-level `backends`
array:

```json
{
  "default": "local",
  "backends": [
    { "id": "local", "kind": "local", "url": "http://127.0.0.1:8188" },
    {
      "id": "remote",
      "label": "Remote ComfyUI",
      "kind": "remote",
      "url": "https://YOUR-COMFY.example",
      "check_models": false,
      "enabled": true
    }
  ]
}
```

The file is always a wrapper object; a bare backend entry is ignored.

With more than one enabled backend the composer shows a **Run on** selector, and
each job records which backend produced it.

| Field | Meaning |
|---|---|
| `id` | stable name stored on jobs |
| `label` | what the UI shows |
| `kind` | `local` gets the startup hint; `remote` does not |
| `url` | ComfyUI base URL |
| `token` / `token_env` | bearer token sent as `Authorization`; prefer `token_env` |
| `check_models` | verify `requires_models` locally. Set **`false`** for remote |
| `enabled` | hide a backend without deleting it |

### What a remote ComfyUI can and cannot do

- **Works:** a GPU-backed VM/pod (Vast.ai, RunPod) or an HF Endpoint/Space
  running ComfyUI. Kiyora uses `/prompt`, `/ws`, `/history`, `/view` and, for
  reference inputs, `/upload/image`, so the remote side must be ComfyUI with the
  same custom nodes and models.
- **Does not work:** task-specific serverless APIs (HF Inference Providers,
  fal, Replicate). They do not speak ComfyUI's graph API and cannot run the
  configured workflow graphs.
- **Inputs:** remote jobs upload each reference through `/upload/image`; local
  jobs copy into `KIYORA_COMFY_INPUT_DIR`.
- **Costs:** remote GPU time is billed by the provider, and endpoints cold-start
  (often 1–5 min).

You can test routing by pointing a second backend at your local ComfyUI URL.

---

## Paid (remote GPU)

Paid routing is for a **remote ComfyUI running on a GPU you rent** or a
self-hosted server. You keep control of the model files and graph stack. The
host's acceptable-use policy still applies; rating policy is enforced in Kiyora
before any remote job is queued.

### Configure

The shipped example entry is a **disabled remote stub**. Replace it with the
address of your compatible ComfyUI host:

```json
{
  "id": "paid-gpu",
  "label": "Paid · Remote GPU",
  "kind": "remote",
  "url": "http://127.0.0.1:8189",
  "check_models": false,
  "enabled": false,
  "tier": "paid",
  "estimate_usd": 0.60,
  "hourly_usd": 0.50,
  "max_usd": 1.0,
  "nsfw_allowed": false
}
```

- `kind: remote` puts it in the Paid scope.
- `enabled: false` keeps the switch off until the instance and tunnel are ready.
- `tier: paid` puts it in the paid budget path.
- `estimate_usd` reserves budget at submit. `hourly_usd` is used to settle the
  actual time-based cost after the job; set it to the rate you actually rent
  (a 24 GB card is cheaper than a 48 GB one).
- `max_usd` is an optional hard ceiling for one job. The effective limit is the
  lower of the profile's `max_usd`, the backend's `max_usd` and the Settings
  per-job cap.
- `nsfw_allowed: false` is the shipped backend default. Rated caller-supplied
  overlays still require both server-side opt-in and a compatible backend.
- `check_models: false` because the model files live on the remote host.
- `token_env` is only needed for a public URL behind a bearer proxy; the SSH
  tunnel needs no token.

The core ships the paid Wan profiles with standard, operator-managed model
filenames. Use `docs/paid-backend.md` to configure and test a host; Kiyora does
not start, stop or bill that host. Reference images for paid edit are uploaded
to the instance's ComfyUI input folder; results are downloaded back into
`data/outputs`.

The Paid video profiles target **Wan 2.2 A14B**, which is the quality jump
over the local TI2V-5B: two fp8 models (high-noise then low-noise) per task, the
UMT5 text encoder and the Wan 2.1 VAE, at 16 fps. Open
**Advanced → Weights → Custom** to match the host's four filenames. 24 GB
handles 480–640p; 48 GB is the
comfortable 720p target, and a 5-second 720p clip at 20 steps takes roughly
10–25 minutes. The T2V pair is 28.6 GB and the I2V pair another 28.6 GB, so plan
on 60 GB of disk for one task and 100 GB for both. The `_fast` pair bakes the
4-step LightX2V high/low LoRA files into the graph and locks CFG at 1.0 for
cheap drafts; the filenames are editable in **Advanced**. Selected catalogue
LoRAs chain into both A14B models, so install the same file on the host first.
`vace_edit_paid` is the Paid video edit profile (Wan 2.1 VACE 14B, fp16 by
default — use a 48 GB card or point `unet_name` at an fp8 build on 24 GB) and
is also the default for revising a Paid video. Base Wan adds no refusal layer,
but the provider's acceptable-use policy still applies.

For development without a pod, `backends.json` may include a `paid-local`
entry: a `remote` backend pointed at this machine's ComfyUI with
`tier: standard`. It activates the Paid scope and exercises the remote upload
and `/view` download path at zero cost; disable it once `paid-gpu` is live. The
paid route logs `paid_reserved`, `paid_settled`, `paid_refused`,
`remote_*` and `backend_probe` events to the resolved state log directory.

Select it under **Run on** in the composer after switching the header to
**Paid**. Paid runs ask for confirmation with the estimate; turn that off with
**Ask before each paid run** in Settings → Paid.

### Budget

**Settings → Paid** is global and visible in both scopes. It defaults to a
**$10 monthly pool** and a **$1 per-job cap**, lists each paid backend with a
health dot and a **Test** button (ComfyUI version, GPU, VRAM, latency), shows
the last five ledger rows with links to their jobs, and holds the **Ask before
each paid run** toggle. The toggle is a UI preference: API callers and Kira's
typed retry are still bounded by the cap and pool, but do not show a dialog.
The worker:

1. reserves the estimate before queueing,
2. blocks if the estimate exceeds the cap or the remaining pool,
3. settles the actual cost when the job finishes,
4. releases the reservation if a queued job is deleted.

The local ledger is a guard, not a billing system; the provider invoice is the
source of truth. A long-running job can settle above its estimate.

### Cost control

- Prefer **480p video drafts** on a 24 GB card. Native 720p is for keepers.
- **Do not upscale video frames** as a default; per-frame upscaling is slow and
  flickers. Use 480p as a draft, then generate the final at 720p.
- **Stills** at 768–1024 then local ×2 upscale are usually worth it.
- The default $1 cap comfortably fits 480p work and a 720p 5-second Wan clip.
  Longer clips on a premium 48–80 GB card can approach it, so raise the cap only
  when you mean to spend more.

### Status API

`GET /api/paid` returns the month, monthly pool, cap, spent, reserved,
remaining, recent ledger rows and configured paid backends.
`GET /api/backends/{id}/probe` checks one backend's ComfyUI and returns its
version, GPU, VRAM and latency.

---

## LoRAs

A LoRA must match the **exact base architecture** it was trained on. Kiyora keeps
a reviewed catalogue in `loras/registry.json` rather than pulling whatever is
popular.

### Catalogue

All SDXL style/detail entries target **`sdxl_photo`**; the SDXL realism and
pixel-art entries also target `sdxl_fast`.

| Group | IDs | What they do |
|---|---|---|
| Photoreal / anatomy | `anatomy-slider`, `detail-slider`, `raw-photo`, `studio-lighting`, `cinematic-lighting`, `product-photo` | Body definition, skin/texture, raw camera look, studio or cinematic light, commercial product shots |
| Illustration | `anime-style`, `ghibli-style`, `comic-portrait`, `heavy-inking`, `watercolor`, `oil-painting`, `3d-render`, `pixar-style`, `fantasy-style` | Anime, Ghibli, comic/ink, watercolour, oil, 3D/Pixar and fantasy looks |
| Logo | `logo-redmond` | Logo/icon generation; trigger `LogoRedmAF, Icons` is appended automatically |
| Existing style | `sdxl-realism`, `pixel-art-xl` | Photoreal SDXL and pixel art |
| Speed | `sdxl-lightning-4step` | Built into `sdxl_fast`; never offered as an adapter |

Most of the new SDXL entries are NTC **slider** LoRAs (MIT): positive weights
increase the effect, negative weights reverse it. Kiyora appends their trigger
words automatically. `watercolor`, `3d-render` and `logo-redmond` are full
concept LoRAs. At most **2** adapters are applied per job.

The new profiles declare `lora_base`, so the LoRA panel appears for **SDXL
Photo**, **Qwen Omni/Edit**, **FLUX 2/3**, **Wan** and **VACE**. Speed LoRAs stay
bound to the profile whose graph already embeds them.

Three modes in the composer:

| Mode | Behaviour |
|---|---|
| `Off` | no adapter LoRAs |
| `Auto` | picks up to 2 matching catalogue entries, deterministically |
| `Suggest` | shows matches with reason and weight, pre-checked |
| `Manual` | tick entries and set weights yourself |

Speed LoRAs (SDXL Lightning, Qwen 8-step) are **built into their workflows** and
are never offered as adapters, so they cannot be stacked twice. At most **2**
adapter LoRAs apply per job — on an 8 GB card each one adds weights and pushes
layers back to CPU.

### Managing the catalogue

```bash
kiyora lora search --base sdxl                 # licensed candidates
kiyora lora search --base flux --any-license   # include other/none licences
kiyora lora add nerijs/pixel-art-xl \
  --profiles sdxl_fast \
  --tags pixel-art,retro --triggers "pixel art" \
  --append-triggers --weight 0.8
kiyora lora verify        # files, hashes, key format
kiyora lora list
kiyora lora remove pixel-art-xl
```

- **Discovery is interactive; generation never downloads.** A mid-queue fetch
  would block the worker and cannot be validated.
- **Licence allow-list** (`apache-2.0`, `mit`, `openrail++`,
  `creativeml-openrail-m`, …). Others need `--any-license`.
- **safetensors only.** `.pt`/`.bin`/`.ckpt` are pickles that execute code.
- Entries pin the repo `revision` and record `sha256`; `kiyora lora verify` re-checks.
- Search filters out ControlNets, diffusers components and files over 1.5 GB.

### Converting a diffusers-format LoRA

Many Hub LoRAs ship diffusers naming:

```
transformer.transformer_blocks.0.attn.to_k.lora.down.weight
```

ComfyUI wants:

```
diffusion_model.transformer_blocks.0.attn.to_k.lora_down.weight
```

Convert in place:

```bash
kiyora lora convert path/to/lora.safetensors --out models/loras/name.safetensors
```

It rewrites only the safetensors **header** and copies the tensor bytes
untouched, so bfloat16 and every other dtype stay bit-exact. Handles
`.lora.down/.lora.up`, `.lora_A/.lora_B`, and the PEFT
`.lora_A.default.weight` variant.

**Format is not the only compatibility axis.** A LoRA must also match the base
model's *architecture*:

| Qwen-Image generation | Transformer blocks |
|---|---|
| 1.0 | 60 |
| 2.1 (this install) | 32 |

A 60-block LoRA on a 32-block model loads the first 32 blocks and silently drops
the rest. `kiyora lora verify` checks key format, not block count. After adding a
LoRA, generate once and confirm the ComfyUI log shows `N patches attached` with
no `lora key not loaded` lines.

### Trigger words

Many style LoRAs only activate when their trigger phrase is present.
`--append-triggers` adds missing triggers at submit time and records them in
`params.trigger_injected`. Example: the same seed produced 39,574 unique colours
without the trigger and 26,071 with `"pixel art"` appended.

### What is recorded

`job.params.loras` (id, weight, sha256) and `job.metrics.loras` are stored, so
**Re-run reproduces the image exactly** and slow jobs explain themselves.

---

## Output presets

Three axes, declared per profile because the levers differ:

| Axis | Where it applies | Maps to |
|---|---|---|
| **Quality / Effort** | all | resolution (image, Wan T2V/I2V), steps/frames |
| **Aspect** | image profiles, Wan T2V/I2V | width × height, snapped to 64 px (16 px for Wan) and clamped |
| **Creativity** | Wan, VACE | guidance / CFG |

Distilled / few-step profiles (SDXL Lightning and FLUX 3 Klein) are locked to
CFG 1.0 and a small step count, so **Creativity
is not offered there**.

### What the quality presets mean

| Profile | Draft | Standard | High / Final |
|---|---|---|---|
| `sdxl_fast` | 768² | 1024² | 1280² |
| `sdxl_photo` | 768² · 20 steps | 1024² · 30 steps | 1216² · 35 steps |
| `flux3_klein` | 768² · 12 steps | 1024² · 16 steps | 1216² · 20 steps |
| `vace_edit` | 12 steps | 20 steps | 28 steps |
| `wan_t2v` | 480p · 1 s · 8 steps | 720p · 2 s · 12 steps | 720p · 5 s · 20 steps |
| `wan_i2v` | 480p · 1 s · 8 steps | 720p · 2 s · 12 steps | 720p · 5 s · 20 steps |

Precedence is **manifest defaults → preset values → explicit Advanced fields**,
so anything you type yourself always wins.

The UI keeps the two views consistent: changing **Aspect** or **Quality**
rewrites the **width/height** fields to the values the server will actually use.
Editing width or height directly switches the affected pickers to **Custom**, so
the preset labels never claim a size you have overridden. Non-square aspect
ratios are honored for every profile with an Aspect picker.

---

## Post-processing

Utility profiles cover the CPU/GPU finishing steps:

| Action | Where | Notes |
|---|---|---|
| **Remove BG** | **Remove BG** profile | CPU (`rembg`, u2net), ~1–5 s, writes RGBA PNG; takes an image input |
| **Upscale ×2 / ×4** | **Upscale** profile | GPU (`RealESRGAN_x2`/`x4`); the Results pane keeps a ×2 shortcut |
| **Denoise** | API (`POST /api/jobs/{id}/enhance`) | CPU (`cv2.fastNlMeans`), strength 0–15 |

Utility jobs use the normal queue, so they get progress, metrics, history,
notifications and the same prompt/settings record. Background removal is also
still available through the `enhance` API for scripting.

This makes **draft-then-upscale** practical: render at 512², then upscale, rather
than diffusing at final resolution.

---

## Recipes and Studio

**Recipes** are saved configurations without the prompt: profile, preset picks,
Advanced values, LoRA selection/mode and negative prompt. Because the LoRA list
is stored, a recipe carries your own adapters into a repeatable preset.
Reference inputs are saved as an ordered set of kinds and original file names,
never as upload ids. Applying a recipe shows the expected Ref 1…N names and
warns if the attached files differ, so you can replace them or confirm before
generating instead of silently reusing a stale upload.

Recipes live in the **Recipes** tray above Prompt in the Create panel. Save the
current configuration or apply a recipe with its check icon; the item's icon
menu holds **Update from current**, edit its name/description/prompt suffix,
duplicate or delete. **Import** accepts one recipe object matching the
`POST /api/recipes` body, pasted or loaded from a `.json` file (the files in
`samples/` work as-is). Applying a recipe selects it; generating then stamps
that recipe's name on the result, and the result's action becomes **Update
recipe** (replacing **Save as recipe**) to capture that job's exact profile,
seed, params, references and LoRA weights back onto the selected recipe.

**Studio** is a dedicated view for a workflow project, opened from the header's
**Create │ Studio** toggle. Projects and starters are grouped under **Image**
and **Video**, collapsed until they hold projects. It follows three phases:

![Studio board with accepted takes and a cast member](docs/screenshots/studio-board.png)

- **Draft** — one board item gets up to eight cheap takes (SDXL Fast by
  default) with random seeds, so you can find the direction before committing.
- **Lock** — pick a finished take and lock it. Studio snapshots the prompt,
  negative, seed, params, LoRAs, presets and media kind, and registers the output
  as a reference. Choose **Edit reference** to continue through an edit profile
  with the lock as Ref 1, or **Prompt + seed** to stay on the same text-to-image
  model. Locking does not delete the other draft takes.
- **Produce** — add items (panels, frames, views, shots) and generate takes
  against the lock. Project defaults apply first, item overrides win, and the
  accepted take becomes the continuity reference for the next item. **Accept**
  marks the take you keep; **Unlock** clears the anchor without touching jobs or
  outputs.

A **Video project** drafts with Wan 2.2 T2V, locks a clip, then restyles or
extends it with the VACE edit profile, or re-rolls the same prompt and seed.
Lock a still in a video project instead and Studio animates it with Wan I2V.
Once clips are accepted, **Stitch clips** joins them in board order and the
result downloads from the board footer.

**Batch add items** turns a list of prompts, one per line, into board items, with
an option to queue a take for each. Drafting, batch and item takes all share the
normal job queue, so the GPU still runs one job at a time.

**Batch Edit** projects bring in existing images: **Add images** stages the
sources, one instruction applies to all, and each image becomes a board item.
**Add & edit all** queues them; **Run pending** retries anything without a take.
**Assets** moves cast, pinned references and the look between projects, or
through an exported zip bundle.

The rail groups projects under **Image** and **Video**. Both start collapsed,
open on their own when they gain a project or hold the open one, and can be
folded by hand; the choice is remembered. In the inspector, **Area** opens a
rectangle selector on the item's source image. The area is saved with the item
and shown on its preview. Generating with an image-edit profile crops the area
(plus some surrounding context), sends it with the whole image as context, then
pastes the result back, so everything outside the box stays pixel-identical.
Text-only profiles refuse an item that has an area.

The inspector leads with the item **Label**, then folds its controls into
collapsible **Draft**, **Cast**, **Parameters**, **References** and **Takes**
sections. Every finished take carries **Accept**, **To cast**, **Compare**,
**Lock this** and a **Pin** action, with **Save** and **Delete** icons on the
active take.

The board's project brief holds the **Description** and **Pinned references**:
attach files or pin a finished take and it fills a free reference slot after the
item's own continuity and cast. **Parameters** exposes the chosen profile's own
fields (frames, steps, CFG, strength) and its preset axes (quality, aspect,
creativity), with a blank value inheriting from the project. **References** lets
you pick exact takes instead of following the project order, and the selection
is capped by the profile. Both are saved with the item.

**Cast** names the reusable ingredients of a project: a character, style,
location or prop, each with an optional prompt snippet, negative and reference
media. Save one from a finished take, from the locked direction, or prompt-only;
then tick it in any item's **Cast** list. Its snippet joins that item's prompt,
and its reference fills a free slot after the item's own continuity.
**Compare** on two takes opens the A/B modal, and **Accept A** / **Accept B**
branch the item to the winner without leaving the comparison.

![Editing a cast member](docs/screenshots/studio-cast.png)

The board footer exports the accepted takes: a **sprite sheet** of every still,
a **ZIP** of the outputs (plus the last stitch), or a **slideshow MP4** of two or
more stills. One export per format is kept, so exporting again replaces it, and
deleting the project deletes its exports.

**New Project** asks for **Image** or **Video** first, then offers a flat
Template list. The starters are generic workflows, not subject-specific
examples: **Canvas**, **Image Series** and **Batch Edit** for stills, and
**Motion** and **Clip Series** for clips. **Canvas** and **Motion** start with
an empty board; the two series starters open with a filled
draft prompt and a board of four generic shots to rename or replace. Projects
made from the earlier starters (`free`, `hero`, `character`, `comic`,
`character_sheet`, `environment`, `storyboard`, `video`, `video_free`,
`animation`, `shot_sequence`, `motion_cycle`) keep working through an alias
table. The clean
source and package ship no starter preview takes. An operator-configured assets
root may supply core starter samples, and missing or outside-root files are
omitted; overlay-origin templates intentionally do not publish preview samples.
The Studio rail no longer offers legacy session tags;
`POST /api/studio/import-sessions` still imports them for older data. Studio
jobs write to `data/outputs/<project-slug>-<job-id>/`, so a project's outputs
stay together.

### Sample: minimal logo recipe

`samples/logo-recipe.json` is loaded as **Sample · Minimal Logo**. Apply it, then
start the prompt with the brand and motif:

```text
vector logo for "NORTHWIND", a geometric pine tree inside a circle
```

The recipe supplies `sdxl_photo`, the **LogoRedmond** LoRA, 1024² square,
30 steps, CFG 5, a fixed seed, the negative prompt, and this prompt suffix:

```text
minimal flat vector logo, two-color ink, centered, generous negative space,
crisp edges, white background, no gradients, no photorealism, no mockup
```

It is a reference, not a locked template: change the brand and motif, generate,
then **Update recipe** on the result if you settle on a better look. Recipes
never store the base prompt, so keep that part with the recipe name or in your
notes.

### Sample: fashion portrait

`samples/anatomy-recipe.json` is **Sample · Fashion Portrait**. It uses
`sdxl_photo`, **CFG 5** so the negative prompt is real, a fixed seed, and two
adapters: `anatomy-slider` at 1.5 and `detail-slider` at 0.8. Start the prompt
with a clothed subject and setting; the sliders supply anatomy and surface
detail.

Save the last job as a recipe from the API:

```bash
curl -X POST http://127.0.0.1:7860/api/recipes/from-job/<job_id> \
  -H 'Content-Type: application/json' -d '{"name":"Moody portrait"}'
```

Add `"id":"<recipe_id>"` to update an existing recipe from that job instead of
creating a new one; its name, description and prompt suffix are kept.

---

## Kira (assistant)

The **Assistant** button opens **Kira**, the studio assistant built into Kiyora.
Kira wraps the local [OpenCode](https://opencode.ai) CLI with two project
agents:

The access below assumes the sandbox described under **Confinement**; without
it, only OpenCode's permission rules apply.

| Mode | Agent | Default model | Access |
|---|---|---|---|
| **Guide** (default) | `kira-guide` | `opencode/deepseek-v4.1-flash-free` (200k, $0) | Live UI snapshot, catalogue and typed stack tools. No repository, no shell, no logs. Web fetch limited to an allowlist of documentation sites. |
| **Admin** | `kira-admin` | `opencode-go/deepseek-v4.1-flash` (500k, paid) | Repository (including `.git`), `data/` and models read-only, plus shell for inspection. Under the sandbox every write fails with `EROFS`; it returns patches. |
| **Admin + Workspace** | `kira-admin` | same | A throwaway clone per chat is the only writable tree. Edit, test and commit there; the real repo stays read-only. |

The toggles are in the drawer header. Guide mode is **enforced by OpenCode
permissions**, not just by a prompt, so prompt injection cannot turn it into a
shell. A small selector next to the toggle switches between the free and paid
Flash tier; the choice is remembered in this browser and validated server-side.

**Confinement.** Interactive Chat runs execute under
[bubblewrap](https://github.com/containers/bubblewrap) with
`opencode run --standalone` when bubblewrap is available and
`KIYORA_CHAT_SANDBOX` is `auto` (default) or `strict`, so tool calls happen inside
the namespace rather than in OpenCode's shared background service. Without
bubblewrap, `auto` runs with no filesystem boundary, `strict` refuses to run, and
`off` disables the namespace. In that state Guide runs from a staged working
directory (not a boundary) and Admin uses the Kiyora process's own permissions with
auto-approved tool calls. Under bubblewrap, OpenCode's `worktree/`, `repos/`,
`snapshot/` and `shell/` stores are masked and only its session database is
writable. `~/.ssh`, `~/.aws`, `~/.gnupg` and the Windows drives are masked, but
repo files such as `.env` stay readable in Admin. Host-level commands (`sudo`,
`systemctl`, `mount`, `dd`, `git push`, `kiyora stop/restart`) are denied by
permission rules, and a Workspace clone has no git remote to push to. The one-shot
**Enhance prompt** rewrite through OpenCode uses the tool-free `kira-prompt` agent
(every action denied); it does not go through the sandbox or the `strict` check.

Under bubblewrap, **Guide** does not mount the repository at all. It runs from a staged runtime
under `~/.local/state/kiyora/guide/<session>` with only its agent, the skills, the
action plugin and `data/chat/` (the live snapshot and catalogue). Shell
interpreters and network clients are masked on top, so Guide cannot inspect
code even if a tool rule changes.

Under bubblewrap, **Admin** mounts the repo, `.git`, `data/` and the models read-only. Shell works
for `git log`, `rg` and similar, but an edit or commit fails with `EROFS`.

**Workspace** creates a `git clone --dissociate` per chat under
`~/.local/state/kiyora/workspaces/`, removes its `origin`, and works on a
`kira/<session>` branch. `rm -rf` and other destructive cleanup are fine there.
The clone starts from `HEAD`, so uncommitted work in the real tree is not
visible inside it. Land it from the real repo:

```bash
kiyora kira list
kiyora kira land <session>
```

The first command shows the clones and branches; the second fetches the branch,
prints the diffstat and leaves the merge to you. Set `KIYORA_CHAT_SANDBOX=strict`
to refuse to run without bubblewrap, or `off` to disable the namespace
(permission rules still apply). The namespace confines the filesystem, not the
network: Kira can still reach Kiyora's own API and ComfyUI on localhost.

**Actions.** Kira can repair the stack through typed tools, not a shell:
`kiyora_status`, `kiyora_doctor`, `kiyora_logs`, `kiyora_start`, `kiyora_free` and
`kiyora_retry`. `kiyora_start` re-attaches a detached model disk before starting
ComfyUI, waits for the health probe and returns the new dot state. `stop` and
`restart` remain in **Settings → Services** because they kill in-flight work.

Kira can also work the Studio and queue jobs when you ask: list profiles and
jobs, generate, revise, and run draft → lock → produce (`kiyora_generate`,
`kiyora_studio_draft`, `kiyora_studio_lock`, `kiyora_studio_generate_item`,
`kiyora_studio_accept` and the read tools). They are the same tool definitions
that `kiyora mcp` serves to external agents ([docs/mcp.md](docs/mcp.md)), run
through Kiyora's own API with Kira's per-turn token, in Guide and Admin alike.
Paid profiles are refused (start those in the UI), the queue is capped at 8
jobs, and deleting, settings and uploads are not tools.

The terminal `kiyora ask` uses the same `kira-guide` agent, so it follows Guide's
UI-only scope; use `kiyora ask --admin` when you want it to read the repository.

Kira's voice is a creative director who also knows the machinery: warm, alert
and idea-forward on prompts and style, precise on operations. Guide and Admin
share the same personality; only capability changes. Replies stay short — answer
first, one recommendation, then the exact next step. For a creative ask, expect
2–3 named directions with starter prompt language, a pick, and one narrowing
question. Ask for “more detail” when you want the longer explanation.

What Kira can see:

- `AGENTS.md` plus `docs/assistant-map.md`, a curated index of modules, API
  groups, UI element ids and “where to change what” recipes. Both are loaded
  automatically at session start.
- `data/chat/ui-state.json`, written before each message: service states,
  available profiles, recent jobs, counts, non-secret settings and a compact
  snapshot of the current browser view, including the open panel/tab and a
  bounded list of visible controls (id, label, value, disabled).
- An image if you press **Share screen**, choose **Attach image**, or paste/drop
  a JPEG, PNG or WebP file. One image rides with the next message; captures are
  stored locally and pruned after 20.

Replies can link straight to a screen: `/?panel=settings&tab=services`,
`/?view=studio&project=<id>`, `/?job=<id>` or `/?chat=1`. Those URLs also open
the right place when pasted into a new tab.

**Stop** interrupts a reply in progress: the run is cancelled, the partial
answer stays marked as stopped, and the input is immediately ready for another
prompt. The turn is not rewound from the session history. Restarting Kiyora
starts a fresh assistant session automatically.

Reusable prompts, commands and snippets come back in fenced code blocks with a
**Copy** button. It writes the exact text, including spacing and newlines, so a
manual copy with stray spaces is unnecessary.

The drawer shows Kira's name and measured context (`context 42k / 200k` free,
`/ 500k` paid), which turns amber from 60% and red from 85%. Hovering (or
keyboard-focusing) the context reveals **Compact**. OpenCode auto-compacts at
160k on the free 200k window and 400k on the paid 500k window; Kiyora's pre-flight
queues a compaction at the same thresholds before the next prompt, keeping the
last 12k tokens and 100k of paid reserve for the in-flight request and the
summary.

Suggested prompts are capped at three and scroll horizontally when they do not
fit. Job-derived chips come from `/api/chat/suggestions`: the latest job's
failure adds **Fix the last failure**, and a persisted `rerun_streak` of two or
more adds **Stop rerunning**. The drawer adds live service chips while ComfyUI
or the prompt LLM is not running, ordered after the failure. With no triggers it
falls back to three general prompts. Clicking a chip loads its wording into the
composer.

### Terminal assistant

```bash
kiyora ask "Why is ComfyUI not ready?"
kiyora ask --admin "Inspect the last failed job and fix it."
```

### Skills and resources

Kira loads three project skills on demand:

- `prompt-craft` — reference decomposition, lighting, lens, composition,
  profile patterns and negative prompts.
- `comfy-troubleshooting` — failures, OOM, missing models, LoRA mismatches,
  service outages and decode stalls.
- `model-selection` — profile, checkpoint, LoRA, aspect, preset and backend
  choices, including saved recipes.

`data/chat/catalog.json` is regenerated before each message with the full
profile fields/defaults, LoRA catalogue and saved recipes. `Settings → Generation →
Studio notes` is a short preference list (styles, aspect, negatives, hardware
limits) that Kira applies unless the current request overrides it.

### Enhance prompt

**Enhance** uses the assistant provider selected in `Settings → Assistant →
Provider`, the same provider Chat uses. With no explicit choice that is **Qwen
Local**, the local 8B rewriter: fast, offline, no session. Choosing **OpenCode**
sends Enhance through Kira's `kira-prompt` agent instead. If the selected provider
fails, Enhance shows the error and keeps your prompt; it never falls back to another
provider.

The **Describe as prompt** action on an image result attaches that result to
Kira and asks for a reusable prompt.

The terminal variant uses the same agents and repo context. It does not write the
live UI snapshot, so use the UI assistant when asking about the current screen.

### Configuration

```ini
KIYORA_CHAT_MODEL_GUIDE=opencode/deepseek-v4.1-flash-free
KIYORA_CHAT_MODEL_ADMIN=opencode-go/deepseek-v4.1-flash
KIYORA_CHAT_VISION_MODEL=    # optional image fallback; empty = selected model
KIYORA_CHAT_AGENT_GUIDE=kira-guide
KIYORA_CHAT_AGENT_ADMIN=kira-admin
KIYORA_CHAT_ADMIN=1          # 0 forces guide mode server-side
KIYORA_CHAT_TIMEOUT_S=300
KIYORA_CHAT_MAX_IMAGE_MB=10
KIYORA_OPENCODE_BIN=~/.opencode/bin/opencode
```

The wrapper shells out to `opencode run --format json` per message, streams text
and tool events over SSE, and keeps the session id so follow-ups have context.
Chat history also lives in `localStorage`; **Clear** drops both, and a Kiyora
restart starts a new session. The server validates the requested model against
the curated free/paid Flash catalog.

The assistant reads the effective `settings.nsfw_enabled` value from the live
UI state. With it off, it keeps answers non-explicit. With an explicit advanced
opt-in, lawful adult content is allowed; it still refuses sexual content
involving minors, non-consensual imagery and illegal content.

---

## Agents (MCP)

`kiyora mcp` lets external agents (VS Code, Claude Desktop, Copilot and others)
drive a running Kiyora through the Model Context Protocol: list profiles,
generate and revise, and run the Studio draft → lock → produce flow. It is a
thin adapter over the HTTP API, so the queue, paid budget and rating policy
still apply. Paid profiles are off for agents unless `KIYORA_MCP_ALLOW_PAID=1`,
the queue is capped for agents, and delete, stop, restart and settings are not
exposed. Setup, tools and the safety model are in [docs/mcp.md](docs/mcp.md).

---

## Webhooks for remote clients

Both delivery models are supported:

- **Pull** — poll `GET /api/jobs/{id}`, then download `/media/outputs/...`.
- **Push** — pass `callback_url` when creating a job.

```bash
curl -X POST http://127.0.0.1:7860/api/jobs \
  -H 'Content-Type: application/json' \
  -d '{"profile":"sdxl_fast","prompt":"a lighthouse",
       "callback_url":"https://example.com/hooks/kiyora"}'
```

The callback is `POST`ed as JSON when the job finishes (success **or** failure)
with absolute media URLs and byte sizes:

```json
{
  "event": "job.succeeded",
  "job": {
    "id": "...",
    "profile": "flux3_edit",
    "status": "succeeded",
    "inputs": [{"id": "u1", "kind": "image", "name": "pose.png", "url": "https://host/media/inputs/u1"}],
    "parent_id": null,
    "metrics": {"total_ms": 1021}
  },
  "outputs": [{"kind": "image", "path": "...", "url": "https://host/media/outputs/...", "bytes": 763752}],
  "media_token": null
}
```

- Signed with `X-Kiyora-Signature: sha256=<hmac>` when
  `KIYORA_WEBHOOK_SECRET` is set (HMAC-SHA256 over the raw body).
- `job.inputs` lists the ordered references (id, kind, original name, absolute
  URL) and `job.parent_id` links a revision to the result it came from.
- Retried at 1 s, 4 s, 12 s; every attempt is recorded in `deliveries`.
- Set `KIYORA_PUBLIC_URL` so URLs are reachable from the client.
- `POST /api/webhooks/test` fires a test payload and returns a clean `400` for an
  unreachable target.
- Private-address callbacks are allowed by default (single-user tool); set
  `KIYORA_ALLOW_PRIVATE_CALLBACKS=0` if you expose the app.

---

## Notifications

### Discord (no bot needed)

1. Discord → Server Settings → **Integrations** → **Webhooks** → **New Webhook**.
2. **Copy Webhook URL**.
3. Kiyora → **Settings** → paste → **Test Discord** → **Save**.

Outputs are attached directly (Discord cannot fetch `127.0.0.1`). Files over
~8 MB are replaced with a thumbnail plus a note. Only `discord.com` /
`discordapp.com` webhook URLs are accepted. Attachments use the same
`kiyora_v01_<title>_<timestamp>` download names as the UI and API, and captions
show the reference count when a job used more than one.

### Telegram (bot token)

1. Message **@BotFather** → `/newbot` → copy the token.
2. Send your bot any message.
3. Get the chat ID:
   ```bash
   curl -s "https://api.telegram.org/bot<TOKEN>/getUpdates" \
     | grep -o '"chat":{"id":[-0-9]*'
   ```
4. Kiyora → **Settings** → paste token + chat ID → **Test Telegram** → **Save**.

Limits: photos ≤10 MB, videos ≤50 MB. Larger outputs send a thumbnail.

### Per-job toggles

The composer has **Discord** / **Telegram** checkboxes. **Settings** holds the
defaults, applied when a job does not override them.

---

## Sending media in

Kiyora can receive images/videos from external bots and either **generate
immediately** or **park them in the inbox**.

### HTTP intake

The shared secret is `KIYORA_INTAKE_TOKEN` in the process environment or TOML.
Read it with `grep INTAKE .env`.

```bash
curl -X POST http://127.0.0.1:7860/api/intake \
  -H "X-Intake-Token: $KIYORA_INTAKE_TOKEN" \
  -F "file=@photo.jpg" \
  -F "prompt=change the background to a beach" \
  -F "profile=flux3_edit"
```

- With `prompt` → a job is queued (Discord + Telegram notify by default).
- Without `prompt` → `{"status": "inbox", ...}`; attach it later in the UI.
- `X-Intake-Token` must match `KIYORA_INTAKE_TOKEN`.

### Telegram inbound

Set in `.env`:

```ini
TELEGRAM_BOT_TOKEN=123456:ABC...
TELEGRAM_CHAT_ID=123456789
TELEGRAM_INBOUND=1
```

Then send your bot an image or video:

- **with a caption** → queued using `telegram_default_profile`
  (`flux3_edit` for images, `wan_i2v` for video by default)
- **without a caption** → parked in the inbox, with a reply explaining what to do

Telegram's Bot API downloads files up to **20 MB**, so inbound video should be
short. Use the web UI for large uploads.

The Telegram profile picker stays on Local profiles because an inbound caption
has no spend-confirmation step. Explicit API callers can name a Paid profile;
the pool and per-job cap still guard the run.

---

## Metrics and logging

### Metrics

`GET /api/metrics`, the compact **Metrics** pane and the `/metrics` page show:

| Metric | Meaning |
|---|---|
| `total` | all jobs ever |
| `counts` | by status (queued/running/succeeded/failed/cancelled) |
| `success_rate` | succeeded ÷ finished |
| `avg_duration_ms`, `p95_duration_ms` | end-to-end job time |
| `by_profile` | volume per profile |
| `last_7_days` | daily counts |

Per job, `metrics` records `queue_wait_ms`, `submit_ms`, `total_ms`, `run_ms`
and output count, so GPU slowness is separated from queue/network overhead.

### Logs

```
~/.local/state/kiyora/logs/app.log
~/.local/state/kiyora/logs/events.jsonl
~/.local/state/kiyora/logs/errors/<job>.txt
```

Key events: `job_queued`, `job_started`, `job_submitted`, `job_succeeded`,
`job_failed`, `job_cancelled`, `job_interrupted`, `notify_failed`,
`upload_received`, `intake_received`, `stack_control`, `chat_message`.

```bash
tail -f ~/.local/state/kiyora/logs/app.log
tail -f ~/.local/state/kiyora/logs/events.jsonl | jq -c '{event, job_id, error}'
```

### Error handling

- Every failure is caught per job; one bad job never stops the queue.
- The error, error type and full traceback are stored. The UI links to
  **Open full error log**.
- `job.error_type` distinguishes `WorkflowError` (bad input/config),
  `ComfyError` (GPU/ComfyUI), `interrupted` (server restart) and `cancelled`.
- On restart, `running` jobs are marked failed/interrupted with an artifact.
- Notifier failures are logged and recorded in `deliveries`; they never fail the job.

---

## Storage

Mutable state uses XDG roots rather than the checkout:

```
~/.local/share/kiyora/
├── inputs/
├── outputs/<job>/
├── thumbnails/
└── recipes.json

~/.local/state/kiyora/
├── chat/
├── logs/
├── workspaces/
├── guide/
└── kiyora.db
```

Model weights stay under `KIYORA_MODELS_DIR` (default
`~/.local/share/kiyora/models`), outside the repo.

> **Do not move models to `/mnt/c` or `/mnt/e`.** Windows drives go through
> WSL's 9p layer: random mmap reads are ~112× slower than ext4, and
> `safetensors` memory-maps tensors, so loads go from seconds to minutes. Keep
> weights on the WSL ext4 disk or a dedicated ext4 VHDX block device. Never
> point the model path at `/mnt/*`.

Set paths in `kiyora.toml` or with canonical `KIYORA_*` environment variables:

```toml
[paths]
data_dir = "/mnt/fast/kiyora-data"
state_dir = "/mnt/fast/kiyora-state"
```

The **Settings** modal shows the resolved paths at runtime. Inputs are copied
into ComfyUI's `input/` directory under a unique name, so filenames can never
collide or escape the directory.

The complete TOML, environment, asset-root, migration and precedence contract is
in [docs/configuration.md](docs/configuration.md).

---

## Configuration reference

Defaults work as-is. Use `KIYORA_CONFIG` to select a TOML file or export the
variables below; a repository `.env` is not loaded implicitly.

### App and HTTP

| Variable | Default | Purpose |
|---|---|---|
| `KIYORA_HOST` / `KIYORA_PORT` | `127.0.0.1` / `7860` | bind address |
| `KIYORA_MAX_UPLOAD_MB` | `500` | upload limit |
| `KIYORA_UI_TOKEN` | *(empty)* | optional bearer for UI + `/api/*` |
| `KIYORA_INTAKE_TOKEN` | *(empty = no check)* | `/api/intake` shared secret |

### ComfyUI and models

| Variable | Default | Purpose |
|---|---|---|
| `KIYORA_COMFY_URL` | `http://127.0.0.1:8188` | ComfyUI endpoint |
| `KIYORA_COMFY_INPUT_DIR` | `~/.local/share/ai/inputs` | where the current local ComfyUI reads inputs |
| `KIYORA_MODELS_DIR` | `<data>/models` | `requires_models` checks |
| `KIYORA_LLM_URL` | `http://127.0.0.1:8080` | llama.cpp server |
| `KIYORA_BACKENDS_FILE` | `<assets>/backends.json` | optional multi-backend config |

### Storage

| Variable | Default | Purpose |
|---|---|---|
| `KIYORA_DATA_DIR` | `$XDG_DATA_HOME/kiyora` | mutable media/config data |
| `KIYORA_STATE_DIR` | `$XDG_STATE_HOME/kiyora` | database, logs and assistant state |
| `KIYORA_INPUT_DIR` | `<data>/inputs` | uploads |
| `KIYORA_OUTPUT_DIR` | `<data>/outputs` | generated files |
| `KIYORA_LOG_DIR` | `<state>/logs` | logs and error artifacts |
| `KIYORA_DB_PATH` | `<state>/kiyora.db` | SQLite database |
| `KIYORA_LORA_REGISTRY` | `<assets>/loras/registry.json` | LoRA catalogue |
| `KIYORA_RECIPES` | `<data>/recipes.json` | saved recipes |
| `KIYORA_CHAT_DIR` | `<state>/chat` | assistant snapshot + screenshots |

### Webhooks and Telegram

| Variable | Default | Purpose |
|---|---|---|
| `KIYORA_PUBLIC_URL` | *(empty)* | absolute media URLs for callbacks |
| `KIYORA_WEBHOOK_SECRET` | *(empty)* | HMAC signing secret |
| `KIYORA_ALLOW_PRIVATE_CALLBACKS` | `1` | allow private-address callbacks |
| `TELEGRAM_BOT_TOKEN` | *(empty)* | bot token |
| `TELEGRAM_CHAT_ID` | *(empty)* | target chat |
| `KIYORA_TELEGRAM_INBOUND` | `0` | enable inbound polling |

### Assistant

| Variable | Default | Purpose |
|---|---|---|
| `KIYORA_OPENCODE_BIN` | `~/.opencode/bin/opencode` | OpenCode CLI path |
| `KIYORA_CHAT_MODEL_GUIDE` | `opencode/deepseek-v4.1-flash-free` | default guide model |
| `KIYORA_CHAT_MODEL_ADMIN` | `opencode-go/deepseek-v4.1-flash` | default admin model |
| `KIYORA_CHAT_VISION_MODEL` | empty | image fallback; empty uses the selected model |
| `KIYORA_CHAT_AGENT_GUIDE` | `kira-guide` | guide agent id (`kiyora-guide` remains accepted) |
| `KIYORA_CHAT_AGENT_ADMIN` | `kira-admin` | admin agent id (`kiyora-admin` remains accepted) |
| `KIYORA_CHAT_ADMIN` | `1` | allow Admin mode; `0` forces guide |
| `KIYORA_CHAT_TIMEOUT_S` | `300` | per-message timeout |
| `KIYORA_CHAT_MAX_IMAGE_MB` | `10` | screenshot size limit |

Both defaults must be one of the two curated Flash ids; any other value falls
back to the built-in default for that mode.

### History titles

| Variable | Default | Purpose |
|---|---|---|
| `KIYORA_TITLE_LLM` | `1` | use the local LLM for short history titles; `0` uses a trimmed prompt |

---

## Security and exposure

- Kiyora is a **single-user, localhost tool**. It has no accounts or roles.
- Guide mode is read-only by OpenCode permissions. Admin mode can edit files,
  run shell commands and control the stack; only enable it when needed, and note
  that without bubblewrap its filesystem access is not confined.
- If you bind to `0.0.0.0`, set `KIYORA_UI_TOKEN` and open the UI once with
  `http://host:7860/?token=<token>` (stored in `localStorage`). Prefer a tunnel
  with its own auth over direct exposure.
- Intake and webhooks have separate shared secrets (`KIYORA_INTAKE_TOKEN`,
  `KIYORA_WEBHOOK_SECRET`).
- `/api/intake` and `/api/uploads` validate file type and size, and uploaded
  filenames cannot escape the input directory.

### Content rating policy

The shipped catalog is standard/SFW. Optional `rating: nsfw` entries can be
supplied only by a configured overlay. The advanced opt-in stored as
`rated_overlay_consent` (default off) is enforced server-side for every API,
saved recipe, retry, Studio action, LoRA/model selection and assistant
catalogue. The browser compatibility field remains `nsfw_enabled`, but a
pre-existing legacy value with that name does not grant consent after upgrade.
The policy cannot enable rated core or arbitrary environment-selected entries,
and setup never offers rated content.

This policy is an entry gate, not an output filter. Use only lawful content;
sexual content involving minors, non-consensual imagery and illegal content are
always disallowed.

---

## API

All paths are relative to `http://127.0.0.1:7860`. If `KIYORA_UI_TOKEN` is
set, send it as `X-API-Token`.

### System and stack

| Method | Path | Purpose |
|---|---|---|
| GET | `/api/health` | app + ComfyUI + LLM + stack status |
| GET | `/api/stack` | service states, readiness, summary |
| POST | `/api/stack` | `{"action":"start|stop|restart","service":"comfy|llm","force":false}` |
| GET | `/api/backends` | backends; `?probe=true` to ping each |
| GET | `/api/metrics` | aggregate stats |
| GET | `/api/system` | live GPU utilization/VRAM/temperature and RAM/swap |
| POST | `/api/profiles/{id}/resolve` | preview preset → width/height/steps for the UI |
| GET | `/api/paid` | monthly pool, spend, remaining, ledger, paid backends |

### Jobs and media

| Method | Path | Purpose |
|---|---|---|
| POST | `/api/jobs` | create a job |
| GET | `/api/jobs` | list (`limit`, `offset`, `status`) |
| GET | `/api/jobs/{id}` | one job |
| GET | `/api/jobs/{id}/events` | SSE live progress |
| POST | `/api/jobs/{id}/cancel` | stop a running job (queued jobs are marked cancelled) |
| POST | `/api/jobs/{id}/retry` | re-queue; optional `{"revision":"…"}` adds a direction |
| DELETE | `/api/jobs/{id}` | delete a queued/finished job; outputs too unless `?keep_files=true` |
| GET | `/api/jobs/{id}/error` | error artifact |
| POST | `/api/jobs/{id}/upscale` | queue an upscale |
| POST | `/api/jobs/{id}/revise` | use the output as Ref 1; `{"revision":"…","profile":"flux3_edit","reference_ids":["…"]}` (image→FLUX 3 edit, video→VACE) |
| POST | `/api/jobs/{id}/enhance` | remove BG / denoise |
| POST | `/api/jobs/{id}/use-as-input` | feed output back in |
| POST | `/api/uploads` | upload media |
| GET | `/api/uploads` | recent uploads |
| GET | `/media/outputs/{job}/{file}` | output file |
| GET | `/media/inputs/{upload_id}` | input file |
| GET | `/media/thumbnails/{job}.jpg` | thumbnail |

### Studio

| Method | Path | Purpose |
|---|---|---|
| GET | `/api/studio/templates` | project templates |
| GET | `/api/studio/projects` | list with item/job counts |
| POST | `/api/studio/projects` | create `{name, template, settings?}` |
| GET | `/api/studio/projects/{id}` | project, items, take snapshots |
| PATCH | `/api/studio/projects/{id}` | rename, change stage/settings |
| DELETE | `/api/studio/projects/{id}` | delete; jobs kept unless `?keep_jobs=false` |
| POST | `/api/studio/projects/{id}/draft` | `{prompt, count, profile?}` creates one item with N takes |
| POST | `/api/studio/projects/{id}/lock` | `{job_id, continue_from?}` sets the anchor |
| POST | `/api/studio/projects/{id}/unlock` | clear the anchor |
| POST | `/api/studio/projects/{id}/batch` | `{prompts, generate?}` add items from lines and optionally queue takes |
| POST | `/api/studio/projects/{id}/stitch` | join the accepted clips in board order |
| POST | `/api/studio/projects/{id}/export` | `{format: "sheet"\|"zip"\|"mp4"}` accepted takes |
| POST | `/api/studio/projects/{id}/items` | `{items:[…]}` add board items |
| POST | `/api/studio/projects/{id}/items/{item_id}` | update prompt/label/params/refs/cast |
| DELETE | `/api/studio/projects/{id}/items/{item_id}` | remove an item |
| POST | `/api/studio/projects/{id}/items/{item_id}/generate` | produce a take |
| POST | `/api/studio/projects/{id}/items/{item_id}/accept` | `{job_id}` keep a take |
| POST | `/api/studio/projects/{id}/items/{item_id}/retry` | re-queue |
| POST | `/api/studio/projects/{id}/items/{item_id}/revise` | `{revision}` revise the accepted take |
| POST | `/api/studio/projects/{id}/assets` | `{name, role, prompt?, job_id?\|upload_id?}` add cast |
| POST | `/api/studio/projects/{id}/assets/{asset_id}` | edit name/role/prompt/negative |
| DELETE | `/api/studio/projects/{id}/assets/{asset_id}` | remove a cast member and detach it |
| POST | `/api/studio/import-sessions` | turn legacy session tags into projects |

### Profiles and LoRAs

| Method | Path | Purpose |
|---|---|---|
| GET | `/api/profiles` | profiles with availability |
| POST | `/api/profiles/reload` | re-read `workflows/` |
| GET | `/api/loras` | catalogue (`?profile=`) |
| GET | `/api/loras/suggest` | suggestions (`?profile=&prompt=`) |

### Recipes and sessions

| Method | Path | Purpose |
|---|---|---|
| GET | `/api/recipes` | list |
| POST | `/api/recipes` | create/update |
| DELETE | `/api/recipes/{id}` | delete |
| POST | `/api/recipes/from-job/{id}` | save a job as a recipe |
| GET | `/api/sessions` | grouped sessions |
| PATCH | `/api/sessions/{name}` | rename/move the tag: `{"name":"new"}` |
| DELETE | `/api/sessions/{name}` | remove the tag from its jobs (jobs are kept) |
| POST | `/api/sessions/{name}/stitch` | stitch a session's clips |
| POST | `/api/stitch` | stitch explicit `job_ids` |

### Settings and notifications

| Method | Path | Purpose |
|---|---|---|
| GET | `/api/settings` | public settings |
| PUT | `/api/settings` | update |
| DELETE | `/api/settings/{key}` | clear a secret |
| POST | `/api/settings/test/discord` | test webhook |
| POST | `/api/settings/test/telegram` | test bot |
| POST | `/api/webhooks/test` | test a callback URL |

### Assistant and intake

| Method | Path | Purpose |
|---|---|---|
| GET | `/api/chat/status` | availability, boot id, models, agents |
| GET | `/api/chat/models` | curated model selector |
| POST | `/api/chat` | streamed assistant reply (SSE) |
| POST | `/api/chat/cancel` | stop an in-flight reply |
| GET | `/api/chat/context` | measured context usage |
| GET | `/api/chat/suggestions` | job-derived prompt chips (latest failure, rerun streak) |
| POST | `/api/chat/compact` | summarise older context now |
| POST | `/api/prompt/enhance` | rewrite a prompt via the local LLM |
| POST | `/api/intake` | external media intake |

### Example

```bash
curl -X POST http://127.0.0.1:7860/api/jobs \
  -H 'Content-Type: application/json' \
  -d '{"profile":"sdxl_fast","prompt":"a red fox in snow","params":{"width":1024,"height":1024}}'
```

---

## Development

```bash
cd ~/projects/kiyora
uv venv .venv --python 3.12
uv pip install --python .venv/bin/python -e '.[dev]'
.venv/bin/pytest -q            # 160 tests
.venv/bin/ruff check .         # lint
.venv/bin/uvicorn app.main:app --reload --port 7860
```

Layout:

```
app/
├── main.py             FastAPI routes, lifespan, SSE, media serving
├── jobs.py             queue worker, ComfyUI polling, outputs, metrics
├── comfy.py            ComfyUI HTTP/WebSocket client
├── workflows.py        profile registry + graph templating
├── presets.py          quality/aspect/creativity resolution
├── loras.py            catalogue, deterministic selection, graph insertion
├── lora_cli.py         `kiyora lora` commands + safetensors conversion
├── backends.py         local/remote backend registry
├── db.py               SQLite schema and queries
├── media.py            uploads, thumbnails, path safety
├── notifiers.py        Discord / Telegram outbound
├── telegram_inbound.py optional long-polling intake
├── webhooks.py         signed callbacks with retries
├── recipes.py          saved configurations
├── studio.py           Studio projects, items, cast, templates, anchor resolution
├── postprocess.py      rembg background removal + cv2 denoise
├── stitch.py           ffmpeg clip stitching
├── stack.py            start/stop/status for ComfyUI + LLM
├── chat.py             OpenCode wrapper, UI state, screenshots
├── titles.py           short history titles via the prompt LLM
├── naming.py           readable download filenames
├── schemas.py          request models
├── logging_setup.py    rotating log + JSONL events
└── config.py           env-driven configuration

workflows/<id>/         manifest.json + workflow.json per profile
studio/templates/       project templates (single, series, …)
templates/index.html    single-page UI
static/app.js           core frontend logic (vanilla JS)
static/studio.js        Studio view: projects, board, inspector
static/app.css          styles
tests/                  pytest suite
data/                   runtime state (gitignored)
```

---

## Troubleshooting

| Symptom | Fix |
|---|---|
| Header dots red | Open **Settings → Services** and toggle, or run `kiyora up` |
| Toggle says `starting` for minutes | First ComfyUI cold start is slow; check `~/.local/state/ai/comfyui.log` |
| Toggle says `model disk is not attached` | Re-attach the E: VHDX on Windows, then `sudo systemctl start mnt-ai.mount` |
| Stop is refused / `409` | A job is queued or running. Finish/cancel it, or use `kiyora-wsl down --force` |
| Delete is refused / `409` | Stop a running job first; queued jobs can be removed directly |
| Revision did not apply | Type the change in **Revise**, then use **Re-run** in the header or **Submit** |
| Revise button is disabled | It enables only after you type a revision |
| `kiyora status` shows one service down | Click its dot in the header, or `kiyora-wsl comfy` / `kiyora-wsl llm` |
| Assistant unavailable | Install OpenCode or set `KIYORA_OPENCODE_BIN` |
| Assistant only explains, never acts | You are in **Guide** mode; enable **Admin** in the drawer |
| `opencode` seems stuck | `opencode service restart`, then retry; check `~/.local/share/opencode/log/` |
| Profile `unavailable` | Missing models; run `kiyora models <pack>` |
| `ComfyUI rejected the workflow` | Open the error log — usually a wrong filename or node |
| FLUX 3: `CUDA driver version is insufficient` | The int8 attention kernel baked into the checkpoint needs a newer driver than 561.09/CUDA 12.6. The `comfyui_disable_ck_int8_attention` custom node disables that kernel; restart ComfyUI. A CUDA 13+ NVIDIA driver also fixes it. |
| FLUX 3 edit: `missing: megapixels` | The dynamic input key is `resolution.megapixels`, not `megapixels`. |
| Jobs stuck `queued` | ComfyUI down, or another job is running (1 at a time) |
| Enhance prompt: 503 | Start the LLM: `kiyora-wsl llm` (or the header toggle) |
| Discord 401/404 | Regenerate the webhook; re-paste it |
| Telegram `chat not found` | Message the bot first, then recheck the chat ID |
| Uploads rejected | Check `KIYORA_MAX_UPLOAD_MB` |
| Outputs missing after a crash | Re-run; interrupted jobs are marked failed |
| Port 7860 in use | Find it with `ss -ltnp \| grep 7860`; stop the old process |
| C: is full | The WSL VHDX only grows. Compact with `diskpart`; do not use sparse `--allow-unsafe` |
| Video very slow | Normal on 8 GB. Lower frames/resolution, use `steps: 8` for tests |

---

## Known limits

- **8 GB VRAM.** One job at a time; video is slow and long clips need chunking.
- **Video decode is the long pole.** On 8 GB, a 720p Wan clip spends more time
  in tiled VAE decode than in sampling; there are no progress events for it.
  Draft at 480p or shorter, and watch the post-sampling warning.
- **Draft-first is the practical path.** Render small, upscale, or stitch clips.
- **Multi-object scenes drift.** Wan video is weaker than still-image models at
  fine detail and long text/layout work.
- **No output moderation layer.** The rating policy gates entries, not
  generated pixels; lawful use remains your responsibility.
- **Services do not autostart.** `kiyora start` is one command per WSL session.
- **Assistant requires OpenCode** and a configured model/provider. Guide mode is
  read-only; Admin mode changes real files and can stop services.

## License

Kiyora's code is released under the [Apache License 2.0](LICENSE); see
[NOTICE](NOTICE) for the copyright line. Contributions are accepted under the
same licence (see [CONTRIBUTING.md](CONTRIBUTING.md)).

- **Models and assets are separate.** The licence covers this repository's code
  only. Model weights, LoRAs and other downloaded assets keep their own terms
  (for example the FLUX licences), and you must follow them.
- **Generated content is your responsibility.** Kiyora applies no output
  moderation; use it lawfully and within each model's licence.
- **Names and logo.** "Kiyora", "Kira" and the Viewfinder Spark logo are not
  licensed for use as the branding of another product. Apache-2.0 grants no
  trademark rights.
- **No warranty.** The software is provided "as is", as the licence states.
