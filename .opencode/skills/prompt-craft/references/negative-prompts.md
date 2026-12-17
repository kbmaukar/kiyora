# Negative prompts

Use a negative prompt only when the profile has a negative input and the
problem is something the positive prompt cannot fix. FLUX 2/3 and Qwen Omni
run CFG 1 and do not need one; adding SDXL boilerplate there wastes context.

## SDXL (Fast / Photo)

A short, targeted list beats a giant block. Pick only what applies:

- anatomy: `extra fingers, fused fingers, bad hands, extra limbs, deformed`
- face: `asymmetric eyes, cross-eyed, distorted face`
- text/watermark: `text, watermark, logo, signature` (unless text is wanted)
- frame: `cropped, out of frame, border, frame`
- quality: `blurry, low resolution, jpeg artifacts, oversharpened`
- style: `cartoon, anime, 3d render` (only when aiming for a photo)
- duplicate: `duplicate subject, twins` (only when unwanted)

Do not stack mutually contradictory style negatives. If the positive prompt is
already long, keep the negative shorter.

## Edits

For edits, put the constraint in the instruction rather than the negative:
"keep the pose and background, change only the jacket to red". A negative block
is usually the wrong tool for "don't change X".

## Video

Keep the negative short: `flicker, warping, morphing, extra limbs, text`. Motion
artifacts are better fixed with fewer frames, a smaller resolution or a simpler
action than with a longer negative.

## When not to use one

- FLUX 2 Klein, FLUX 3 Klein, Qwen Omni (CFG 1).
- Any profile whose manifest has no negative field.
- When the user wants a style that the negative would remove.
