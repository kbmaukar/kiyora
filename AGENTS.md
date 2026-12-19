# Kiyora — repository guide

Kiyora is a local, single-user prompt-to-media studio in front of ComfyUI.
A browser talks to a FastAPI app, the app queues jobs and drives ComfyUI over its
HTTP/WebSocket API, and results are stored under `data/` (gitignored).

- **Stack:** Python 3.12, FastAPI, Jinja2, vanilla JS, SQLite (WAL), no build step.
- **Ports:** UI `127.0.0.1:7860`, ComfyUI `127.0.0.1:8188`, prompt LLM `127.0.0.1:8080`.
- **Single GPU job at a time** by design (target hardware: RTX 4060 8 GB).
- **FLUX 3 attention patch:** `/home/dev/.local/opt/ComfyUI/custom_nodes/comfyui_disable_ck_int8_attention` disables the checkpoint's INT8 attention kernel, which cannot launch on the 561.09/CUDA 12.6 driver. Remove it after upgrading to a CUDA 13+ driver.
- **Localhost only** by default.

> The product is **Kiyora**. The repo, Python package, `kiyora.db`, `KIYORA_*` env
> vars, the `kiyora/` output prefix, and `X-Kiyora-*` webhook headers all use the
> same name.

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

## Layout

```
app/
  main.py             FastAPI routes, lifespan, SSE, media serving
  jobs.py             queue worker, ComfyUI polling, outputs, metrics
  comfy.py            minimal ComfyUI HTTP/WebSocket client
  backends.py         backend registry: backends.json, paid routing, probes
  workflows.py        workflow profile registry and graph templating
  presets.py          quality / aspect / creativity -> concrete params
  loras.py            LoRA catalogue, deterministic selection, graph insertion
  lora_cli.py         `kiyora lora` commands, including safetensors key conversion
  media.py            uploads, thumbnails, path safety
  db.py               SQLite schema and queries
  notifiers.py        Discord / Telegram outbound
  telegram_inbound.py optional Telegram long-polling intake
  webhooks.py         signed callback delivery with retries
  recipes.py          saved configurations (custom presets)
  studio.py           Studio projects: draft → lock → produce, templates
  postprocess.py      rembg background removal + cv2 denoise
  stitch.py           ffmpeg clip stitching
  exports.py          Studio exports: contact sheet, zip, slideshow mp4
  stack.py            start/stop/status for ComfyUI + LLM
  sysmon.py           nvidia-smi + /proc/meminfo snapshot for the UI
  actions.py          per-turn tokens for Kira's typed stack tools
  kira_cli.py         `kiyora kira list|land` workspace landing
  agent_tools.py      agent tools (generation, Studio) shared by MCP and Kira
  mcp_server.py       `kiyora mcp`: MCP adapter over the HTTP API (docs/mcp.md)
  chat.py             in-app assistant (OpenCode wrapper, guide/admin modes)
  paid.py             paid GPU budget ledger and NSFW gate
  config.py           env-driven paths and settings
workflows/<id>/
  manifest.json       profile metadata, fields, param -> node mapping
  workflow.json       ComfyUI API-format graph
studio/templates/*.json  Studio project templates (single, series, …)
studio/samples/<id>/  Template preview takes (cheap render, committed)
templates/index.html  single page
static/app.css        styles
static/app.js         core frontend logic (no framework)
static/studio.js      Studio view: projects, board, inspector
static/compare.js     A/B result comparison (overlay, side by side, difference)
tests/                pytest suite
data/                 runtime state: inputs, outputs, logs, SQLite (gitignored)
```

## Profiles

| ID | Kind | Description |
|---|---|---|
| `sdxl_fast` | image | **SDXL (Fast)**; SDXL + Lightning, 1024², fastest |
| `sdxl_edit` | image edit | **SDXL (Edit)**; SDXL + Lightning img2img, Edit strength dial |
| `sdxl_photo` | image | **SDXL (Juggernaut)**; standard Juggernaut Ragnarok checkpoint |
| `flux3_klein` | image | **Flux 3 Klein**; FLUX 3 Klein int8, 16-step T2I |
| `flux3_edit` | image edit | **Flux 3 Klein (Ref)**; FLUX 3 Klein reference edit |
| `wan_t2v` | video | **Wan 2.2 (T2V)**; Wan 2.2 TI2V-5B text-to-video |
| `wan_i2v` | video | **Wan 2.2 (I2V)**; Wan 2.2 TI2V-5B image-to-video |
| `wan_t2v_paid` | video | **Wan 2.2 14B**; Wan 2.2 A14B high/low-noise text-to-video on a paid backend |
| `wan_i2v_paid` | video | **Wan 2.2 14B (I2V)**; same A14B pair, image-to-video on a paid backend |
| `wan_t2v_paid_fast` | video | **Wan 2.2 14B (Fast)**; same A14B pair with 4-step LightX2V LoRA pair baked in, CFG 1.0 |
| `wan_i2v_paid_fast` | video | **Wan 2.2 14B (I2V Fast)**; 4-step LightX2V image-to-video on a paid backend |
| `vace_edit` | video edit | **Wan VACE (Edit)**; Wan 2.1 VACE restyle/edit |
| `vace_edit_paid` | video edit | **Wan VACE 14B**; Wan 2.1 VACE 14B restyle/edit on a paid backend; Paid video revise default |
| `remove_bg` | utility | **Remove BG**; rembg on CPU, image → RGBA PNG |
| `upscale` | utility | **Upscale**; Real-ESRGAN 2×/4× |

A profile becomes available when every path in `requires_models` exists under
`KIYORA_MODELS_DIR`. Adding a profile requires only the two JSON files.

**Local vs Paid.** The header's `Local │ Paid` switch scopes the studio.
A job's mode follows the backend it actually ran on, never the toggle: `local`
is this machine, `paid` is any remote backend including the unmetered
`standard` tier. `GET /api/jobs`, `/api/metrics`, `/api/profiles`,
`/api/sessions`, `/outputs` and `/metrics` accept `?mode=local|paid`; absent
means `local`. The session stitch, rename and clear actions take the same
scope. `GET /api/modes` reports whether an enabled remote backend
exists; with none, Paid is disabled with a **Set up Paid** CTA. The shipped
`paid-gpu` entry is a disabled Vast.ai stub; adding/enabling a backend in
`backends.json` requires a Kiyora restart. **Settings → Paid** lists the paid
backends with a **Test** probe, the last five ledger rows and the
confirm-to-spend toggle; `GET /api/backends/{id}/probe` returns ComfyUI version,
GPU, VRAM and latency. The paid ledger still follows `tier: paid`, independently
of the scope a job appears in.
Telegram's profile picker stays on Local profiles so an inbound caption cannot
spend without confirmation; explicit API callers can still name a Paid profile.
The Paid Wan profiles use
the A14B high/low-noise pair and split the step count across two samplers via
the manifest's `derived` block; the local 5B profiles are untouched.

## Invariants and gotchas

- **Do not put models on `/mnt/c` or `/mnt/e`.** 9p mmap reads are ~100× slower.
  Models live on an ext4 VHDX mounted at `/mnt/ai`, with
  `~/.local/share/ai/models` as a symlink. I/O must stay on ext4.
- **Remote inputs:** a remote job uploads each reference through ComfyUI's
  `/upload/image` and fetches outputs through `/view`; only local jobs copy
  into `COMFY_INPUT_DIR`. Paid image-edit profiles depend on this.
- **LoRA compatibility has two axes:** key format (fix with `kiyora lora convert`)
  and architecture (block count). Qwen-Image 1.0 has 60 transformer blocks,
  2.1 has 32. A converted 1.0 LoRA on a 2.1 model silently drops blocks. Always
  confirm `N patches attached` with zero `lora key not loaded` warnings.
- **Content policy:** shipped workflows and samples are standard/SFW. Rated
  user content is accepted only from an explicit overlay and an enabled advanced
  policy; core and arbitrary environment-selected entries cannot opt in.
- **Restarting the app kills in-flight jobs** and marks them `interrupted`.
- **UI token:** if `KIYORA_UI_TOKEN` is set, every `/api/*` call needs
  `X-API-Token` (the frontend stores `?token=` in localStorage).
- **Never edit `data/` into git.** It is runtime state and already ignored.
- **No frameworks/build step:** keep the frontend vanilla JS/CSS.
- **Style:** small modules, type hints, `from __future__ import annotations`,
  explicit errors, structured `event()` logging.
- **Windows/WSL:** portable `kiyora` does not assume a model disk or personal
  attach script. Configure service commands explicitly or start external
  services separately; managed setup remains a later checkpoint.

## Data and API

Runtime data: `data/inputs`, `data/outputs/<job_id>/` (Studio jobs use
`data/outputs/<project-slug>-<job-id>/`), `data/thumbnails`,
`data/logs` (rotating app log and JSONL events), `data/kiyora.db`,
`data/chat/ui-state.json`, `data/chat/catalog.json` and `data/chat/screens/`.
Error artifacts live in `data/logs/errors/`.

Key API routes: `GET /api/health`, `GET /api/profiles`, `POST /api/jobs`,
`GET /api/jobs/{id}/events` (SSE), `POST /api/uploads`, `GET /api/metrics`,
`GET|PUT /api/settings`, `GET /api/modes` (Local/Paid availability),
`POST /api/prompt/enhance`, `POST /api/intake`,
`POST /api/stack` (start/stop services), `POST /api/restart` (restart the app),
`POST /api/stop` (stop the app; `force` interrupts active jobs),
`GET /api/studio/templates`, `GET|POST /api/studio/projects`,
`GET|PATCH|DELETE /api/studio/projects/{id}`,
`POST /api/studio/projects/{id}/{draft|lock|unlock|items|batch|stitch|export}`,
`POST /api/studio/projects/{id}/items/{item_id}/{generate|accept|retry|revise}`,
`POST /api/studio/projects/{id}/assets`,
`POST|DELETE /api/studio/projects/{id}/assets/{asset_id}`,
`POST /api/studio/projects/{id}/pins` and
`DELETE /api/studio/projects/{id}/pins/{upload_id}`,
`POST /api/studio/import-sessions`,
`GET /studio-samples/<path>` (template preview media),
`POST /api/chat` (assistant stream),
`POST /api/chat/action` (typed stack and Studio actions), `GET /api/chat/action/tools`,
`GET /api/paid` (pool/spend/paid backends), `GET /api/backends/{id}/probe`
(one backend's ComfyUI health), `GET /api/system` (GPU/RAM),
`GET /api/docs` (README + paths), `GET /outputs` (browser gallery of results),
`GET /metrics` (detailed metrics page),
`POST /api/outputs/open` and `POST /api/outputs/{job_id}/open` (reveal a folder
in the machine's file manager),
`POST /api/profiles/{id}/resolve` (preset → dimensions preview).
Job actions: `POST /api/jobs/{id}/cancel` (stop), `POST /api/jobs/{id}/retry`
(optional `{"revision":"…"}`), `POST /api/jobs/{id}/revise` (use the output as
Ref 1; optional `profile` and `reference_ids`), `POST /api/jobs/{id}/upscale`,
`DELETE /api/jobs/{id}` (remove/delete). Reference inputs are ordered upload ids
in `jobs.inputs` (`input_id` mirrors index 0); `flux3_edit` caps at 2.
Recipes store reference kinds and names, not upload ids.

## Studio projects

**Studio** is a dedicated view (`/?view=studio`), not a modal. It holds
workflow projects that move through **draft → lock → produce**:

- **Draft** creates one board item with N low-cost takes; seeds are random.
- **Lock** registers the chosen take through `_register_output_as_upload()` and
  snapshots the prompt, negative, seed, params, LoRAs, presets and media kind
  into `projects.anchor`. Continuation is `edit` (use the anchor as Ref 1 on an
  edit profile) or `seed` (same prompt + seed); a still anchor in a video project
  becomes `animate`, which picks `wan_i2v`.
- **Produce** generates item takes from the anchor. Resolution order is
  `item.params` → `project.settings` → `anchor.params` → profile defaults;
  references follow `reference_order` (`anchor-first` or `previous-first`),
  respect `profile.max_inputs()` and are filtered by the profile's input kind,
  so a clip never lands in an image edit and a still never lands in VACE.
  Anchor params and preset picks the target profile cannot express (a 1328px
  still, an SDXL `high` quality) are dropped so its own presets re-derive
  geometry. Accepted takes become the continuity reference for later items.
  The inspector's Generate keeps the Studio gradient in both scopes; only the
  label changes, appending the paid estimate (`Generate · ≈$0.05`).
- **Video projects** (`template: "video"`) draft with `wan_t2v`, lock a clip and
  produce with `vace_edit` (restyle/extend) or `wan_t2v` (prompt + seed). A
  video project may lock a still instead: `_studio_profile_id` then picks
  `wan_i2v` and animates it. `POST /api/studio/projects/{id}/stitch` joins the
  accepted clips in board order through `app/stitch.py` and stores the result in
  `settings.last_stitch`. Image projects still refuse video anchors.
- **Batch** (`POST /api/studio/projects/{id}/batch`) turns one prompt per line
  into board items and optionally queues a take for each; it is the same
  `_studio_job()` path, so the queue stays serial.
- **Batch Edit** (`edit` template, `settings.workflow = "edit"`) skips draft and
  lock: `POST /api/studio/projects/{id}/batch-edit` makes one board item per
  uploaded source image (its `reference_ids`) with one shared edit instruction,
  and `POST .../run-pending` queues every item with no take in flight or
  accepted. The produce profile runs without an anchor in this workflow.
- **Asset transfer** (`app/studio_transfer.py`): `POST .../import` copies cast,
  pins and optionally the look (negative, suffix, presets, params, LoRAs) from
  another project by reference to the same uploads; `GET .../bundle` and
  `POST .../import-bundle` move the same material as a zip with a manifest.
- **Area selection** (`static/studio-region.js`): the inspector's **Area**
  section opens a modal where a rectangle is drawn on the item's source image
  (chosen take, edit source, anchor, else newest take). It is stored as
  `item.params.region` (`x, y, w, h` as 0–1 fractions plus a `source` key) and
  validated by `studio.normalize_region()`. `_studio_job()` applies it as
  **crop → edit → composite** (`app/region_edit.py`): the area plus ~15 % context
  is cropped and scaled to a model-friendly size and registered as Ref 1, the
  whole source image is Ref 2 (context), and the prompt gains a short hint. The
  job keeps the plan in `params.region_edit`; `JobManager._save_outputs()` pastes
  the edited crop back with a feathered edge so pixels outside the box stay
  identical, and stores the full-size PNG. It needs an image-edit profile (a
  text-only or inpaint-candidate profile gets a 400, never a silent drop), and
  `resolve_generation()` drops the raw `region` param.
- **Exports** (`POST /api/studio/projects/{id}/export`) build a contact sheet,
  a zip of the accepted takes, or a slideshow mp4 from the accepted stills under
  `data/outputs/exports/`. They are artefacts, not jobs: no queue, no premium.
  One file per format per project is kept in `settings.exports`; re-exporting
  replaces it and deleting the project removes it.
- **Project brief** sits above the board: a description plus pinned references
  (`settings.description`, `settings.pins`). A pin is an upload or a finished
  take, shown as a thumbnail and removed from the pane. Pins fill free reference
  slots after the item's own continuity and cast, filtered by the profile's
  input kind, and a template's `description` seeds the field at creation.
- **Item control** lives in `project_items.params`: the inspector writes the
  chosen profile's own fields and preset axes there (blank inherits), and
  `reference_ids` overrides the automatic reference order with checked board
  takes or the anchor. Empty references follow the project order: this item's
  accepted take, the previous accepted item, then the lock.
- **Inspector** leads with the item label and prompt, then collapsible **Draft**,
  **Cast**, **Parameters**, **References** and **Takes** sections. Draft holds
  the cheap-take controls (moved off the board), Cast holds the project's
  members plus the item's cast picks, and Takes lists every output with Accept
  (a filled accent CTA), To cast, Compare, Lock this and Pin. Save and Delete are
  icons on the active take.
- **Cast** (`project_assets`) names reusable references: a character, style,
  location or prop with an optional prompt snippet, negative and registered
  reference media. An item's ordered `asset_ids` append those snippets to its
  prompt and fill free reference slots after the item's own continuity, filtered
  by the profile's input kind and capped by `max_inputs()`. Cast members can be
  saved from a finished take, the locked direction, an upload, or prompt-only;
  one project cannot cast another project's member.
- **Compare** opens the shared A/B modal from two takes of the current studio
  item, and the modal gains **Accept A** / **Accept B** buttons for studio
  takes, so the winner can branch the item without leaving the comparison.
- **Rail and board** group projects and starters under Image and Video:
  Canvas, Image Series and Batch Edit for stills; Motion and Clip Series for
  clips. Rename, refresh and delete live on each project
  tile as icons, and the board ends with a dashed add-item tile. Clicking a card's label renames it in place (Enter or blur saves, Esc cancels). New Project
  asks Image or Video, then lists the templates for that media in a flat
  dropdown (no category headings). Each template carries a `draft_prompt` that
  fills the draft field; starters ship no sample media. The legacy-session tray is gone from Studio, but
  `POST /api/studio/import-sessions` remains for old tags.

Projects and items live in `kiyora.db` (`projects`, `project_items`,
`project_assets`); a take is a job with `project_id` + `item_id`, so SSE,
retry/revise, upscale, metrics and the premium ledger keep working. One helper
builds every studio job and calls `_make_job()`, so validation/LoRA/premium rules
never fork. Templates are `studio/templates/*.json` (`single`, `series`, `edit`,
`clip`, `clip_series`); a
template's `items` become labeled board items at creation and its `layout`
(`grid`, `strip`, `shots`) sets the board columns. The earlier ids
(`free`, `hero`, `character`, `comic`, `character_sheet`, `environment`,
`storyboard`, `video`, `video_free`, `animation`, `shot_sequence`, `motion_cycle`)
resolve through `studio.LEGACY_TEMPLATE_IDS`. Recipes moved to a tray inside **Create**.

## Kira (assistant)

The **Assistant** tab (`/api/chat`) opens **Kira**, Kiyora's studio assistant.
Kira wraps the local `opencode` CLI with two agents:

- `kira-guide` — live UI and stack only; no repository, no shell, no logs, web
  fetch limited to an allowlist of documentation sites. Defaults to
  `opencode/deepseek-v4.1-flash-free` (200k context, $0).
- `kira-admin` — read-only repository inspection, or a writable clone in
  Workspace; selected only when the UI's Admin toggle is on. Defaults to
  `opencode-go/deepseek-v4.1-flash` (500k window, compacts at 400k, paid).
- `kira-prompt` — tool-free prompt rewriter used by the **Lumi** Enhance
  engine; free Flash, one-shot, no chat state.

**Modes and sandbox.** `app/sandbox.py` wraps every run in `bubblewrap` and
adds `--standalone`, because the default CLI delegates tool execution to
OpenCode's shared service, which would sit outside the namespace. Three layouts:

- **Guide** (Admin off) runs from a staged runtime under
  `~/.local/share/kiyora/guide/<session>` containing only `kira-guide`, the
  skills, the action plugin and the live `data/chat` snapshot. The repository,
  `.git`, the database, the models and every shell/interpreter binary are
  absent or masked, so Guide can answer from the UI state and catalogue but
  cannot read code.
- **Admin** (Admin on, Workspace off) mounts the real repository (including
  `.git`), `data/` and the models read-only. Shell is available for inspection,
  but every write fails with `EROFS`, and the prompt asks for a patch instead.
- **Workspace** (Admin + Workspace) clones the repo per chat with
  `git clone --dissociate` under `~/.local/share/kiyora/workspaces/<session>`,
  removes `origin`, checks out `kira/<session>`, and mounts only the clone
  writable; `data/` is mirrored read-only. The clone starts at `HEAD`, so
  uncommitted changes in the real tree are not visible.

OpenCode's `worktree/`, `repos/`, `snapshot/` and `shell/` stores are masked in
every mode; only the session database is writable. `~/.ssh`, `~/.aws`,
`~/.gnupg`, `~/.docker`, `~/.kube`, `/.netrc` and `/mnt/c|d|e` are masked, and
PID/IPC/UTS are unshared. `KIYORA_CHAT_SANDBOX` is `auto` (default), `strict`
(refuse to run without bubblewrap) or `off`; `KIYORA_CHAT_GUIDE_DIR` moves the
staged root. The namespace confines the filesystem, not the network: Kira can
still call Kiyora's own HTTP API and ComfyUI on localhost, and the model API needs
egress.

**Actions.** `.opencode/plugins/kiyora` registers typed tools: `kiyora_status`,
`kiyora_doctor`, `kiyora_logs`, `kiyora_start`, `kiyora_free`, `kiyora_retry`. They call
`POST /api/chat/action` with a per-turn token injected into the child
environment, so Kira repairs services itself without a shell. `stop` and
`restart` stay in Settings → Services because they kill in-flight work.
`stack.start()` runs `ensure-models.sh` when the model disk is missing, so a
detached VHDX is re-attached before the health check.

The plugin also registers the Studio/generation tools, fetched per turn from
`GET /api/chat/action/tools` (token-gated). They are defined once in
`app/agent_tools.py`, shared with `kiyora mcp`, and run as `POST /api/chat/action`
with `{op: "kiyora_<tool>", args: {...}}`, in-process over `httpx.ASGITransport`
so they hit the same public API. Kira's limits (`actions.KIRA_TOOL_SETTINGS`): no
paid profiles, queue cap 8, waits capped at 120 s, `source="kira"`. Guide and Admin
both get them; delete, settings, uploads and stack stop/restart are not tools. When
adding a tool, add its name to `kira-guide.md` permissions (a test enforces it).

`kiyora ask` uses the same Guide agent and is therefore UI-only; `kiyora ask --admin`
is the terminal path that can read the repo.

**Landing.** `kiyora kira list` shows the clones; `kiyora kira land <session>`
fetches the `kira/<session>` branch into the real repo and prints the diffstat.
The clone has no remote; never run its hooks on the host.

Kira's name and role live in `ASSISTANT_IDENTITY` (`app/chat.py`) and are
exposed by `GET /api/chat/status`, so the drawer and both prompts agree. The
voice is a Creative Director who also knows the machinery: warm and idea-forward
for prompts and style questions, precise for operations. Guide and Admin share
the personality; only capability and caution change.

Three project skills load on demand: `prompt-craft` (styles, lighting, lens,
profile patterns, Studio sequences and cast), `comfy-troubleshooting` (failures,
OOM, LoRA mismatches) and `model-selection` (profiles, LoRAs, presets, recipes).
`data/chat/catalog.json` is regenerated before each message with the full
profile fields/defaults, LoRA catalogue, saved recipes, and the Studio templates
plus a bounded summary of recent projects (stage, anchor, board counts, cast);
`settings.studio_notes` is the owner's stable preference list.

`docs/assistant-map.md` is a curated module/API/UI index loaded through
`instructions` in `.opencode/opencode.json`, on top of `AGENTS.md`. The drawer
has a curated model selector (free or paid Flash), validated server-side by
`GET /api/chat/models`.

**Enhance prompt** has its own engine setting (`prompt_enhance_engine`):
`qwen3` (the local 8B rewriter, default) or `lumi` (the `kira-prompt` agent via
`ChatManager.rewrite_prompt`, one-shot and ephemeral). Kira failure falls back
to Qwen3.

Both agents receive live UI state from `data/chat/ui-state.json` (including
`settings.nsfw_enabled`) and optional user-shared images: a screen capture, a
pasted image, or an attached JPEG/PNG/WebP file. Reusable prompts and commands
are emitted in fenced code blocks; the drawer adds a **Copy** button that writes
the exact text, preserving spacing and newlines. The snapshot also carries a
bounded `elements` list of visible controls (id, label, value, disabled, panel),
the open panel/tab, and a `studio` block for the open project (stage, anchor,
board items, selected item, cast, last export), so Kira can answer sequence and
continuity questions without reading the page. Each message carries a one-line
`[mode: guide|admin · nsfw: … · sandbox: …]` banner, so the assistant never has
to read the file to know its mode; the UI shows the mode the server applied, and
the Admin and Workspace toggles are stored in settings (`chat_admin`,
`chat_workspace`) so they survive reloads and restarts.
Answers may deep-link to `/?panel=settings&tab=services`,
`/?view=studio&project=<id>`, `/?panel=studio&tab=recipes` (opens the Create
recipes tray), `/?job=<id>` and `/?chat=1`; the UI applies these
on load and keeps the address bar in sync.

The drawer shows measured context usage and a **Compact** action. OpenCode's
`compaction` config uses a 20% buffer, so it fires at 160k of the free 200k
window and 400k of the paid 500k window (100k reserve for the prompt and the
summary request). Kiyora's pre-flight queues a steered compaction at the same
thresholds before sending, keeping the last 12k tokens. `GET /api/chat/context`
reads usage and `POST /api/chat/compact` compacts now.

Each app process exposes a `boot_id` from `/api/chat/status`; a change makes the
drawer discard its stored session and transcript, so **every Kiyora restart starts
a fresh assistant session**. **Stop** calls `POST /api/chat/cancel` with the
request id, kills the `opencode run` process group and interrupts the OpenCode
session. It only stops processing: the partial reply stays marked as stopped and
the composer is immediately free for the next prompt. App-spawned sessions use
`--archived`, so they stay out of the terminal session list. Keep `AGENTS.md`
accurate: it is their primary map.

Response style for both: answer first; default to 1–3 short paragraphs or up to
5 bullets (under ~150 words); one recommendation; give the exact next step; no
filler, recap, closing pleasantries, or closing offers; do not narrate checks.
For creative asks, Kira may use 2–3 named directions with starter prompts, then
pick one and ask a single narrowing question. Errors and destructive actions
stay terse and warm-free. Go longer only when the user asks or safety requires
it.
