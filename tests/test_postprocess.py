from __future__ import annotations

from PIL import Image

from app import postprocess


def _noisy_png(path):
    image = Image.new("RGB", (64, 64))
    pixels = image.load()
    for x in range(64):
        for y in range(64):
            value = 128 if (x + y) % 2 else 130
            pixels[x, y] = (value, value, value)
    image.save(path)
    return path


def test_denoise_preserves_size_and_mode(tmp_path):
    src = _noisy_png(tmp_path / "in.png")
    dst = tmp_path / "out.png"
    result = postprocess.denoise(src, dst, strength=5)
    assert dst.exists()
    with Image.open(dst) as image:
        assert image.size == (64, 64)
        assert image.mode == "RGB"
    assert result["strength"] == 5


def test_denoise_clamps_strength(tmp_path):
    src = _noisy_png(tmp_path / "in.png")
    result = postprocess.denoise(src, tmp_path / "out.png", strength=999)
    assert result["strength"] == 15
    result = postprocess.denoise(src, tmp_path / "out2.png", strength=-4)
    assert result["strength"] == 0
