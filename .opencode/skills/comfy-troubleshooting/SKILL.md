---
name: comfy-troubleshooting
description: Diagnose Loom job failures, stuck renders, OOM, missing models, LoRA key mismatches, service outages and decode stalls. Use when a job fails, a service dot is red, or the user asks why a render will not start or finish.
---

# ComfyUI troubleshooting

Start with evidence, then one fix. Do not guess a cause from the prompt alone.

## Mode

- **Guide**: the repository, `data/logs` and the shell are not mounted. Read the
  `diagnostics` block in the banner-specified `ui-state.json` and use the typed tools:
  `loom_status`, `loom_doctor`, `loom_logs`, `loom_start`, `loom_free`,
  `loom_retry`. Act, then report the result. The file paths and shell commands
  below are for Admin.
- **Admin**: the paths and commands below work (read-only without Workspace).
  Service recovery still goes through `loom_start`, not `loom start`.

## Triage order

1. `GET /api/health` — Loom, ComfyUI, LLM states and queue counts.
2. The job itself: `GET /api/jobs/<id>` or the Result panel error. Check
   `data/logs/errors/` for the full artifact when the UI truncates it.
3. The banner-specified `ui-state.json` — current services, active job, open panel and
   visible controls. Read it before asking the user what they see.
4. Service health: use `loom_status` or `loom_doctor`. Raw service logs stay
   operator-only and are not forwarded to the assistant.
5. Only then choose a fix.

## Fast checks

| Symptom | Likely cause | First check |
|---|---|---|
| ComfyUI dot red | service stopped or crashed | `loom_status`, ask the operator for `loom logs comfy` |
| LLM dot red | llama.cpp stopped | `loom_status`, ask the operator for `loom logs llm` |
| Job queued forever | ComfyUI not ready or queue stalled | `/api/health`, ComfyUI `/queue` |
| Job fails before sampling | missing model, bad graph, validation | error artifact, model paths |
| CUDA OOM | model too large / too many refs | `nvidia-smi`, `loom free` |
| Stuck at decoding | long VAE decode, not sampling | progress label, elapsed time |
| LoRA key not loaded | key format or architecture mismatch | `loom lora verify`, patch count |
| Prompt has no effect | wrong profile, negative conflict, LoRA trigger | job settings, profile notes |
| Text is garbled | small area or weak text model | use Qwen Omni / FLUX 3, short text |

## Fixes

In Guide, call the tool and report the new state — do not tell the user to run
`loom start` and reload. In Admin, the same tools are available; use the commands
only for inspection.

```text
loom_status            # readiness and probe detail
loom_doctor            # GPU, RAM, disk, queue, newest permitted error
loom_logs(comfy|llm)   # confirms raw logs are operator-only
loom_start(comfy|llm|all)  # re-attaches the model disk, starts, waits
loom_free              # unload cached models when no job is active
loom_retry(job_id)     # queue a failed job again
```

Admin inspection commands: `loom status`, `loom logs comfy`, `loom logs llm`,
`loom lora verify <id>`.

Useful links: `[Services](/?panel=settings&tab=services)`,
`[this job](/?job=<id>)`, `[Studio](/?view=studio)`.

## Fixes that need the host or Admin

Editing configs, changing the model disk, drivers, `sudo`/systemd or stopping
services by command. Guide states the single host step and stops. Admin with
Workspace can edit a clone; the real repo stays read-only. Warn that restarting
Loom marks in-flight jobs `interrupted`.

## LoRA compatibility

Two independent axes:

- **Key format** — fix with `loom lora convert`.
- **Architecture / block count** — Qwen-Image 1.0 has 60 blocks, 2.1 has 32.
  A converted 1.0 LoRA on a 2.1 model silently drops blocks.

Acceptance: `N patches attached` with zero `lora key not loaded` warnings.

## Decode stalls

A 720p Wan clip can decode for several minutes. The amber **Stop job** warning
appears after five minutes of post-sampling. Before calling it stuck, check the
progress label (decoding / finalizing), elapsed time and GPU utilisation. If it
is actually hung, stop and re-run at 480p or fewer frames.

## References

- `references/error-signatures.md` — common log phrases and what they mean.
