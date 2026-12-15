"""The image size gate counts uncompressed data and checks layer integrity."""

import gzip
import hashlib
import io
import json
import subprocess
import sys
import tarfile
from pathlib import Path

import pytest

MEASURE = Path(__file__).resolve().parents[1] / "scripts" / "lr06-image-size.py"


@pytest.mark.parametrize("valid", [True, False], ids=["compressed-and-raw", "bad-diff-id"])
def test_layer_size_is_uncompressed_and_checked(tmp_path: Path, valid: bool) -> None:
    raw, compressed = b"raw layer data" * 50, b"compressed layer data" * 60
    cfg = {
        "rootfs": {
            "diff_ids": [
                "sha256:" + hashlib.sha256(raw).hexdigest(),
                "sha256:" + hashlib.sha256(compressed if valid else b"wrong").hexdigest(),
            ]
        }
    }
    manifest = [{"Config": "image.json", "Layers": ["raw.tar", "compressed.tar.gz"]}]
    entries = {
        "manifest.json": json.dumps(manifest).encode(),
        "image.json": json.dumps(cfg).encode(),
        "raw.tar": raw,
        "compressed.tar.gz": gzip.compress(compressed),
    }
    bundle = tmp_path / "image.tar"
    with tarfile.open(bundle, "w") as archive:
        for name, content in entries.items():
            entry = tarfile.TarInfo(name)
            entry.size = len(content)
            archive.addfile(entry, io.BytesIO(content))
    result = subprocess.run(
        [sys.executable, str(MEASURE), str(bundle)], capture_output=True, text=True, check=False
    )
    if valid:
        assert result.returncode == 0
        assert int(result.stdout) == len(raw) + len(compressed)
    else:
        assert result.returncode == 1
        assert "digest mismatch" in result.stderr
