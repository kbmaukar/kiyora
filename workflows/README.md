# Workflow profiles

Each subdirectory is one profile. Add a folder, press **Reload profiles** in the UI
(or `POST /api/profiles/reload`) — no Python changes needed.

```
<profile_id>/
├── manifest.json   # metadata, fields, param -> node mapping, required models
└── workflow.json   # ComfyUI API-format graph: {"<node_id>": {"class_type": ..., "inputs": {...}}}
```

Required manifest keys: `id`, `name`, `description`, `kind`.
Optional: `order`, `enabled`, `notes`, `requires_models`, `input`, `inputs`,
`params`, `defaults`, `fields`, `presets`, `lora_base`, `utility`,
`prompt_optional`, `tier`, `modes`, `default_backend`, `estimate_usd`,
`max_usd`, `nsfw_allowed`, `rating`. Omitted ratings default to `public`.
`rating: nsfw` is usable only from a caller-supplied overlay after the
server-side advanced opt-in is enabled; shipped core entries stay public/SFW,
and setup never offers rated entries.

`params` values are either one target:

```json
"prompt": {"node": "6", "input": "text"}
```

or several, when one value must drive multiple nodes:

```json
"width": [
  {"node": "60", "input": "width"},
  {"node": "50", "input": "custom_width"}
]
```

`prompt` and `negative` are injected automatically. `filename_prefix` is always
namespaced to `kiyora/<job_id>`.

`derived` writes one value to several inputs, optionally divided. The
dual-sampler Wan 2.2 A14B graph uses it to split the total step count in half:

```json
"derived": {
  "steps": [
    {"node": "81", "input": "steps"},
    {"node": "81", "input": "end_at_step", "div": 2},
    {"node": "78", "input": "steps"},
    {"node": "78", "input": "start_at_step", "div": 2},
    {"node": "78", "input": "end_at_step"}
  ]
}
```

`div` is integer division. Every `params` and `derived` target must name an
existing node; a typo is a `WorkflowError` instead of a half-built graph.

`lora_base` is `{"node": "<loader>", "model_out": 0}` (plus optional `clip_out`
for `LoraLoader`) when the graph has one base model. A graph with several —
Wan 2.2 A14B's high- and low-noise loaders — declares a list, and the same LoRA
chain is inserted after each base, with each base's consumers repointed to its
own chain:

```json
"lora_base": [
  {"node": "75", "model_out": 0},
  {"node": "76", "model_out": 0}
]
```

The chain node ids are `lora_<i>` for a single base and `lora_<base>_<i>` for a
list.

`tier: "paid"` makes a profile Paid-only and defaults `modes` to `["paid"]`.
Paid profiles usually omit `requires_models` because the remote host owns its
files, set `default_backend`, and carry `estimate_usd`/`max_usd`. A local-only
profile is refused on a `tier: "paid"` backend; add `"paid"` to its `modes` if
that host really has the model files.
