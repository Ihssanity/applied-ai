"""Start the procurement image, check health and both sample requests, then remove it.

Usage: python smoke_container.py IMAGE. Publishes to a free port on 127.0.0.1 only and removes
nothing but the container it started.
"""

from __future__ import annotations

import json
import subprocess
import sys
import time
import urllib.request
from pathlib import Path
from typing import Any

REQUESTS = Path(__file__).resolve().parents[2] / "examples" / "procurement" / "requests"
EXPECTED = {
    "missing-quote": {"request_id": "REQ-002", "status": "Missing required quote"},
    "with-quote": {"request_id": "REQ-001", "status": "Ready for review"},
}


def docker(*args: str) -> str:
    done = subprocess.run(["docker", *args], capture_output=True, text=True, check=True)
    return (done.stdout + done.stderr).strip()


def fetch(url: str, body: bytes | None = None) -> Any:
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    headers = {"content-type": "application/json"}
    request = urllib.request.Request(url, data=body, headers=headers)
    with opener.open(request, timeout=10) as response:
        return json.load(response)


def main(image: str) -> None:
    container = docker("run", "--detach", "--publish", "127.0.0.1:0:8000", image)
    try:
        published = docker("port", container, "8000/tcp").splitlines()[0]
        assert published.startswith("127.0.0.1:"), published
        base = f"http://{published}"
        for _ in range(100):
            try:
                health = fetch(f"{base}/health")
                break
            except OSError:
                time.sleep(0.1)
        else:
            raise AssertionError("the container never answered /health")
        assert health == {"status": "ok", "version": "0.1.0"}, health
        print("health:", json.dumps(health))
        for name, expected in EXPECTED.items():
            answer = fetch(f"{base}/invoke", (REQUESTS / f"{name}.json").read_bytes())
            assert answer["output"] == expected, answer
            print(f"{name}:", json.dumps(answer["output"]))
        user = docker("exec", container, "id", "-u")
        assert user != "0", "the container runs as root"
        print("user id:", user)
        logs = docker("logs", container)
        assert "outcome=ok" in logs and "REQ-00" not in logs, logs
    finally:
        docker("stop", container)
        docker("rm", container)


if __name__ == "__main__":
    main(sys.argv[1])
