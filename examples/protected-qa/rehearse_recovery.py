"""Rehearse rollback and cleanup against a stand-in for Render. Nothing is sent anywhere.

    python rehearse_recovery.py NEW_FOLDER

Writes one record per scenario into NEW_FOLDER. Every record says "simulated" and none is
verified. It uses the SDK's internal recovery module: this is a rehearsal, not an API.
"""

from __future__ import annotations

import json
import sys
from collections.abc import Mapping
from pathlib import Path

from kernvix.deployment import _recovery
from kernvix.errors import DeploymentError

SERVICE, NAME, REPO = "srv-rehearsal", "rehearsal-qa", "https://github.com/example/rehearsal"
URL = "https://rehearsal-qa.onrender.com"
GOOD, BAD = "a" * 40, "b" * 40  # the earlier commit, and the one to get away from


class StandInRender:
    """Just enough of the documented API for one service."""

    def __init__(self, *, served: str = GOOD, delete_status: int = 204) -> None:
        self.served = served  # what /health reports after a rollback
        self.delete_status = delete_status
        self.current = BAD
        self.deleted = False

    def __call__(
        self,
        method: str,
        url: str,
        headers: Mapping[str, str],
        body: bytes | None,
        timeout_s: float,
    ) -> tuple[int, Mapping[str, str], bytes]:
        status, answer = self._answer(method, url)
        print(f"  stand-in: {method} {url} -> {status or 'no answer'}", file=sys.stderr)
        if status == 0:
            raise OSError("no response")
        return status, {}, json.dumps(answer).encode()

    def _answer(self, method: str, url: str) -> tuple[int, object]:
        if url == f"{URL}/health":
            return 200, {"status": "ok", "version": self.current}
        if url == f"{URL}/invoke":
            return 401, {"error": "unauthorized"}
        if method == "DELETE":
            self.deleted = self.delete_status == 204
            return self.delete_status, {}
        if url.endswith("/rollback"):
            self.current = self.served
            return 201, {"id": "dep-rolledback"}
        if "/deploys/" in url:
            deploy = url.rsplit("/", 1)[1]
            status = "deactivated" if deploy == "dep-earlier" else "live"
            return 200, {"id": deploy, "status": status, "commit": {"id": GOOD}}
        if self.deleted:
            return 404, {}
        return 200, {
            "id": SERVICE,
            "name": NAME,
            "repo": REPO,
            "type": "web_service",
            "suspended": "not_suspended",
            "autoDeploy": "no",
            "serviceDetails": {"plan": "free", "url": URL},
        }


def main(folder: Path) -> None:
    folder.mkdir()  # must be new: nothing is ever overwritten
    back = _recovery.plan_rollback(SERVICE, REPO, "dep-earlier", GOOD)
    gone = _recovery.plan_down(SERVICE, NAME, REPO)
    records = {}
    for label, stand_in in (
        ("rollback", StandInRender()),
        ("rollback-wrong-version", StandInRender(served="c" * 40)),
    ):
        print(label, file=sys.stderr)
        records[label] = _recovery.rollback(
            back,
            api_key="stand-in",
            no_payment_method=True,
            transport=stand_in,
            wait_s=1,
            poll_s=0.1,
            sleep=lambda _: None,
        )
    for label, stand_in in (
        ("down", StandInRender()),
        ("down-no-answer", StandInRender(delete_status=0)),
    ):
        print(label, file=sys.stderr)
        records[label] = _recovery.down(
            gone, api_key="stand-in", confirm=SERVICE, transport=stand_in
        )
    print("down-without-confirmation", file=sys.stderr)
    try:
        _recovery.down(gone, api_key="stand-in", confirm=None, transport=StandInRender())
    except DeploymentError as error:
        print(f"down-without-confirmation: refused: {error}")
    for label, record in records.items():
        body = json.dumps(record.to_dict(), indent=2)
        (folder / f"{label}.json").write_text(body + "\n", encoding="utf-8")
        print(f"{label}: {record.mode} {record.outcome}, verified={record.verified}")


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit("usage: python rehearse_recovery.py NEW_FOLDER")
    main(Path(sys.argv[1]))
