"""`kiyora lora` — review and pin LoRAs into the catalogue.

Nothing here runs during generation. Discovery is interactive: you see the
candidate, its licence, size and key format, then decide.

    kiyora lora search "anime" --base sdxl
    kiyora lora add nerijs/pixel-art-xl --profiles sdxl_fast --tags pixel-art,illustration
    kiyora lora list
    kiyora lora verify
    kiyora lora remove pixel-art-xl
"""
from __future__ import annotations

import argparse
import json
import os
import re
import struct
import sys
from pathlib import Path
from typing import Any

import httpx

from . import config, loras
from .loras import LoraEntry, LoraRegistry, detect_format, save_registry, sha256_file

BASES = {
    "sdxl": "stabilityai/stable-diffusion-xl-base-1.0",
    "flux": "black-forest-labs/FLUX.1-dev",
    "qwen": "Qwen/Qwen-Image",
    "wan": "Wan-AI/Wan2.2-TI2V-5B",
}
UA = {"User-Agent": "kiyora-lora-cli/1.0"}
MAX_LORA_MB = 1500           # real LoRAs are small; checkpoints are GBs
EXCLUDE_WORDS = ("controlnet", "diffusion_pytorch_model", "optimizer", "ema")


def _looks_like_component(repo: str, path: str) -> bool:
    haystack = f"{repo} {path}".lower()
    return any(word in haystack for word in EXCLUDE_WORDS)


def _headers() -> dict[str, str]:
    token = os.getenv("HF_TOKEN") or os.getenv("HUGGING_FACE_HUB_TOKEN")
    return {**UA, **({"Authorization": f"Bearer {token}"} if token else {})}


def _get(path: str, **params) -> object:
    url = f"https://huggingface.co{path}"
    with httpx.Client(timeout=30, headers=_headers(), follow_redirects=True) as client:
        response = client.get(url, params=params or None)
        if response.status_code == 404:
            raise SystemExit(f"Not found: {url}")
        if response.status_code >= 400:
            raise SystemExit(f"HF API {response.status_code}: {response.text[:300]}")
        return response.json()


def _licence_of(tags) -> str:
    for tag in tags or []:
        if tag.startswith("license:"):
            return tag.split(":", 1)[1]
    return "unknown"


def _safetensors_in(repo: str) -> list[dict]:
    tree = _get(f"/api/models/{repo}/tree/main", recursive="true")
    files = []
    for item in tree if isinstance(tree, list) else []:
        if item.get("type") != "file" or not item["path"].endswith(".safetensors"):
            continue
        path = item["path"]
        if _looks_like_component(repo, path):
            continue
        mb = round((item.get("size") or 0) / 1048576)
        if mb > MAX_LORA_MB:
            continue
        files.append({"path": path, "mb": mb})
    return sorted(files, key=lambda f: f["mb"])


def cmd_search(args) -> int:
    base = BASES[args.base]
    results = _get(
        "/api/models",
        filter=f"base_model:adapter:{base}",
        sort="downloads",
        direction="-1",
        limit=args.limit,
    )
    if not isinstance(results, list) or not results:
        print(f"No adapters found tagged for {args.base} ({base}).")
        return 1

    rows = []
    for item in results:
        licence = _licence_of(item.get("tags"))
        if not args.any_license and licence not in loras.ALLOWED_LICENCES:
            continue
        try:
            files = _safetensors_in(item["id"])
        except SystemExit:
            continue
        if not files:
            continue
        best = files[0]
        rows.append((item["id"], licence, best["mb"], item.get("downloads", 0), best["path"]))

    if not rows:
        print("Nothing passed the licence filter. Re-run with --any-license to see all.")
        return 1

    print(f"\nAdapters for {args.base}  ({base})\n")
    print(f"{'repo':52} {'licence':24} {'MB':>6} {'downloads':>10}  file")
    print("-" * 130)
    for repo_id, licence, mb, downloads, path in rows:
        print(f"{repo_id[:52]:52} {licence[:24]:24} {mb:6} {downloads:10}  {path}")
    print("\nPin one with:")
    print(f"  kiyora lora add {rows[0][0]} --profiles <profile> --file {rows[0][4]}")
    return 0


def _slug(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")[:60] or "lora"


def cmd_add(args) -> int:
    registry = LoraRegistry()
    registry.load()
    if not registry.writable:
        print(f"LoRA registry is overlay-owned and read-only: {registry.path.resolve()}")
        return 1
    lora_id = args.id or _slug(Path(args.file or args.repo).stem)
    if registry.is_overlay_owned(lora_id):
        print(f"Refusing to replace overlay-owned LoRA: {lora_id}")
        return 1

    repo = args.repo
    meta = _get(f"/api/models/{repo}")
    licence = _licence_of(meta.get("tags"))
    revision = meta.get("sha", "")

    if not args.any_license and licence not in loras.ALLOWED_LICENCES:
        print(f"Licence '{licence}' is not on the allow-list for {repo}.")
        print("Review it, then re-run with --any-license to accept.")
        return 1

    files = _safetensors_in(repo)
    if not files:
        print(f"No .safetensors files in {repo} (refusing pickle formats).")
        return 1
    wanted = args.file or files[0]["path"]
    match = next((f for f in files if f["path"] == wanted), None)
    if match is None:
        print(f"{wanted} not found. Available:")
        for f in files:
            print(f"  {f['path']}  ({f['mb']} MB)")
        return 1
    if not wanted.endswith(".safetensors"):
        print("Refusing non-safetensors file (pickles can execute code).")
        return 1

    lora_id = args.id or _slug(Path(wanted).stem)
    if registry.is_overlay_owned(lora_id):
        print(f"Refusing to replace overlay-owned LoRA: {lora_id}")
        return 1
    target = config.MODELS_DIR / "loras" / f"{lora_id}.safetensors"
    if registry.is_overlay_file(target):
        print(f"Refusing to overwrite overlay-owned LoRA file: {target.name}")
        return 1
    target.parent.mkdir(parents=True, exist_ok=True)

    print(f"Repo      {repo} @ {revision[:12]}")
    print(f"File      {wanted} ({match['mb']} MB)")
    print(f"Licence   {licence}")
    print(f"Install   {target}")
    if not args.yes:
        reply = input("Proceed? [y/N] ").strip().lower()
        if reply not in {"y", "yes"}:
            print("Aborted.")
            return 1

    url = f"https://huggingface.co/{repo}/resolve/{revision or 'main'}/{wanted}"
    print("Downloading…")
    with (
        httpx.Client(timeout=None, headers=_headers(), follow_redirects=True) as client,
        client.stream("GET", url) as response,
    ):
        if response.status_code >= 400:
            print(f"Download failed: {response.status_code}")
            return 1
        written = 0
        with target.open("wb") as handle:
            for chunk in response.iter_bytes(1024 * 1024):
                handle.write(chunk)
                written += len(chunk)
                print(f"\r  {written / 1048576:8.1f} MB", end="", flush=True)
    print()

    fmt = detect_format(target)
    digest = sha256_file(target)
    print(f"Format    {fmt}")
    print(f"sha256    {digest[:16]}…")
    if fmt == "diffusers":
        print("WARNING: diffusers-style keys. ComfyUI may ignore this file; convert it "
              "(e.g. `python -m python_coreml_stable_diffusion` or kohya tooling) first.")
    elif fmt == "unknown":
        print("WARNING: could not recognise the key layout; test it before relying on it.")

    entry = LoraEntry(
        id=lora_id,
        repo=repo,
        file=target.name,
        profiles=[p.strip() for p in args.profiles.split(",") if p.strip()],
        kind=args.kind,
        triggers=[t.strip() for t in (args.triggers or "").split(",") if t.strip()],
        tags=[t.strip() for t in (args.tags or "").split(",") if t.strip()],
        weight_default=args.weight,
        weight_range=[args.min_weight, args.max_weight],
        needs_clip=bool(args.needs_clip),
        append_triggers=bool(args.append_triggers),
        licence=licence,
        revision=revision,
        sha256=digest,
        format=fmt,
        builtin=False,
        enabled=True,
        notes=args.notes or "",
        path=target,
    )
    if not registry.set_mutable(entry):
        print(f"Refusing to replace overlay-owned LoRA: {lora_id}")
        return 1
    save_registry(registry)
    print(f"\nAdded '{lora_id}' for {entry.profiles}. Restart or reload Kiyora to pick it up.")
    return 0


def cmd_add_local(args) -> int:
    """Register a LoRA you produced yourself (training run, merge, tweak)."""
    import shutil

    source = Path(args.path).expanduser().resolve()
    if not source.is_file():
        print(f"Not found: {source}")
        return 1
    if source.suffix.lower() != ".safetensors":
        print("Refusing non-safetensors file (pickles can execute code).")
        return 1

    lora_id = args.id or _slug(source.stem)
    registry = LoraRegistry()
    registry.load()
    if not registry.writable:
        print(f"LoRA registry is overlay-owned and read-only: {registry.path.resolve()}")
        return 1
    if registry.is_overlay_owned(lora_id):
        print(f"Refusing to replace overlay-owned LoRA: {lora_id}")
        return 1
    target = (config.MODELS_DIR / "loras" / f"{lora_id}.safetensors").resolve()
    if registry.is_overlay_file(target):
        print(f"Refusing to overwrite overlay-owned LoRA file: {target.name}")
        return 1
    target.parent.mkdir(parents=True, exist_ok=True)
    if source != target:
        shutil.copy2(source, target)

    fmt = detect_format(target)
    digest = sha256_file(target)
    entry = LoraEntry(
        id=lora_id,
        repo="local",
        file=target.name,
        profiles=[p.strip() for p in args.profiles.split(",") if p.strip()],
        kind=args.kind,
        triggers=[t.strip() for t in (args.triggers or "").split(",") if t.strip()],
        tags=[t.strip() for t in (args.tags or "").split(",") if t.strip()],
        weight_default=args.weight,
        weight_range=[args.min_weight, args.max_weight],
        needs_clip=bool(args.needs_clip),
        append_triggers=bool(args.append_triggers),
        licence="local",
        revision="",
        sha256=digest,
        format=fmt,
        builtin=False,
        enabled=True,
        notes=args.notes or "",
        path=target,
    )
    if not registry.set_mutable(entry):
        print(f"Refusing to replace overlay-owned LoRA: {lora_id}")
        return 1
    save_registry(registry)
    print(f"Registered '{lora_id}' ({fmt}, {target.stat().st_size / 1048576:.0f} MB) "
          f"for {args.profiles}")
    if fmt != "kohya" and fmt != "comfy":
        print(f"WARNING: key format '{fmt}' may be ignored by ComfyUI.")
    return 0


def convert_diffusers_to_comfy(src: Path, dst: Path) -> dict:
    """Rewrite diffusers-style LoRA keys into the layout ComfyUI loads.

    diffusers:  transformer.blocks.0.attn.to_k.lora.down.weight
    comfyui:    diffusion_model.blocks.0.attn.to_k.lora_down.weight

    Works at the container level: safetensors is a JSON header plus a raw data
    block, so renaming keys never touches the tensor bytes. That keeps bfloat16
    (and any other dtype numpy cannot decode) bit-exact.
    """
    raw = src.read_bytes()
    if len(raw) < 9:
        raise ValueError("not a safetensors file")
    header_len = struct.unpack("<Q", raw[:8])[0]
    if header_len <= 0 or 8 + header_len > len(raw):
        raise ValueError("corrupt safetensors header")
    header = json.loads(raw[8:8 + header_len])
    payload = raw[8 + header_len:]

    renamed = 0
    skipped: list[str] = []
    new_header: dict[str, Any] = {}
    for key, value in header.items():
        if key == "__metadata__":
            new_header[key] = value
            continue
        new = key
        for old_suffix, new_suffix in (
            (".lora.down.weight", ".lora_down.weight"),
            (".lora.up.weight", ".lora_up.weight"),
            (".lora_A.default.weight", ".lora_down.weight"),
            (".lora_B.default.weight", ".lora_up.weight"),
            (".lora_A.weight", ".lora_down.weight"),
            (".lora_B.weight", ".lora_up.weight"),
        ):
            if new.endswith(old_suffix):
                new = new[: -len(old_suffix)] + new_suffix
                break
        else:
            skipped.append(key)
            continue
        if new.startswith("transformer."):
            new = "diffusion_model." + new[len("transformer."):]
        elif not new.startswith("diffusion_model."):
            new = "diffusion_model." + new
        if new != key:
            renamed += 1
        new_header[new] = value

    if not new_header or all(k == "__metadata__" for k in new_header):
        raise ValueError("no convertible LoRA keys found")

    body = json.dumps(new_header, separators=(",", ":")).encode()
    body += b" " * ((8 - len(body) % 8) % 8)   # keep tensor data 8-byte aligned
    dst.parent.mkdir(parents=True, exist_ok=True)
    with dst.open("wb") as fh:
        fh.write(struct.pack("<Q", len(body)))
        fh.write(body)
        fh.write(payload)
    return {"tensors": len(new_header) - (1 if "__metadata__" in new_header else 0),
            "renamed": renamed, "skipped": skipped[:5], "skipped_count": len(skipped)}


def cmd_convert(args) -> int:
    source = Path(args.path).expanduser().resolve()
    if not source.is_file():
        print(f"Not found: {source}")
        return 1
    target = Path(args.out).expanduser().resolve() if args.out else \
        source.with_name(source.stem + "-comfy.safetensors")
    if target == source and not args.in_place:
        print("Refusing to overwrite the source without --in-place")
        return 1
    info = convert_diffusers_to_comfy(source, target)
    print(f"wrote {target}")
    print(f"  tensors: {info['tensors']}  renamed: {info['renamed']}")
    if info["skipped_count"]:
        print(f"  skipped {info['skipped_count']} unrecognised keys, e.g. {info['skipped']}")
    print(f"  detected format of result: {detect_format(target)}")
    return 0


def cmd_list(args) -> int:
    registry = LoraRegistry()
    registry.load()
    if not registry.entries:
        print("Catalogue is empty.")
        return 0
    print(f"\n{'id':30} {'kind':8} {'lic':22} {'fmt':10} {'installed':9} profiles")
    print("-" * 120)
    for entry in sorted(registry.entries.values(), key=lambda e: e.id):
        print(f"{entry.id[:30]:30} {entry.kind:8} {entry.licence[:22]:22} "
              f"{entry.format[:10]:10} {entry.installed()!s:9} {','.join(entry.profiles)}")
    return 0


def cmd_verify(args) -> int:
    registry = LoraRegistry()
    registry.load()
    problems = 0
    for entry in sorted(registry.entries.values(), key=lambda e: e.id):
        if not entry.enabled:
            status = "disabled"
        elif entry.builtin:
            status = "builtin" if entry.installed() else "MISSING"
        elif not entry.installed():
            status = "MISSING"
        elif entry.sha256 and sha256_file(entry.path) != entry.sha256:
            status = "HASH MISMATCH"
        elif entry.format == "diffusers":
            status = "diffusers-format"
        else:
            status = "ok"
        if status not in {"ok", "builtin", "disabled"}:
            problems += 1
        print(f"{entry.id:32} {status}")
    print(f"\n{problems} problem(s).")
    return 0 if problems == 0 else 1


def cmd_remove(args) -> int:
    registry = LoraRegistry()
    registry.load()
    if not registry.writable:
        print(f"LoRA registry is overlay-owned and read-only: {registry.path.resolve()}")
        return 1
    entry = registry.get(args.id)
    if not entry:
        print(f"No such LoRA: {args.id}")
        return 1
    if entry.builtin:
        print("Built-in speed LoRAs are wired into workflows and cannot be removed.")
        return 1
    if registry.is_overlay_owned(entry.id):
        print("Overlay-owned LoRAs are read-only.")
        return 1
    if registry.is_overlay_file(entry.path):
        print("LoRAs that reference an overlay-owned file are read-only.")
        return 1
    if not registry.can_remove_mutable(entry.id):
        print("Only the selected mutable LoRA registry can remove this entry.")
        return 1
    if not args.yes:
        reply = input(f"Delete '{entry.id}' and its file? [y/N] ").strip().lower()
        if reply not in {"y", "yes"}:
            print("Aborted.")
            return 1
    if entry.path and entry.path.exists():
        entry.path.unlink()
    if not registry.remove_mutable(entry.id):
        print("Only the selected mutable LoRA registry can remove this entry.")
        return 1
    save_registry(registry)
    print(f"Removed {entry.id}.")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="kiyora lora", description="LoRA catalogue management")
    sub = parser.add_subparsers(dest="command", required=True)

    p = sub.add_parser("search", help="search HF for adapters matching a base model")
    p.add_argument("query", nargs="?", default="")
    p.add_argument("--base", choices=sorted(BASES), default="sdxl")
    p.add_argument("--limit", type=int, default=12)
    p.add_argument("--any-license", action="store_true")
    p.set_defaults(func=cmd_search)

    p = sub.add_parser("add", help="download and pin a LoRA")
    p.add_argument("repo")
    p.add_argument("--file", help="path inside the repo (default: first safetensors)")
    p.add_argument("--profiles", required=True, help="comma-separated profile ids")
    p.add_argument("--id", help="catalogue id (default: derived from filename)")
    p.add_argument("--kind", default="style", choices=["style", "detail", "speed", "control"])
    p.add_argument("--tags", default="", help="comma-separated tags for auto-selection")
    p.add_argument("--triggers", default="", help="comma-separated trigger words")
    p.add_argument("--weight", type=float, default=0.8)
    p.add_argument("--min-weight", type=float, default=0.0)
    p.add_argument("--max-weight", type=float, default=1.0)
    p.add_argument("--needs-clip", action="store_true", help="LoRA also modifies the text encoder")
    p.add_argument("--append-triggers", action="store_true",
                   help="append trigger words to the prompt when applied")
    p.add_argument("--notes", default="")
    p.add_argument("--any-license", action="store_true")
    p.add_argument("--yes", action="store_true")
    p.set_defaults(func=cmd_add)

    p = sub.add_parser("add-local", help="register a LoRA you trained or tuned yourself")
    p.add_argument("path", help="path to a .safetensors file")
    p.add_argument("--profiles", required=True, help="comma-separated profile ids")
    p.add_argument("--id", help="catalogue id (default: derived from filename)")
    p.add_argument("--kind", default="style", choices=["style", "detail", "speed", "control"])
    p.add_argument("--tags", default="")
    p.add_argument("--triggers", default="")
    p.add_argument("--weight", type=float, default=0.8)
    p.add_argument("--min-weight", type=float, default=0.0)
    p.add_argument("--max-weight", type=float, default=1.0)
    p.add_argument("--needs-clip", action="store_true")
    p.add_argument("--append-triggers", action="store_true")
    p.add_argument("--notes", default="")
    p.set_defaults(func=cmd_add_local)

    sub.add_parser("list", help="show the catalogue").set_defaults(func=cmd_list)
    sub.add_parser("verify", help="check files, hashes and formats").set_defaults(func=cmd_verify)

    p = sub.add_parser("convert", help="rewrite a diffusers-format LoRA for ComfyUI")
    p.add_argument("path")
    p.add_argument("--out")
    p.add_argument("--in-place", action="store_true")
    p.set_defaults(func=cmd_convert)

    p = sub.add_parser("remove", help="delete a LoRA and its file")
    p.add_argument("id")
    p.add_argument("--yes", action="store_true")
    p.set_defaults(func=cmd_remove)

    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
