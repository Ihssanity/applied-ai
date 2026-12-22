"""Run a synthetic procurement intake example offline."""

from importlib.metadata import version


def main() -> None:
    requests = (
        ("REQ-001", True, "quote-001.pdf"),
        ("REQ-002", True, None),
    )
    print(f"Applied AI SDK {version('applied-ai')}")
    for request_id, quote_required, quote in requests:
        status = "Missing required quote" if quote_required and quote is None else "Ready for review"
        print(f"{request_id}: {status}")


if __name__ == "__main__":
    main()
