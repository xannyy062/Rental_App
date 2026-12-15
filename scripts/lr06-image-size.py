"""Measure uncompressed Docker image layers independently of the daemon store."""

import gzip
import hashlib
import json
import sys
import tarfile
from pathlib import Path
from typing import BinaryIO


def measure_stream(source: BinaryIO) -> tuple[int, str]:
    digest = hashlib.sha256()
    size = 0
    while chunk := source.read(1024 * 1024):
        digest.update(chunk)
        size += len(chunk)
    return size, f"sha256:{digest.hexdigest()}"


def member(archive: tarfile.TarFile, name: str) -> BinaryIO:
    data = archive.extractfile(name)
    if data is None:
        raise ValueError(f"Image archive entry is not a file: {name}")
    return data


def layer_size(archive_path: Path) -> int:
    with tarfile.open(archive_path, "r:*") as archive:
        with member(archive, "manifest.json") as data:
            manifests = json.load(data)
        if len(manifests) != 1:
            raise ValueError("Expected an archive of exactly one Docker image")
        image = manifests[0]
        with member(archive, image["Config"]) as data:
            diff_ids = json.load(data)["rootfs"]["diff_ids"]
        total = 0
        for layer, expected in zip(image["Layers"], diff_ids, strict=True):
            with member(archive, layer) as raw:
                prefix = raw.read(4)
                raw.seek(0)
                if prefix.startswith(b"\x1f\x8b"):
                    with gzip.GzipFile(fileobj=raw) as uncompressed:
                        size, actual = measure_stream(uncompressed)
                else:
                    size, actual = measure_stream(raw)
                if actual != expected:
                    raise ValueError(f"Uncompressed Docker layer digest mismatch: {layer}")
                total += size
        return total


if __name__ == "__main__":
    if len(sys.argv) != 2:
        raise SystemExit("usage: lr06-image-size.py DOCKER_SAVE_ARCHIVE")
    try:
        print(layer_size(Path(sys.argv[1])))
    except (OSError, EOFError, ValueError, KeyError, tarfile.TarError) as error:
        raise SystemExit(str(error)) from error
