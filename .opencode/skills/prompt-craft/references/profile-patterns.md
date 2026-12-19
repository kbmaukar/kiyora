# Profile patterns

Read the banner-specified `catalog.json` for the live fields, defaults and availability.
These are starting points, not rules; respect the user's presets and params.

## SDXL Fast (`sdxl_fast`)

- 1024², Lightning LoRA, **4 steps**, CFG **1.0**.
- Prompt: compact comma-separated descriptors work well; a short negative
  prompt helps.
- Best for quick drafts, simple subjects, loops of variations.
- Do not mix with a 30-step photographic recipe; the Lightning LoRA expects the
  fast schedule.

## SDXL Photo (`sdxl_photo`)

- 832×1280 default, standard Juggernaut Ragnarok, **~30 steps**, CFG
  **5.0**.
- Prompt: natural but concrete; include lens, light and skin/material detail.
- Negative prompt is useful for anatomy, text and unwanted styles.
## FLUX 3 Klein (`flux3_klein`)

- 1024² default (up to 4K), **16 steps**, CFG **1.0**, distilled.
- Prompt: natural language, clear layout and text instructions. It handles
  layout text better than SDXL.
- No negative prompt needed. Kiyora's Enhance is the substitute for the missing
  official upsampler.

## Image edits

- `flux3_edit`: instruction edit with up to **2** references, 16 steps, CFG 1.
  Say what changes and what must stay; references drive composition.

## Video

- `wan_t2v` / `wan_i2v`: Wan 2.2 TI2V-5B, 480p drafts to 720p, 8 steps, CFG 5.
- Prompt: subject + action + camera move + environment + light + duration.
  Describe motion, not a static scene.
- 5 s at 720p is roughly 28 min on the 8 GB card; suggest a 480p draft first.
- `vace_edit`: restyle an existing clip; keep it 2–3 s and 512–832 px on 8 GB.

## Utilities

- `remove_bg`: rembg on CPU, image → RGBA PNG. No prompt needed.
- `upscale`: Real-ESRGAN 2×/4×. No prompt needed.

## Prompt length

- SDXL: short to medium, front-load the important nouns.
- FLUX 3: a compact paragraph is fine.
- Wan: one paragraph with explicit motion and camera.
- Always put the final prompt in a fenced code block for the Copy button.
