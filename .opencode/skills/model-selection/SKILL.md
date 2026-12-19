---
name: model-selection
description: Choose a Kiyora profile, checkpoint, LoRA, aspect, quality preset or backend for a request. Use when asked which profile/model to use, why a result looks wrong, or how to trade speed against quality.
---

# Model selection

Read the `catalog.json` named by the message banner first: it has the live profiles, fields, defaults,
availability, LoRA catalogue and saved recipes. Never recommend a profile whose
`available` is false without naming the missing models.

## Decision tree

1. **What is the output?**
   - Image → `sdxl_fast`, `sdxl_photo`, or `flux3_klein`.
   - Image edit → `flux3_edit` (up to 2 refs) or `sdxl_edit`.
   - Video → `wan_t2v`, `wan_i2v`, or `vace_edit` for restyling a clip.
   - Utility → `remove_bg`, `upscale`.
2. **What matters most?**
   - Speed / drafts → `sdxl_fast`, or 480p Wan.
   - Photoreal → `sdxl_photo`.
   - Graphic composition → `flux3_klein`.
   - Reference-driven composition → `flux3_edit`.
3. **Is it available?** Check `available`, `missing_models`, `requires_input`,
   `max_inputs`, `supports_loras`.
4. **What does it cost in time?** On the 8 GB card, Wan 720p 5 s is ~28 min;
   SDXL Fast is seconds. Say the trade-off with real numbers when known.

## Checkpoints and profiles

- `sdxl_photo` uses the standard Juggernaut Ragnarok checkpoint. No Lightning
  LoRA, so ~30 steps.
- `flux3_klein` is 16-step distilled.
- Do not mix a speed LoRA with a profile that already bakes one in.

## LoRA selection

- Check compatibility on two axes: key format and architecture/block count.
- Qwen-Image 1.0 has 60 blocks; 2.1 has 32. A converted 1.0 LoRA on 2.1
  silently drops blocks.
- Prefer a small number of LoRAs (1–3). More weights compete and flatten the
  prompt.
- Confirm `N patches attached` with zero `lora key not loaded` warnings.
- Use `suggest` mode to review candidates, `manual` when the user names one.

## Presets, aspect and params

- Quality presets change steps/CFG; aspect presets change dimensions. The
  resolved values are authoritative.
- For text-heavy images, prefer a larger canvas and Qwen/FLUX 3.
- For video, draft at 480p and few frames, then final at 720p.
- Keep the user's explicit params unless they conflict with the profile's
  training (e.g. SDXL Fast with 30 steps).

## Saved recipes

The banner-specified `catalog.json` includes saved recipes (name, profile, presets, LoRAs,
negative, prompt suffix). When one matches, say so and offer to apply it rather
than rebuilding the settings from scratch.

## References

- `references/model-notes.md` — strengths, limits and gotchas per profile.
