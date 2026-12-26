# Procurement example

The offline starter uses two fictional intake requests. It checks for a missing quote when the request requires one. Follow the [SDK quickstart](../../sdk/README.md) to run it.

`demo.py` holds the rule as a plain function. `service.py` wraps the same function in an SDK `App`, so it can also be called from this folder, served over HTTP or run in a container:

```console
python -m pip install "../../sdk[serve]"   # Kernvix is not published yet
python demo.py
kernvix run service:app --input requests/missing-quote.json
kernvix run service:app --input requests/with-quote.json
```

See [Running a handler](../../sdk/README.md#running-a-handler) for serving and the Docker build.
