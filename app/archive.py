from __future__ import annotations

import io
import zipfile
from pathlib import PurePath
from typing import Any

from . import config, naming

MAX_JOBS = 100


def build_outputs_zip(jobs: list[dict[str, Any]]) -> tuple[bytes, int]:
    """Zip every readable output of `jobs` under its download name.

    Returns the archive and the number of files written. Output files are
    already compressed, so entries are stored rather than deflated.
    """
    buffer = io.BytesIO()
    count = 0
    used: set[str] = set()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_STORED) as archive:
        for job in jobs:
            outputs = job.get("outputs") or []
            for index, relative in enumerate(outputs):
                path = (config.OUTPUT_DIR / relative).resolve()
                try:
                    path.relative_to(config.OUTPUT_DIR.resolve())
                except ValueError:
                    continue
                if not path.is_file():
                    continue
                name = naming.download_name(
                    job, relative, index=index, total=len(outputs)
                )
                if name in used:
                    stem = PurePath(name)
                    name = f"{stem.stem}_{count}{stem.suffix}"
                used.add(name)
                archive.write(path, name)
                count += 1
    return buffer.getvalue(), count
