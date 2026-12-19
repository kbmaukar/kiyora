---
name: prompt-craft
description: Turn a reference, vague look or rough idea into concrete prompt directions for Kiyora's image and video profiles. Use for style, lighting, lens, composition, materials, palette, negative prompts or reusable prompt writing.
---

# Prompt craft

Use this when the user asks for a look, style, prompt, reference decomposition or
"make it feel like X". Read the banner-specified `catalog.json` for the current profiles,
defaults and LoRA notes before naming a profile.

## Workflow

1. **Name the target.** Image, edit, video or utility; which profile is a good
   default. Do not recommend an unavailable profile without saying what is
   missing.
2. **Decompose the reference into ingredients**, not names: subject, medium,
   era, geometry, palette, materials, lighting, lens, composition, texture and
   mood. Avoid "in the style of" a living artist; translate the look instead.
3. **Give 2–3 named directions** with a starter prompt for each. Keep them
   genuinely different (e.g. poster, in-world scene, character portrait).
4. **Pick one** and say why it suits the request or the profile.
5. **Put the chosen prompt in a fenced code block**, with nothing else inside.
   The drawer adds a Copy button that preserves spacing and newlines.
6. Ask **one** question that meaningfully narrows the result (subject, aspect,
   poster vs in-world, mood).

## Rules of thumb

- Prefer concrete nouns and visual facts over quality spam. Drop
  "masterpiece, 8k, trending on ArtStation" unless the profile needs it.
- Keep one dominant light idea and one dominant composition idea. Too many
  competing directions flatten the image.
- For text rendering, quote the exact words and keep them short.
- For video, describe motion, camera move and duration, not just a still.
- For edits, describe what changes and what must stay.
- Negative prompts are profile-specific; check `references/negative-prompts.md`
  before adding one.

## Studio sequences and cast

When the user is working in **Studio**, prompts are beats in a sequence, not
standalone posters:

- **Lock carries the look.** The anchor already holds palette, lens, medium and
  seed. Item prompts should say what happens in this beat (framing, subject
  action, camera move) and avoid repeating the whole scene description.
- **Cast carries identity.** Named cast prompts are snippets, not scene
  prompts: 3–6 concrete visual anchors for a character (build, hair, wardrobe,
  signature prop), the geometry and light for a location, the medium and
  palette for a style. The same snippet joins every item that casts them, so
  keep it stable and free of one-off staging.
- **Continuity is explicit.** Reference the previous accepted take for
  continuity and the cast stills for identity. If an item must match an earlier
  frame, say so and keep the same seed/continuation mode.
- **Video beats.** One camera idea and one motion idea per clip; state what
  moves and what must stay fixed. For a still being animated, name the motion
  and let the still carry composition.
- **Consistency.** Keep the negative prompt stable across a sequence; changing
  it per beat reads as a different look.

## References

- `references/style-decomposition.md` — reference-to-ingredients examples.
- `references/lighting-and-lens.md` — light, lens, composition and texture.
- `references/profile-patterns.md` — SDXL, FLUX, Qwen, Wan patterns.
- `references/negative-prompts.md` — when to use a negative and what to avoid.
