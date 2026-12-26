"""Run a synthetic procurement intake example offline."""

from __future__ import annotations

from importlib.metadata import version


def handle(request: dict[str, object]) -> dict[str, object]:
    """Plain Python handler: flag a request that needs a quote and has none."""
    missing = request["quote_required"] and request["quote"] is None
    status = "Missing required quote" if missing else "Ready for review"
    return {"request_id": request["request_id"], "status": status}


def main() -> None:
    requests: tuple[dict[str, object], ...] = (
        {"request_id": "REQ-001", "quote_required": True, "quote": "quote-001.pdf"},
        {"request_id": "REQ-002", "quote_required": True, "quote": None},
    )
    print(f"Kernvix SDK {version('kernvix')}")
    for request in requests:
        response = handle(request)
        print(f"{response['request_id']}: {response['status']}")


if __name__ == "__main__":
    main()
