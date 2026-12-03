"""Fixed headers: the ``headers=`` of a client, a resource or an endpoint.

A client class's headers go on each client it creates. A resource's and an
endpoint's are added to each request the endpoint sends, under its ``Header()``
arguments, so they win over the client's. Each is checked once, when its class
or decorator is defined, by the same rules.
"""

from collections.abc import Mapping

from httpx2 import Headers

# Headers a fixed header can't be, lowercase, with the fix for each.
_CREDENTIALS_FIX = "pass credentials with auth="
_FORBIDDEN_HEADERS = {
    "user-agent": "use the user_agent= class argument",
    "authorization": _CREDENTIALS_FIX,
    "cookie": "it would replace the client's cookies, so pass them with cookies=",
    "proxy-authorization": _CREDENTIALS_FIX,
}


def check_headers(headers: Mapping[str, str]) -> Headers:
    """Return ``headers`` as ``Headers``, or raise ``ValueError`` for one.

    The message names the header but not its value, which may be a credential.
    """
    for name, value in headers.items():
        fix = _FORBIDDEN_HEADERS.get(name.lower())
        if fix is None and not (name.isascii() and value.isascii()):
            fix = "a header's name and value must be ASCII"
        if fix is not None:
            raise ValueError(f"headers= can't set {name!r}: {fix}.")
    return Headers(headers)


def merge_headers(under: Headers, over: Headers) -> Headers:
    """Return ``over`` merged over ``under``, name by name, whatever the case.

    Each name keeps the spelling of the one that sets it last.
    """
    merged = under.copy()
    merged.update(over)
    return merged
