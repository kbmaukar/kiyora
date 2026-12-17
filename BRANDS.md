# Kiyora Brands

This document is the home for Kiyora's visual and verbal identity. It is
intentionally a starting direction while the public-share work is in progress.

## Product naming

- Product: **Kiyora**
- Assistant: **Kira**
- The old names Loom/Lumi are retired from user-facing copy, assets, docs, and
  identifiers as part of the rename pass.

> **Implementation vs. brand.** The shared core renders **Kiyora** and **Kira**.
> "Kiyora" and "Kira" are the product and assistant names; remaining `loom-*`
> operational identifiers are compatibility details, not brand copy.

## Direction

**Adopted direction: Obsidian Tide (dark) and Obsidian Mist (light).** Chosen from
the design candidates on 2026-12-16. It keeps Kiyora's existing colour roles and
applies them to a denser, calmer "instrument panel" layout. Live specimens:
[dark](docs/brand-candidates/set-2b-obsidian-current-palette/dark.html) ·
[light](docs/brand-candidates/set-2b-obsidian-current-palette/light.html). Full
definition, token and contrast tables:
[set-2b-obsidian-current-palette/BRANDS.md](docs/brand-candidates/set-2b-obsidian-current-palette/BRANDS.md).
The V1.0 browser uses this direction in Tide and Mist.

**Character.** Precise, focused, calm, instrumented, familiar. Media is the
loudest thing on screen; the machine state stays visible and quiet.

**Colour roles (fixed).** Mint→cyan = primary action, focus, live state. Violet
(→ mint) = Studio and organisation. Gold = Paid scope only. Plus ok, warn, danger
and running status hues. Never convey state by colour alone: every status has an
icon and a word.

| Token | Role | Dark (Tide) | Light (Mist) |
|---|---|---|---|
| `--bg` | Page, stage well | `#0A0E14` | `#C9D8DE` |
| `--panel` | Panes | `#0D131C` | `#D7E4E8` |
| `--raised` | Cards, buttons | `#111823` | `#E4EEF1` |
| `--inset` | Fields | `#080C12` | `#F5FAFB` |
| `--line` / `--ctl` | Hairlines / control edges | `#1A2534` / `#5C7088` | `#B3C5CC` / `#5E7587` |
| `--text` / `--muted` / `--faint` | Text | `#E7EEF7` / `#8A9BB0` / `#7B8EA6` | `#0C1622` / `#34495D` / `#47596C` |
| Primary | Mint text · fill | `#6EE7B7` · `#6EE7B7→#67E8F9` | `#096048` · same fill |
| Studio | Violet text · fill | `#8B8CF8` · `#8B8CF8→#6EE7B7` | `#4343BA` · same fill |
| Paid | Gold text · fill | `#FDE047` · `#FDE047→#EAB308` | `#6E5000` · same fill |
| ok / warn / danger / running | Status text | `#34D399` `#FBBF24` `#FB7185` `#67E8F9` | `#086741` `#7F4B00` `#A81D38` `#085E73` |

Rules: bright colours are for **fills**; the light theme only darkens colours used
as **text or lines**. Gradients exist only for primary, Studio and Paid fills.
The light theme's ground is a tinted sea-glass, **never white**; near-white is an
accent (fields, lockup tiles) only. The media monitor, media overlays and
status fills stay on dark navy tokens in both themes. Contrast was computed for
every pair (text ≥ 4.5:1, control edges ≥ 3:1); the lowest text pair is 4.51:1.
Gold and warning amber are close in hue, so Paid always carries a coin icon and
warnings a triangle and a word.

**Type.** Geist (UI) with Inter Tight / Inter / system fallbacks, and Geist Mono
(JetBrains Mono / system mono) for data, with tabular numerals. Scale: 11 mono
labels · 12 secondary · **13 base** · 15 dialog title · 20 section. Weights 400 /
500 / 600. Webfonts are not yet bundled; self-hosting is an open task.

**Shape and density.** 4 px control and 6 px pane radii, 1 px hairlines, no panel
shadows (a 1 px inner highlight on raised surfaces), 4 px spacing grid, 28 px
controls, 44 px header. Motion only while work is happening, and none under
`prefers-reduced-motion`.

**Layout.** Create is a three-pane workspace (composer │ monitor stage with
transport bar │ tabbed History / Metrics / Recipes) with a status bar and a ⌘K
command header. Studio keeps rail │ board │ inspector, with a tree rail, scene-
numbered items with state flags, and a property-list inspector with a sticky
"Generate next take". Kira opens as a header-toggled overlay. Below ~700 px the
panes collapse to one column; Studio's inspector becomes a bottom sheet.

**Mark and wordmark.** A monolithic K (vertical stem plus one diagonal aperture)
on a navy tile, K in `#E7EEF7`; the aperture dot is the mint→cyan gradient. The
tile is navy in both themes. Wordmark: uppercase **KIYORA**, 600, +0.22 em
tracking. Minimum sizes: 16 px mark, 12 px wordmark text. **The mark is accepted
as the Kiyora logo** (2026-12-16); this is a non-commercial project, so no further
logo design or trademark work is planned. SVG sources are in `static/brand/`.

**Kira.** A ring with a mint→cyan dot, a standby light rather than a face: still =
idle, pulsing dot = thinking, ticking ring = speaking. It never reuses the K.

**Voice.** Name the action and its consequence; answer first. UI copy is literal
and verb-first ("Generate", "Free memory"). Kira is warm and idea-forward about
prompts and precise about operations: one recommendation, the exact next step, no
filler. Errors are terse ("Out of VRAM during decode. Free memory, then retry at
480p."); Paid and destructive actions state the cost or what is lost.

**Reference only, not adopted:** the other five candidates (Afterglow, Daybreak,
Obsidian/Porcelain, Safelight, Contact Sheet) remain in the candidates folder as
explored alternatives.

## Brand system rules

These complete the direction above. Where a value is a judgement rather than
something verified in the specimens, it says so.

### Logo and wordmark usage

- **Lockup.** Mark + uppercase **KIYORA** (600, +0.22 em tracking). Use the lockup
  in the header and on public pages; use the mark alone where space is below
  ~96 px wide (favicon, app icon, avatar, tab).
- **Clear space:** at least one K stem-width on all sides. **Minimum size:** mark
  16 px; lockup 80 px wide (wordmark text no smaller than 12 px).
- **Colour:** the navy tile is fixed in both themes; the aperture dot is the
  mint→cyan gradient. Allowed mono versions: pale `#E7EEF7` on navy, ink
  `#0C1622` on light, and ink on the mint→cyan gradient. No other colours.
- **Don't:** recolour the tile, put the gradient dot on a mint or cyan field,
  outline or stretch the K, add effects (glow, shadow, bevel), set the wordmark in
  another typeface, or write the name in all caps in running text.
- **Prose:** always **Kiyora** and **Kira**, title case. Uppercase KIYORA appears
  only in the lockup.

### Kira

- Mark: ring + gradient dot, three states (idle, thinking, speaking). Sizes 16,
  20, 24, 32 px in the UI; 56 px for empty states. Never overlays the K; never a
  face, avatar photo or mascot.
- Respects reduced motion: the dot stays still and the state is carried by a text
  label ("Thinking…").
- Name in copy: "Kira" with no honorific or role suffix; the mode badge
  (guide / admin / workspace) carries capability.

### Iconography and actions

- **Icons:** inline SVG on a 24 px grid, 1.6 px stroke, round caps and joins,
  `currentColor`, rendered at 16 px by default (13 px inside chips). One shared
  symbol sprite, no icon font and no emoji in the UI.
- **Icon-only buttons** need an `aria-label` and a `title`. Anything repeated per
  item (rename, refresh, delete, pin, download) is icon-first; anything that
  commits work or money is a labelled button.
- **Hierarchy per region:** one gradient primary (Generate, or Generate next take
  inside Studio), outlined secondaries, ghost tertiaries, red-outlined
  destructive. Destructive confirmations name what is lost and use a solid danger
  button only inside the confirmation.
- **Spend:** a Paid primary always shows the estimate (`Generate · ≈$0.05`) and
  the coin icon.

### Components

| Component | Rule |
|---|---|
| Button | 28 px (24 small, 36 large), 4 px radius, 1 px `--ctl` edge, 13 px / 500; primary 600 |
| Input / select / textarea | `--inset` fill, 1 px `--ctl` edge, 4 px radius, mono label above (11 px caps) |
| Segmented control | 2 px inset rail; Create active = mint→cyan, Studio active = violet→mint, Paid active = gold |
| Status chip | Icon + word on a 12 % tint, 22 px high; queued is dashed; never colour only |
| Header pill | Ready · Starting · Partial · Offline · Error; "Generating" replaces Ready while busy |
| Card / pane | `--panel` with 1 px `--line`, 6 px radius, inner highlight, no outer shadow |
| Toast | Left 3 px bar in the role colour (mint, gold, amber, red) + icon + one sentence |
| Dialog | `--raised`, 6 px radius, one primary and one cancel; destructive names the loss |
| Meter / progress | 4 px track; cyan meters turn amber when hot; sampling bar shows step text |
| Empty state | Dashed icon box, one-line title, one-line next step; no illustration |

### Motion

- Transitions 120 ms (press), 150 ms (hover), 180 ms (toast), 400 ms (meter width).
- The only loops report work: 1.1 s dot pulse / spinner, 1.2 s progress sweep,
  1.6 s "Generating" blink. No decorative or ambient animation.
- `prefers-reduced-motion` removes every animation and transition; state is still
  carried by icon and text.

### Accessibility budget

- Text ≥ 4.5:1, large text and meaningful UI edges ≥ 3:1, in both themes;
  re-verify when tokens change (the specimen table is the baseline).
- Focus ring: 2 px `--signal` outline, 2 px offset, on every interactive element.
- Status is never colour alone: icon + word. Gold and amber are close in hue, so
  Paid always has the coin and warnings always have the triangle.
- Landmarks, one `h1` per page, labelled icon buttons, alt text on media.
- **Touch (judgement):** visual controls stay 28 px, but on `pointer: coarse` the
  hit area grows to at least 40 × 40 px by padding; inspector and tab bars use 44 px
  rows.

### Theme, type and responsive policy

- **Themes:** default follows `prefers-color-scheme`, falling back to
  Tide; the Settings choice (System / Dark / Light) persists in the browser and
  overrides it. Apply the selection as
  `data-theme` on `<html>` with a token set per theme and `color-scheme` set to
  match. Light is **never white-grounded**: Mist's ground stays the tinted sea-glass.
- **Fonts:** Geist and Geist Mono, self-hosted as WOFF2 subsets under `static/`
  with `font-display: swap`, never from a CDN (local-first, offline). Keep the
  OFL licence text with the files and re-check it when bundling. The system
  stack remains the fallback, so a missing font is harmless.
- **Breakpoints:** 1060 px (three panes → two) and 700 px (one column; Studio
  inspector becomes a bottom sheet; bottom tab bar on phones). Container queries
  on the app frame, so embedded previews behave the same as the page.
- **Density:** 13 px base is the floor for body text; 11 px only for mono caps
  labels.

### Voice, copy and naming rules

- UI copy is literal, verb-first, sentence case, no exclamation marks and no emoji.
- Errors name the cause and the next step; spend and deletion name the amount or
  what is lost.
- Kira: answer first, one recommendation, exact next step, no filler or closing
  offers; warm and idea-forward for prompts, precise for operations. Reusable
  prompts and commands go in code blocks with a Copy action.
- Replace Loom → Kiyora and Lumi → Kira everywhere users meet them (UI strings,
  page titles, tooltips, stop notice, docs, tests, generated text). Operational
  identifiers follow the rename checklist in the plan, not this document.
- **Descriptor (decided):** "Kiyora is a local-first prompt-to-media studio."
  **Tagline (provisional, optional):** "Prompt in, picture out." Revisit before the
  public release; do not use it in the app UI until confirmed.

### Assets, screenshots and exports

| Asset | Path and format |
|---|---|
| Mark and mono variants | `static/brand/kiyora-mark.svg`, `kiyora-mark-mono-pale.svg`, `kiyora-mark-mono-ink.svg` (**exist**) |
| Kira mark | `static/brand/kira-mark.svg` (**exists**; ring uses `currentColor`, default `#8A9BB0`) |
| Wordmark | Live text in Geist 600, +0.22 em, uppercase. No SVG file until the font is bundled and can be outlined |
| Favicon / app icon | `static/favicon.svg` (primary), `favicon-32.png`, `apple-touch-icon-180.png`, `icon-512.png` (**exist**); the last two export from `static/brand/app-icon-fullbleed.svg`, a full-bleed square with the K scaled 1.35× |
| Social preview | `docs/brand/social-preview-1280x640.png` (**not yet made**) |
| Screenshots | `docs/screenshots/<view>-<theme>.png`, e.g. `create-tide.png`, `studio-mist.png`; 1440 × 900, 1×, PNG |

Screenshots and previews use only committed sample media (`studio/samples/`),
contain no personal prompts, paths or account data, and show the intended names.
Brand assets are authored as SVG; PNGs are exports, not sources. The files are
in the repository but **not yet referenced by the app**: wiring the favicon and
header mark into `templates/` belongs to Stage A of the plan.

### Token migration map (for the implementation pass)

Keep existing variable names working during the transition, then converge on the
new names. `static/app.css` `:root` becomes the dark token set; a
`[data-theme="light"]` block carries Mist.

| Current | New | Note |
|---|---|---|
| `--bg` | `--bg` | unchanged value |
| `--bg-2` | `--panel` | panes |
| `--panel` | `--raised` | cards, buttons |
| `--panel-2` | `--inset` | fields |
| `--border-soft` / `--border` | `--line` / `--line-2` | `--ctl` is new (control edges ≥ 3:1) |
| `--text` / `--muted` / `--faint` | same | `--faint` lightens to `#7B8EA6` |
| `--accent` / `--accent-3` | `--signal` / `--run` | mint / cyan |
| `--accent-2` | `--studio` | violet |
| `--paid-1` / `--paid-2` / `--paid-ink` | `--grad-paid`, `--paid`, `--paid-ink` | gold |
| `--ok` / `--warn` / `--danger` | same | plus `-fill` and `-tint` variants |
| `--radius` (16 px) | `--r` (6 px), `--r-sm` (4 px) | geometry change |
| `--shadow` | removed on panes | kept only for floating layers |

### Implementation staging

Sequenced in [the V1 plan](docs/kiyora-shared-core-plan.md#brand-and-ui-workstream):
tokens, marks and type first (with the rename), then the Create/Studio layout.
V1.0 Stage C ships Mist plus the persisted System / Dark / Light browser setting
across Create, Studio, Outputs and Metrics. The command palette, phone tab bar and
expanded touch targets remain deferred to V1.1. Nothing in Stage C requires a
backend change.

## Current implementation baseline

Visual reference: [brand-current-state.html](docs/brand-current-state.html)
(static, opens without a server). Evidence: `templates/index.html`,
`static/app.css`, `static/app.js`, `static/studio.js`, `README.md`, `AGENTS.md`,
`docs/screenshots/`, `studio/samples/`.

**Character.** Focused, local-first "creative machinery": a compact dark studio
tool where generated media is the centre and machine state (GPU, VRAM, steps,
paths) stays visible but quiet. The browser ships Tide and Mist through a shared
`data-theme` and matching `color-scheme`.

**Information architecture.** One page with a sticky top bar: brand ·
**Local │ Paid** scope · **Create │ Studio** view · one status pill (Ready /
Starting / Partial / Offline / Error, "Generating" while busy) · Assistant, Docs,
Settings icons. Scope filters history, metrics and sessions; a job's scope follows
the backend it ran on. Secondary surfaces are modals and drawers (Settings →
Services / Generation / Notifications / Paid / Policy; Docs; recipe import/edit;
Compare A/B; project and cast editors; assistant drawer) plus two pages,
`/outputs` and `/metrics`.

**Create** is a two-column workbench: left = Composer (profile, recipes tray,
prompt, Enhance, reference dropzone, presets, Advanced, big Generate) then
History; right = Metrics (4 cards + GPU/VRAM/RAM meters + Free memory) then the
Result viewer (prev/next, download, folder, re-run, delete). ≤1100px it reads
composer → metrics → result → history.

**Studio** is a three-column workspace for projects that go
**draft → lock → produce**: Projects rail (Image / Video groups, "Start from"
templates) │ Board (locked-direction card, brief and pins, batch add, item cards,
exports) │ Inspector (label, prompt, Draft / Cast / Parameters / References,
"Generate next take", Takes). Rail 220–260px, inspector 260–330px.

| Dimension | Observed |
|---|---|
| Canvas / panels | `#0A0E14` → `#0D131C`; panel `#111823`, input `#0F1620`; borders `#223044` / `#1A2534` |
| Text | `#E7EEF7`, muted `#8A9BB0`, faint `#5F7188` |
| Action accents | mint `#6EE7B7` → cyan `#67E8F9` (primary, 135°); violet `#8B8CF8` → mint (Studio primaries and active Studio switch, 90°) |
| Paid scope | gold `#FDE047` → `#EAB308`, ink `#241C02`; recolours mark, scope switch, Generate and toasts together |
| Status | ok `#34D399`, running cyan, queued/warn `#FBBF24`, failed/danger `#FB7185` |
| Type | system sans and system mono, no webfont; 20 / 15 (caps panel titles) / 14 / 13 / 12 / 11px |
| Shape | panels 16px, modals 18px, cards 12px, controls 10px, icon buttons 8px (30px), pills 999px; 1px borders; one shadow `0 18px 50px rgba(0,0,0,.35)`; 22px page padding, 18px gaps |
| Actions | one gradient primary per region, outlined ghost secondaries, 30px line-icon actions with title + aria-label, red-tinted destructive |
| Motion | pulse 1.2s / blink 1.6s while generating, indeterminate bar 1.4s, toast pop 180ms, press 1px; `prefers-reduced-motion` disables all |
| Voice | literal, verb-first UI copy; assistant answers first, ≤5 bullets, one recommendation, no filler; errors terse |
| Identity | typed "◆" in a mint→cyan rounded square plus plain wordmark; no SVG logo, no favicon, no assistant mark |

**Naming inconsistencies today.** README says "the product is Loom"; this file
says Loom/Lumi are retired. The title comes from a template variable but the
brand-home tooltip, assistant drawer, stop notice and service buttons hard-code
"Loom"/"Lumi" (`templates/index.html`, `static/app.js`). Operational names —
`loom` CLI, `LOOM_*`, `data/loom.db`, `loom/` output prefix, `X-Loom-*`,
`loom-*` agents, `lumi/<session>` branches — also carry the old names. This is an
inventory, not a rename decision.

**Theme.** Tide and Mist ship in V1.0. The shared browser preference supports
System, Dark and Light; System follows the OS while open, and manual choices
persist across navigation and reload.

**Strengths.** Strict semantic colour roles (gold means Paid, violet means
Studio); media-first layouts; Studio's rail/board/inspector; honest, concise
voice; zero-dependency fast UI; committed sample media.

**Undefined.** Mobile patterns beyond column collapse, the provisional tagline,
empty-state art, social and screenshot conventions.

## Design candidates

Six proposals in three sets (each a dark and a light variant), plus the follow-up
Set 2B, with a comparison, live in
[docs/brand-candidates/](docs/brand-candidates/README.md). Set 2B (Obsidian Tide /
Mist) was adopted as the direction above; the rest are kept as a record. Nothing
outside the adopted Tide/Mist direction is implemented in the app.

## Still open

Decided in this document: colour roles and tokens for both themes, type, shape,
layout, mark and wordmark rules, Kira, iconography, components, motion,
accessibility budget, theme/font/touch policy, copy rules, descriptor, asset
paths and token migration.

What remains needs production work or a later decision, not more direction:

- Review the mark at 16 px (the 32 px favicon was exported and viewed, the
  16 px rendering was not), and make the social preview image.
- Bundle and licence-check Geist / Geist Mono.
- Confirm or replace the provisional tagline.
- Continue the T028 host qualification for Mist on real displays and under
  colour management; the tinted ground and brown-looking gold text remain the
  first visual review items.
- The ⌘K command palette remains deferred to V1.1.
- Final screen-reader audit of the implemented UI; the offline/browser T021
  fixture verifies keyboard focus, reduced motion and rendered pairs, not
  assistive-technology announcements.
