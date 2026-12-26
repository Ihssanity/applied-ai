"""One HTTPS request, for the adapters that call a service. No retries and no redirects."""

from __future__ import annotations

import http.client
import time
import urllib.error
import urllib.request
from collections.abc import Callable, Mapping

# (method, url, headers, body, timeout_s) -> (status, lower-cased headers, body).
# Raises TimeoutError, or OSError when no response arrived.
type Transport = Callable[
    [str, str, Mapping[str, str], bytes | None, float], tuple[int, Mapping[str, str], bytes]
]

_MAX_RESPONSE_BYTES = 8 * 1024 * 1024


class _NoRedirects(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args: object) -> None:
        return None  # following one would send the credentials to another address


def send(
    method: str, url: str, headers: Mapping[str, str], body: bytes | None, timeout_s: float
) -> tuple[int, Mapping[str, str], bytes]:
    deadline = time.monotonic() + timeout_s
    request = urllib.request.Request(url, data=body, headers=dict(headers), method=method)
    opener = urllib.request.build_opener(_NoRedirects)
    try:
        try:
            response = opener.open(request, timeout=timeout_s)
        except urllib.error.HTTPError as error:
            response = error  # a status outside 2xx is still a response
        with response:
            content = bytearray()
            while chunk := response.read1(65536):
                content += chunk
                if time.monotonic() > deadline:  # the socket timeout bounds one read only
                    raise TimeoutError
                if len(content) > _MAX_RESPONSE_BYTES:
                    raise OSError("response too large")
            found = {name.lower(): value for name, value in response.headers.items()}
            return response.status, found, bytes(content)
    except TimeoutError:
        raise TimeoutError("the request timed out") from None
    except urllib.error.URLError as error:
        if isinstance(error.reason, TimeoutError):
            raise TimeoutError("the request timed out") from None
        raise OSError("no response") from None
    except http.client.HTTPException:
        raise OSError("no response") from None
