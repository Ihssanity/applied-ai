# Library desk

A small `App` with no connection to procurement: an async handler that answers from the offline
fake provider. From this folder:

```console
python -m pip install "../../sdk[serve]"   # Kernvix is not published yet
kernvix run desk:app --input question.json
kernvix run desk:app --port 8000
```
