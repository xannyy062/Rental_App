"""Exercise the release state machine without Docker, networking, or SSH."""

import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "staging-release.sh"
RUN_URL = "https://github.com/xannyy062/Rental_App/actions/runs/1"
IMAGE = "ghcr.io/xannyy062/rental-app"
DOCKER_MOCK = """
import os
import sys
from pathlib import Path
args = sys.argv[1:]
if args[0] == "image" and "--format" in args:
    tag = args[2].rsplit(":", 1)[1]
    print(f"{os.environ['MOCK_IMAGE']}@sha256:" + tag[4] * 64)
elif args[0] == "compose" and args[-2:] == ["--format", "json"]:
    print('{"services":{"api":{"ports":[{"target":8080,"host_ip":"127.0.0.1","published":"8181"}]}}}')
elif args[0] == "compose" and "upgrade" in args:
    with Path("migration-calls").open("a") as log:
        log.write("migrate\\n")
elif args[0] == "compose" and "--no-build" in args:
    Path("running").write_text(os.environ["RENTAL_IMAGE"].split(":")[-1][0])
elif args[0] == "compose" and args[-4:] == ["--status", "running", "-q", "worker"]:
    print("worker-id")
"""
CURL_MOCK = """
import json
import os
import sys
from pathlib import Path
url = sys.argv[-1]
assert url in {"http://127.0.0.1:8181/health", "http://127.0.0.1:8181/version"}
r = Path("running")
if not r.exists():
    sys.exit(22)
if url.endswith("/health"):
    print('{"status":"ok"}')
else:
    char = r.read_text()
    version = "bad-version" if os.environ.get("BREAK_SMOKE") == char else "sha-" + char * 40
    print(json.dumps({"version": version, "environment": "production"}))
"""


@pytest.mark.skipif(
    sys.platform != "linux" or any(shutil.which(x) is None for x in ("bash", "flock", "python3")),
    reason="Linux shell tooling is required",
)
@pytest.mark.parametrize("with_previous", [False, True])
def test_release_recovers_last_good_then_rolls_back_previous(
    tmp_path: Path, with_previous: bool
) -> None:
    script = tmp_path / "scripts" / SCRIPT.name
    script.parent.mkdir()
    shutil.copyfile(SCRIPT, script)
    (tmp_path / ".env.staging").touch()
    for executable, body in (("docker", DOCKER_MOCK), ("curl", CURL_MOCK)):
        path = tmp_path / executable
        path.write_text(f"#!{sys.executable}\n{body}", encoding="utf-8")
        path.chmod(0o700)

    env = {**os.environ, "PATH": f"{tmp_path}:{os.environ['PATH']}", "MOCK_IMAGE": IMAGE}

    def release(mode: str, char: str = "", *, fail: bool = False):
        tag = f"sha-{char * 40}" if char else ""
        return subprocess.run(
            ["bash", str(script), mode, tag, "tester", RUN_URL],
            cwd=tmp_path,
            env={**env, "BREAK_SMOKE": char if fail else ""},
            capture_output=True,
            text=True,
            timeout=15,
            check=False,
        )

    if with_previous:
        assert release("deploy", "c").returncode == 0
    assert release("deploy", "a").returncode == 0
    failed = release("deploy", "b", fail=True)
    assert failed.returncode != 0
    assert "release_result=failure" in failed.stdout
    assert (tmp_path / "running").read_text() == "b"
    assert (tmp_path / ".staging-pending").exists()
    assert release("rollback").returncode == 0
    assert (tmp_path / "running").read_text() == "a"
    assert not (tmp_path / ".staging-pending").exists()
    assert release("deploy", "b").returncode == 0
    assert release("rollback").returncode == 0
    assert (tmp_path / "running").read_text() == "a"
    assert (tmp_path / "migration-calls").read_text().splitlines() == ["migrate"] * (
        4 if with_previous else 3
    )
    journal = [
        line.split("\t") for line in (tmp_path / ".staging-releases.tsv").read_text().splitlines()
    ]
    assert [row[5] for row in journal[-5:]] == [
        "success",
        "failure",
        "success",
        "success",
        "success",
    ]
    assert all(row[4] == "tester" and row[6] == RUN_URL for row in journal)
