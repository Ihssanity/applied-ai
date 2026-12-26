"""Start the protected example image with a throwaway token and check the door is shut.

Usage: python smoke_protected.py IMAGE. Uses the fake provider and no real credential. Publishes
to a free port on 127.0.0.1 only and removes nothing but the container it started.
"""

from __future__ import annotations

import json
import secrets
import subprocess
import sys
import time
import urllib.error
import urllib.request
from typing import Any

QUESTION = b'{"question": "How long is a standard loan?"}'


def docker(*args: str, check: bool = True) -> subprocess.CompletedProcess[str]:
    return subprocess.run(["docker", *args], capture_output=True, text=True, check=check)


def fetch(url: str, token: str | None = None, body: bytes | None = None) -> tuple[int, Any]:
    headers = {"content-type": "application/json"}
    if token is not None:
        headers["authorization"] = f"Bearer {token}"
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        with opener.open(urllib.request.Request(url, body, headers), timeout=10) as reply:
            return reply.status, json.load(reply)
    except urllib.error.HTTPError as error:
        return error.code, json.load(error)


def main(image: str) -> None:
    refused = docker("run", "--rm", image, check=False)
    assert refused.returncode == 2 and "QA_TOKEN" in refused.stderr, "it started without a token"
    token = secrets.token_urlsafe(32)
    container = docker(
        "run", "--detach", "--env", f"QA_TOKEN={token}", "--publish", "127.0.0.1:0:8000", image
    ).stdout.strip()
    try:
        base = "http://" + docker("port", container, "8000/tcp").stdout.splitlines()[0]
        for _ in range(100):
            try:
                status, health = fetch(f"{base}/health")
                break
            except OSError:
                time.sleep(0.1)
        assert status == 200 and health["status"] == "ok" and health["version"], health
        print(f"health: {health}")
        for label, given in (("missing", None), ("wrong", "wrong-token-0123456789")):
            status, body = fetch(f"{base}/invoke", given, QUESTION)
            assert (status, body["error"]) == (401, "unauthorized"), (status, body)
            print(f"{label} token: {status}")
        status, body = fetch(f"{base}/invoke", token, QUESTION)
        assert (status, body["output"]) == (200, {"answer": "This is the offline fake provider."})
        print(f"valid token: {status} {body['output']}")
        logs = docker("logs", container)
        everything = logs.stdout + logs.stderr
        # One run means the handler, and so the model, was called for the valid request only.
        assert everything.count("run finished") == 1, everything
        assert token not in everything, "the token reached the logs"
        print("handler calls: 1; token in logs: no")
    finally:
        docker("rm", "--force", container)


if __name__ == "__main__":
    main(sys.argv[1])
