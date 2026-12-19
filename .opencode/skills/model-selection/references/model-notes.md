# Model notes

Keep this qualitative; the banner-specified `catalog.json` has the live numbers.

## SDXL Fast

- Fast, cheap, 1024², Lightning 4-step.
- Good for drafts, simple subjects, quick variations.
- Weak at precise text and complex multi-subject scenes.
- Negative prompt helps.

## SDXL Photo

- Photoreal, 30 steps, standard Juggernaut Ragnarok checkpoint.
- Negative prompt useful; avoid giant boilerplate.

## FLUX 3 Klein

- 16-step distilled, 1024² to 4K, better layout text than SDXL.
- No negative prompt; CFG 1.
- The official upsampler is not installed; Enhance is the substitute.
- INT8 attention patch needed on the current driver; remove after CUDA 13+.

## Wan 2.2 TI2V-5B

- Text-to-video and image-to-video, 480p drafts to 720p.
- 5 s at 720p is ~28 min on 8 GB; draft first.
- Describe motion, camera and duration.
- `vace_edit` restyles an existing clip; keep it short and small.

## Utilities

- `remove_bg`: rembg CPU, RGBA PNG, no prompt.
- `upscale`: Real-ESRGAN 2×/4×, no prompt.

## Backends and tiers

- Local GPU is the default and the only backend unless a paid backend is
  configured.
- Paid backends have a budget cap; check
  `/api/paid` and the backend notes before recommending one.
