# Procurement example

The offline starter uses two fictional intake requests. It checks for a missing quote when the request requires one. Follow the [SDK quickstart](../../sdk/README.md) to run it.

`demo.py` holds the rule as a plain function. `service.py` wraps the same function in an SDK `App`, so it can also be called from this folder, served over HTTP or run in a container:

```console
python -m pip install "../../sdk[serve]"   # Kernvix is not published yet
python demo.py
kernvix run service:app --input requests/missing-quote.json
kernvix run service:app --input requests/with-quote.json
```

## Duplicate events

A caller that times out does not know whether the work happened, so a retry can repeat it.
`events.py` shows that with a simulated effect ("a notice was sent"):

```console
python events.py
```

It prints two notices without an inbox and one with it. The same file serves an App, where each
`--input` run is a new process and therefore remembers nothing:

```console
kernvix run events:app
```

Send `{"event_id": "evt-001", "request": {...}}` to `POST /invoke` twice: the second answer is the
same and no second notice is recorded.

| Delivery | Result |
|---|---|
| Same ID, same request | The stored result; no second effect |
| Same ID, another request | `EventConflict`, every time |
| Duplicate while the first is running | Waits for it, then gets its result |
| Failure before the effect | Nothing recorded as done; the same request can be retried |
| Failure during the effect | `OutcomeUncertain` from then on: a person checks, nothing repeats |

A request needs a text `request_id`, a true or false `quote_required` and a `quote` that is text
or null (it may be left out when no quote is required). Anything else is refused before the effect, and its event ID is not remembered.

The memory is one process's. A restart, a second instance or a sleeping free service forgets it,
so this is not exactly-once delivery. It also handles one event at a time and grows without limit.
See [Operate and recover](../../sdk/docs/operations.md).

See [Running a handler](../../sdk/README.md#running-a-handler) for serving and the Docker build.
