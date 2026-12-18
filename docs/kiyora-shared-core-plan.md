# Kiyora — public-share, portability, and brand plan

> **Status:** Temporary implementation reference. Keep on the working branch until
> the Kiyora shared-core work is complete, then remove this file.

## Goals

1. Rename the product from **Loom** to **Kiyora**, and the assistant from
   **Lumi** to **Kira**, everywhere users and developers encounter them.
2. Make Kiyora a lightweight, portable, configuration-driven app that can be
   shared publicly and potentially open-sourced.
3. Ship **SFW by default** as the implicit state: standard models only, no
   NSFW assets/profiles/downloads/setup options. NSFW remains an unsupported
   outlier that a user can only add through their own extension layer.
4. Provide a zero-decision starter experience: free, no-login local models,
   auto-detected hardware, pre-ticked compatible choices, lighter fallbacks,
   and clear warnings when a user selects something beyond detected specs.
5. Make the local Qwen assistant the default Kira provider, with other
   providers configurable later.
6. Support a clean public core repo and a private personal overlay/fork that
   depends on it.

## Product principles

- Localhost-only by default; no accounts, tokens, or cloud keys required for
  the base experience.
- Single Python package, SQLite, vanilla JS, browser UI; no Node build, Docker,
  Redis, or nginx required.
- Managed or external ComfyUI. If no ComfyUI is installed, the setup wizard
  can install a managed copy under Kiyora's data directory.
- Core is small; optional capabilities (post-processing, assistant, video,
  paid backends, Telegram/webhooks) are lazy and degrade gracefully when
  dependencies or hardware are absent.
- Detection is advisory, not hostile: over-spec choices warn with concrete
  numbers and allow an explicit override; only truly impossible states (for
  example insufficient disk after selection) are blocked.

## Reference lessons (Locally Uncensored)

Reference: `https://github.com/PurpleDoubleD/locally-uncensored` (AGPL-3.0-only).

Use it as a benchmark for local runtime reliability and model management, not as
a template for scope or product direction. Adopt UX/architecture patterns by
independent implementation; do not copy AGPL source into Kiyora unless the
project adopts a compatible license.

Worth folding into the core runtime (mostly before the V1 cutoff):

- **Model bundle and download manager:** multi-file bundles (model plus text
  encoder/VAE/companions), exact byte counts and SHA-256, grouped progress with
  speed/ETA, pause/cancel/resume/retry, partial-file detection, verify/repair,
  trash instead of hard delete, destination inferred from the *running*
  ComfyUI's model-folder configuration, safe filename/subfolder validation. This
  is the backbone of the zero-decision starter pack.
- **Hardware fit model:** minimum vs comfortable VRAM derived from the largest
  weight plus working headroom, alongside RAM and disk headroom; CPU-memory
  planning/fallback estimates (16-bit weights can double in RAM on CPU). Reuse
  the same fit verdicts in setup, Model Manager and job warnings.
- **Managed/external ComfyUI lifecycle:** detect existing installs and running
  instances; managed install under Kiyora's data/config; repair/update/pinned
  version; missing custom-node pack detection and install; cancelable steps with
  log streaming; disk-space preflight. External ComfyUI remains first-class.
- **Pre-run GPU orchestration and observability:** free ComfyUI cached models
  before a job, unload/reload the assistant LLM when both compete for VRAM,
  count other processes' memory where available, expose live VRAM/RAM meters,
  and turn OOM errors into clear guidance. Keep our single-GPU serial queue.
- **Job transparency:** per-step/per-scene progress, live preview/thumbnail
  where ComfyUI supports it, explicit cancel that cleans partial outputs, and
  batch sub-progress over existing SSE/events.
- **ComfyUI workflow interoperability:** import both API-format and regular
  UI-format workflows via the running ComfyUI's node definitions, auto-detect
  prompt/seed/model/size inputs, detect missing node types, and surface the
  result as a user/overlay workflow without hand-writing manifests. Shipped
  curated profiles remain the default path.

Media and daily-use ideas to schedule after V1:

- Mask/canvas inpainting, erase/expand, transparent PNG output and highres pass
  presets where a profile supports them.
- Video end-frame/reference support, extend/continue with overlap, clip length
  presets per model family, guided multi-scene/long-video planning with
  progress and one stitched result.
- LoRA stack search, ordering, family-compatibility warnings/skipping of
  missing files, trigger-word copy and live folder scanning (we already have
  picks/weights/suggestions/conversion).
- Gallery folders, tags, favorites, soft-delete/trash+restore, multi-select,
  reuse-as-reference and lightbox actions.
- Assistant-to-Create handoff: Kira drafts a job/settings payload, shows a
  confirmation card, and only then queues through normal validation.

Do not copy:

- The all-in-one chat/coding-agent/tools/voice/computer-control/mobile/3D/
  music/cloud-marketplace scope; it conflicts with a lightweight public core.
- The uncensored/abliterated/NSFW-first catalog, defaults or marketing.
- A Tauri/Rust/React rewrite; our Python + vanilla JS + SQLite stack is a
  portability and auditability advantage.
- One-shot lane-and-gallery as the primary UX; Kiyora's Studio project
  continuity stays the center.

## Brand direction

`BRANDS.md` is the single source for visual and verbal conventions. **The
direction is decided:** Obsidian Tide (dark) and Obsidian Mist (light), recorded
in `BRANDS.md#direction` with tokens, type, layout, mark, Kira, components,
motion, accessibility and copy rules.

- It keeps Kiyora's existing colour roles (mint→cyan primary, violet Studio,
  gold Paid) on a denser "instrument panel" layout. It is **not** a re-skin of
  the Loom layout: Create becomes a three-pane workspace with a status bar and
  Studio gets a tree rail and a property-list inspector.
- Tide (dark) is the V1 default; the token architecture supports a per-theme
  set from the start. Mist (tinted light, never white-grounded) ships alongside it.
- The logo/wordmark, favicon, app icon and Kira mark change to match **Kiyora**
  and **Kira** (direction and usage rules in `BRANDS.md`).
- Replace product-name copy and assistant identity consistently; avoid
  hard-coded old names in UI strings, docs, assets, tests, and generated text.
- Fonts are self-hosted (Geist / Geist Mono), never loaded from a CDN, so the UI
  stays offline-capable.
- No backend change is required by the design direction.

## Global rename checklist (Loom → Kiyora, Lumi → Kira)

Scope to update in a dedicated rename pass before public release:

- **Product/UI/docs:** README, AGENTS-facing docs, assistant map, templates,
  CSS/JS strings, toasts, empty states, page titles, webhook names, API
  descriptions, comments where the name is user-facing.
- **Python package/CLI:** keep module package `app` unless packaging requires a
  rename; distribution name `kiyora`, CLI command `kiyora`, `[project.scripts]`
  entry point. Launchers/wrappers become `kiyora` (private wrapper can remain
  `kiyora-personal`).
- **Paths and state:** `data/kiyora.db`, config/state/data directories under
  `~/.config/kiyora`, `~/.local/share/kiyora`, `~/.local/state/kiyora`,
  output prefix `kiyora/`, error/log/event names.
- **Environment variables:** `KIYORA_*` as canonical names, replacing
  `LOOM_*`; provide a temporary legacy alias for the personal migration where
  needed, then remove it from the public v1 surface.
- **HTTP/webhooks:** `X-Kiyora-*` headers, event names, API docs, default
  filenames, downloaded media naming.
- **Assistant:** `ASSISTANT_IDENTITY` becomes Kira, system prompts/agents
  rename (`kira-guide`, `kira-admin`, `kira-prompt` or equivalent), drawer
  labels, prompts, test fixtures, docs. Default assistant provider becomes the
  local Qwen model rather than OpenCode.
- **Branding assets:** mark, wordmark, mono variants, Kira mark, favicon/app
  icons, social preview and screenshots, authored as SVG and exported per the
  paths in `BRANDS.md#assets-screenshots-and-exports`; self-hosted font files
  with their licence text.
- **Migration:** one-time helper for the private setup to move/copy
  `data/loom.db` and local config without silently overwriting data; public
  release starts clean.

## Public/private repository topology

```text
            ┌──────────────────────────────────────┐
            │ Public core repo: kiyora             │
            │ app, CLI, wizard, SFW catalog, docs  │
            └──────────────────┬───────────────────┘
                               │ pinned git tag / installed package
            ┌──────────────────▼───────────────────┐
            │ Private repo: kiyora-private         │
            │ overlay (workflows/models/LoRAs/     │
            │ samples/backends), config, wrapper   │
            └──────────────────────────────────────┘
```

- **Public repo contents:** app/core, setup/doctor CLI, default SFW workflows,
  starter model catalog, templates, samples, tests, migrations, license,
  release tags, public docs. No secrets, personal paths, personal backends,
  NSFW profiles/assets/URLs, or model weights.
- **Private repo contents:** `kiyora.toml`, private overlay directories
  (`workflows/`, `models/catalog.json`, `loras/registry.json`, studio
  templates/samples, personal recipes, `backends.json`), optional plugins, and
  a small wrapper that launches the pinned public core with `KIYORA_OVERLAYS`
  and `KIYORA_CONFIG`. Model weights remain on disk, never in Git.
- **Public history:** current repo history contains personal paths and
  NSFW/uncensored references, so create the public repo from a scrubbed
  snapshot (new/orphan history or history rewrite after audit), not a direct
  push. Preserve existing history in the private copy.
- **Core dependency:** package templates/static/workflows/studio data in the
  wheel so the private repo can depend on `kiyora @ git+...@vX.Y.Z` or an
  editable/sibling checkout.
- **Overlay contract:** core loads defaults → user config → overlay dirs →
  `KIYORA_*` env → runtime DB settings. Overlay can add/override workflows by
  id, merge LoRA/model catalogs, add templates/samples/backends, and optionally
  load plugins. `kiyora doctor --overlay` validates extensions and versions.
- **Private code changes:** prefer config/overlay/plugins. If core code must
  diverge, use a private repo with an `upstream` remote and keep diffs small;
  upstream generally useful changes to public core.

## Config and CLI direction

- One `kiyora.toml` (default config path XDG-based, overridable with
  `KIYORA_CONFIG`) plus `KIYORA_*` environment overrides.
- Sections for paths, ComfyUI, LLM/assistant, models/catalog, profiles/overlay
  dirs, backends, features, security, and setup state.
- In-repo CLI with `setup`, `up`, `start`, `stop`, `status`, `doctor`, `models`,
  `logs`, `free`, `ask`/assistant commands; no dependency on external
  `$HOME/.config/ai/env.sh` or `$HOME/.local/share/ai/bin/*` scripts.
- Replace WSL-specific paths/assumptions with detected/configurable service
  commands and state directories. Keep optional WSL conveniences only behind
  capability detection.

## SFW-by-default and NSFW outlier mechanism

- Shipped catalog contains only standard, non-uncensored models/profiles,
  standard Qwen for the assistant/enhancer, SFW samples and LoRA entries.
- Remove/replace uncensored defaults currently in manifests/docs/samples:
  Lustify NSFW checkpoint requirement/default, FLUX2 uncensored checkpoint,
  uncensored Qwen/Turbo descriptions and model defaults as applicable, No
  Filter/Heretic paid encoder defaults, abliterated LLM default, and NSFW
  recipe/sample content.
- Do not show SFW labels or setup toggles; SFW is simply the normal product.
- Optional extension metadata `"rating": "nsfw"` marks user-supplied entries.
  Core hides/refuses those entries unless the user explicitly opts in through
  an advanced Settings policy. Setup never offers or downloads them.
- Server-side enforcement covers local and remote jobs, catalogue listing,
  model downloads, recipes, and assistant context, not only UI visibility.
- Preserve one concise acceptable-use/legal note in docs without framing the
  normal app as an NSFW product.

## Starter pack, hardware detection, and setup wizard

- Base app installs/opens even with no ComfyUI, LLM, or models.
- Starter pack contains free, open, no-login SFW models and managed ComfyUI +
  required custom nodes. At most one default per media category to keep the
  initial download small.
- Catalog metadata per entry/variant: files with size/sha256, license, auth
  requirement, min/recommended VRAM, min RAM, disk requirement, backends,
  profiles, fallback relationships.
- Detect OS/WSL, architecture, Python/uv, CPU/RAM/disk, NVIDIA/CUDA/VRAM,
  AMD/ROCm/Vulkan, ffmpeg/ffprobe, bubblewrap/opencode if relevant, existing
  ComfyUI installs/running instances/ports, existing model directories, HF
  auth, network/ports.
- Fit states: **Recommended** (comfortable, pre-ticked), **Runs slower**
  (minimum only, optional), **Exceeds detected specs** (unticked with warning
  and explicit override), **Unsupported** (disabled). Consider VRAM, RAM, and
  disk together; support a lite image fallback tier for low-VRAM systems.
- Primary action: **Install recommended**. User can expand and tick/untick;
  summary shows download size, disk impact, and fit. Warnings state detected
  numbers and consequences. Offer advanced manual spec overrides.
- Hard blocks only for impossible conditions (insufficient free disk, missing
  required runtime). GPU driver/CUDA admin installs remain documented/detected
  rather than unattended.
- Cache hardware profile for the in-app Model Manager and repeat fit labels.

## Assistant: local-first Qwen with configurable providers

- Replace OpenCode-first default with a provider interface:
  - **Qwen Local** default: managed `llama-server` standard Qwen Instruct;
    size chosen from detected RAM/VRAM (comfortable vs lighter fallback);
    also powers Enhance prompt.
  - **OpenAI-compatible endpoint**: user-supplied base URL, model, optional
    key (covers Ollama, LM Studio, Jan, llama.cpp, vLLM, OpenAI, OpenRouter,
    etc.).
  - **OpenCode CLI**: optional advanced provider for agentic repo/admin work
    when installed and configured.
- Provider exposes chat streaming, one-shot rewrite, model info, context
  limit, tool/vision capability flags. Guide/Enhance work anywhere; typed
  stack actions use tool calling when supported; admin/workspace repo modes
  stay capability-aware and can recommend OpenCode.
- Settings → Assistant: provider, endpoint, model, key, test connection,
  capability/context display, masked secrets. Context compaction follows the
  selected model rather than hardcoded OpenCode limits.
- If no local LLM fits, install still succeeds with Assistant/Enhance
  unavailable and a clear configure-endpoint option.

## Roadmap (Kiyora V1 cutoff)

**V1 is the cutoff for a strong, ready core:** clean public/private split,
zero-decision install, reliable model/runtime management, implicit SFW
baseline, and local-first Kira. Media breadth and power features follow after
V1 so they do not delay core quality. The sequence below is rough ordering, not
calendar estimates.

### Pre-V1 phases

1. **Plan/brand branch (this branch):** store this reference and `BRANDS.md`;
   no functional rename yet.
2. **Rename and brand foundation:** implement Kiyora/Kira naming, CLI/package
   names, env/state/data naming, migration helper, identity/prompt tests, and
   the first stage of the brand/UI workstream below (tokens, marks, type).
3. **Self-contained core:** in-repo CLI/setup/doctor/stack scripts, TOML config,
   XDG paths, packaging data, optional dependency extras, replace hardcoded
   personal/WSL paths, CI/lock/tests.
4. **SFW cleanup and catalog:** replace uncensored defaults; remove NSFW
   references/samples; add extension rating gate; model catalog with licenses,
   exact bytes/SHA-256, multi-file bundles, and the robust download manager
   (resume/cancel/retry, verify/repair, safe destinations, partial detection).
5. **Setup wizard and runtime handling:** hardware detection with min/comfort
   fit labels, starter pack selection, warnings/overrides; managed or external
   ComfyUI detect/install/repair/update, custom-node checks and cancelable
   steps; optional extras; health checks.
6. **Assistant provider layer:** local Qwen default, OpenAI-compatible
   endpoint, capability-aware modes, Enhance integration, provider
   settings/UI/tests.
7. **Runtime reliability and workflow interop:** pre-run GPU orchestration
   (free cached ComfyUI models, coordinate/unload the local assistant model,
   CPU fallback planning, live VRAM/RAM meters, clear OOM messages), richer
   job progress/cancel/preview over SSE/events, and ComfyUI API/UI workflow
   import with input auto-detection and missing-node reporting.
8. **Overlay/public split:** overlay loading/merging/validation, extract
   private assets into `kiyora-private`, packaging/dependency wiring, scrub
   public history, docs/license/CI/release, migration verification.

### Brand and UI workstream

Implements `BRANDS.md` (Obsidian Tide / Mist). It runs alongside phases 2–7 so
the setup wizard, Model Manager and Kira provider UI are built on the new
system instead of being restyled afterwards. All stages are front-end only.

- **Stage A — tokens, marks, type (with phase 2):** converge `static/app.css`
  `:root` on the token map in `BRANDS.md` (Tide values, per-theme token blocks,
  `data-theme` on `<html>`, `color-scheme`); replace the typed "◆" with the SVG
  mark, add favicon/app icons and the Kira mark; self-host Geist / Geist Mono;
  set geometry (4 / 6 px radii, hairlines, no pane shadows); status chips,
  header pill, toasts and dialogs adopt the icon + word language and the
  accessibility budget. No layout change yet.
- **Stage B — layout (phases 5–6):** Create becomes composer │ monitor stage with
  transport bar │ tabbed History / Metrics / Recipes, with a status bar and the
  Kira overlay; Studio gets the tree rail, scene-numbered items with state
  flags, and the property-list inspector with a sticky primary. Below 700 px the
  panes collapse to one column and the Studio inspector becomes a bottom sheet.
  New surfaces (setup wizard, Model Manager, provider settings) use the same
  components from the start.
- **Stage C — theme and polish (shipped in V1.0):** Mist light theme and the
  Settings theme choice (System / Dark / Light), the ⌘K command palette, the
  phone bottom tab bar, and 36 px touch targets at ≤ 700 px, each verified
  against the contrast and keyboard budget. The Local / Paid header switch is
  deliberately absent; Paid is a coin chip on the profile and on Generate.

### V1 cutoff — must ship

- `kiyora` CLI boots the app on a clean machine with no personal scripts,
  no nginx, and no external config.
- A fresh install can auto-detect hardware, propose a fitting no-login SFW
  starter pack, install managed ComfyUI (or adopt an existing one),
  download/verify/repair models, and open the UI after one confirmation.
- Selected models exceeding detected specs show concrete warnings and require
  explicit override; impossible disk/runtime states block clearly.
- Model Manager shows fit labels, download progress/control, verify/repair and
  live VRAM/RAM meters; a job can surface step progress and cancel cleanly.
- Kira answers using local Qwen by default with no cloud account, and another
  OpenAI-compatible endpoint can be configured and tested; Enhance uses the
  same provider with graceful fallback when no LLM fits.
- Public repo contains no NSFW assets/profiles/URLs, personal config/secrets,
  or hard-coded Loom/Lumi naming; NSFW opt-in requires user-supplied extension
  entries and explicit policy enablement enforced server-side.
- The UI follows `BRANDS.md` Stages A and B: Tide tokens and per-theme token
  architecture, SVG mark/favicon/Kira mark, self-hosted fonts, the Obsidian
  Create and Studio structure, and the icon + word status language, with text
  contrast ≥ 4.5:1 and control edges ≥ 3:1 re-verified on the implemented UI.
- Private overlay runs against a pinned public tag, validates with doctor, and
  keeps personal workflows/models/backends private.
- Tests, lint, JS syntax checks, and fresh-install smoke checks pass.

### Post-V1 (explicitly not V1 blockers)

- **V1.1 — Editing and daily polish:**
  mask/inpaint editor, erase/expand,
  transparent PNG and highres presets where supported; LoRA stack search,
  ordering, family-fit warnings and trigger-word copy; gallery folders, tags,
  trash/restore, multi-select and reuse-as-reference.
- **V1.2 — Video and continuity depth:** end-frame/reference-driven animation,
  extend/continue clips with overlap, per-family clip lengths, guided
  multi-scene/long-video planning with progress and one stitched result,
  live preview/thumbnails.
- **V2 / optional overlays:** Kira assistant-to-Create confirmation handoff;
  motion control, lipsync, music, 3D or LoRA training only as opt-in packs;
  remote/mobile access or a desktop wrapper; benchmarking tools.
- **Never in core:** all-in-one chat/coding-agent/computer-control scope,
  uncensored/NSFW defaults, cloud marketplace, or an AGPL code copy.

## Completion criteria

The V1 cutoff checklist above is the release gate. After it is met, this
temporary plan file can be removed from the branch.
