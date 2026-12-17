from __future__ import annotations

import json
import struct

import pytest

from app.lora_cli import convert_diffusers_to_comfy


def _write_safetensors(path, keys, payload=b"\x00" * 64):
    header, offset = {}, 0
    for key in keys:
        header[key] = {"dtype": "BF16", "shape": [8], "data_offsets": [offset, offset + 8]}
        offset += 8
    header["__metadata__"] = {"format": "pt"}
    body = json.dumps(header).encode()
    body += b" " * ((8 - len(body) % 8) % 8)
    with open(path, "wb") as fh:
        fh.write(struct.pack("<Q", len(body)))
        fh.write(body)
        fh.write(payload)
    return path


def _read_keys(path):
    with open(path, "rb") as fh:
        raw = fh.read()
    n = struct.unpack("<Q", raw[:8])[0]
    hdr = json.loads(raw[8:8 + n])
    return [k for k in hdr if k != "__metadata__"], raw, n


def test_converts_diffusers_keys(tmp_path):
    src = _write_safetensors(tmp_path / "in.safetensors", [
        "transformer.transformer_blocks.0.attn.to_k.lora.down.weight",
        "transformer.transformer_blocks.0.attn.to_k.lora.up.weight",
    ])
    dst = tmp_path / "out.safetensors"
    info = convert_diffusers_to_comfy(src, dst)
    keys, raw, n = _read_keys(dst)
    assert keys == [
        "diffusion_model.transformer_blocks.0.attn.to_k.lora_down.weight",
        "diffusion_model.transformer_blocks.0.attn.to_k.lora_up.weight",
    ]
    assert info["renamed"] == 2
    # tensor bytes preserved verbatim
    with open(src, "rb") as fh:
        source_raw = fh.read()
    source_n = struct.unpack("<Q", source_raw[:8])[0]
    assert raw[8 + n:] == source_raw[8 + source_n:]
    assert (8 + n) % 8 == 0


def test_peft_default_suffix(tmp_path):
    src = _write_safetensors(tmp_path / "in.safetensors", [
        "transformer_blocks.0.attn.to_q.lora_A.default.weight",
        "transformer_blocks.0.attn.to_q.lora_B.default.weight",
    ])
    dst = tmp_path / "out.safetensors"
    convert_diffusers_to_comfy(src, dst)
    keys, _, _ = _read_keys(dst)
    assert keys == [
        "diffusion_model.transformer_blocks.0.attn.to_q.lora_down.weight",
        "diffusion_model.transformer_blocks.0.attn.to_q.lora_up.weight",
    ]


def test_rejects_unrecognised_file(tmp_path):
    src = _write_safetensors(tmp_path / "in.safetensors", ["something.else.weight"])
    with pytest.raises(ValueError):
        convert_diffusers_to_comfy(src, tmp_path / "out.safetensors")
