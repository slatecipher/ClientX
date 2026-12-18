# Client Configuration

Configure a client when you create it:

<!-- docs_src/configuration/creating.py -->
```python
from clientx import ClientX


class ExampleAPI(ClientX): ...


api = ExampleAPI("https://api.example.com", user_agent="my-app/1.0", timeout=5.0)
```

- **`base_url`:** the URL every endpoint's path is relative to. It's required unless the class sets one (see [Class defaults](#class-defaults)).
- **`user_agent`:** your app's product, such as `my-app/1.0`, sent first in the `User-Agent` (see [User-Agent](#user-agent)).
- **`raise_for_status`:** whether a 4xx or 5xx response raises `clientx.StatusError`. It's on by default (see [Errors for 4xx and 5xx responses](responses.md#errors-for-4xx-and-5xx-responses)).
- **Any other `httpx2.Client` option,** which works as httpx2 documents it, such as:
  - `timeout`, `headers`, `params`, `auth` (see [Authentication](#authentication)), `transport`, `proxy`, `follow_redirects`.

A `ClientX` is an `httpx2.Client`, so everything httpx2 documents for a client works here too. That includes changing `headers`, `params`, `auth` or `timeout` after creating a client: the change applies to every endpoint.

An `AsyncClientX` takes the same arguments (see [Async clients](async.md)).

### Clients side by side

Each client has its own connections, settings and credentials. Clients for production and staging, or one per account, work side by side.

A client has one base URL, so an API served from two hosts needs a client class for each. See [Several hosts or regions](patterns.md#several-hosts-or-regions).

### Printing a client

A client's `repr` shows its class, base URL and `User-Agent`:

```
ExampleAPI(base_url='https://api.example.com', user_agent='my-app/1.0 ClientX/<version>')
```

It leaves out secrets:
- A username and password in the base URL show as `[redacted]`.
- It names the class's `headers=` but leaves out their values.

## Class defaults

A client class can set its clients' base URL, and its own product in their `User-Agent`, as class arguments:

<!-- docs_src/configuration/class_defaults.py -->
```python
from clientx import ClientX


class ExampleAPI(ClientX, base_url="https://api.example.com", user_agent="example-api/1.0"): ...


api = ExampleAPI()  # https://api.example.com, User-Agent: example-api/1.0
staging = ExampleAPI("https://staging.example.com")
```

- A subclass keeps its parent's class arguments unless it sets its own.
- A `base_url` given when creating a client wins over the class's.
- A `user_agent` given when creating a client goes in front of the class's (see [User-Agent](#user-agent)).

### A missing or relative base URL

ClientX checks the base URL early, rather than at the first request:

- **No base URL,** in the class or when creating the client, raises `TypeError` as the client is created, as a missing argument does. Type checkers can't see whether a class sets one, so they don't catch this.
- **A base URL without a scheme and host,** such as `api.example.com`, raises an error. httpx2 would take it as a relative path and fail only on the first request.
  - In the class: `DefinitionError`, when the class is defined.
  - When creating a client: `ValueError`.

### Headers on every request

`headers=` on the class sets headers each client sends on every request, such as the API version an API asks for:

<!-- docs_src/configuration/class_headers.py -->
```python
from clientx import ClientX


class ExampleAPI(ClientX, base_url="https://api.example.com", headers={"X-API-Version": "2026-01-01"}): ...


api = ExampleAPI()  # sends X-API-Version: 2026-01-01 on every request
pinned = ExampleAPI(headers={"X-API-Version": "2025-06-01"})  # the caller's wins
```

Each of these wins over the ones before it, name by name, whatever the case of each name:

1. The class's `headers=`, then a subclass's.
2. `headers=` when creating the client.
3. A resource's or an endpoint's `headers=`, for that endpoint's requests (see [Headers](resources.md#headers)).
4. A [`Header()`](requests.md#headers) argument passed on a call. One that isn't passed, or is `None`, is left out, so the one before it is sent.

A class's `headers=` can't set these, which raise `DefinitionError` when the class is defined:

- **`User-Agent`:** use the class's `user_agent=` (see [User-Agent](#user-agent)).
- **`Authorization` and `Proxy-Authorization`:** credentials go in each client's `auth=` (see [Authentication](#authentication)).
- **`Cookie`,** which would replace the cookies httpx2 sends from the client's cookie jar: pass `cookies=` when creating the client.
- **A name or value that isn't ASCII.**

### The class arguments

A client class takes five class arguments:

- `base_url`, `user_agent` and `headers`, above.
- `error_model` (see [Error bodies](responses.md#error-bodies)).
- `retry` (see [Retries](#retries)).

Pass every other option when creating the client. Python rejects any other keyword in the class statement, a misspelling included:

```
TypeError: ExampleAPI.__init_subclass__() takes no keyword arguments
```

## Constructors of your own

To create clients your own way, such as one for each region an API serves, add a classmethod. `**options: Unpack[ClientXOptions]` passes on every other option a client takes, type-checked:

<!-- docs_src/configuration/constructors.py -->
```python
from typing import Literal, Self, Unpack

from clientx import ClientX, ClientXOptions

type Region = Literal["us", "eu", "ap"]

REGIONS: dict[Region, str] = {
    "us": "https://api.example.com",
    "eu": "https://api.eu.example.com",
    "ap": "https://api.ap.example.com",
}


class ExampleAPI(ClientX, base_url=REGIONS["us"]):
    @classmethod
    def for_region(cls, region: Region, **options: Unpack[ClientXOptions]) -> Self:
        return cls(REGIONS[region], **options)


api = ExampleAPI.for_region("eu", user_agent="my-app/1.0", timeout=5.0)
```

`ExampleAPI(url)` keeps working.

- For an `AsyncClientX`, use `AsyncClientXOptions`, whose transports and event hooks are async.
- Pick the base URL from a fixed set, as `REGIONS` does here, rather than building it from a string the caller passes. The client sends its credentials to that host.

## User-Agent

A client's `User-Agent` lists up to three products, most significant first, as [RFC 9110](https://www.rfc-editor.org/rfc/rfc9110#section-10.1.5) describes:

1. **The app's,** from `user_agent=` or a `User-Agent` in `headers=` when the client is created, such as `my-app/1.0 (me@example.com)`.
2. **The client class's,** from its `user_agent=` class argument, such as `example-client/0.1`.
3. **ClientX's own,** `ClientX/<version>`.

A product that isn't set is left out.

If you publish a client package, set its name and version as the class's `user_agent=`. The API can then tell which package sent a request, whatever your users pass. To send one exact `User-Agent` instead, set it on the client after creating it:

<!-- docs_src/configuration/user_agent.py -->
```python
from clientx import ClientX


class ExampleAPI(ClientX, base_url="https://api.example.com", user_agent="example-client/0.1"): ...


api = ExampleAPI(user_agent="my-app/1.0 (me@example.com)")
print(api.headers["User-Agent"])  # my-app/1.0 (me@example.com) example-client/0.1 ClientX/<version>

api.headers["User-Agent"] = "my-app/1.0"  # sent as it is
```

## Authentication

Give a client its credentials with `auth=` when you create it, and it applies them to every request. `auth=` is httpx2's option: see httpx2's [Authentication](https://pydantic.dev/docs/httpx2/advanced/authentication/) for the schemes it supports.

### Keys in headers

An API that reads its key from a header, such as `X-API-Key`, still takes it through `auth=`. Write an `httpx2.Auth` that sets the header:

<!-- docs_src/configuration/api_key_auth.py -->
```python
import os
from collections.abc import Generator

from clientx import Auth, ClientX, Request, Response


class ApiKeyAuth(Auth):
    def __init__(self, api_key: str) -> None:
        self.api_key = api_key

    def auth_flow(self, request: Request) -> Generator[Request, Response]:
        request.headers["X-API-Key"] = self.api_key
        yield request


class ExampleAPI(ClientX, base_url="https://api.example.com"): ...


if __name__ == "__main__":
    api = ExampleAPI(auth=ApiKeyAuth(os.environ["EXAMPLE_API_KEY"]))
```

Why `auth=`, rather than the header in `headers=` or an endpoint parameter:

- **It keeps the key out of your endpoints.** A parameter would make every caller pass the key. It would also reach the AI tools' schemas, where a model would fill it in.
- **It can change per request.** An `Auth` can refresh a token, sign each request, or send a request again after a 401. A fixed `headers=` value can't.

An API that reads its key from the query string works the same way, with the `Auth` adding a query parameter. httpx2 logs each request's full URL, query included, so prefer a header when the API takes either.

### Event hooks

httpx2 documents [event hooks](https://pydantic.dev/docs/httpx2/advanced/event-hooks/) for [logging](#logging-and-event-hooks), and for [monitoring and tracing](#metrics-and-tracing-by-endpoint). They're the wrong place for credentials, since a hook can't do what `auth=` does:

- **A request hook runs again for every redirect,** so it would put back an `Authorization` header that httpx2 dropped for another host.
- **It can't send a token request** through the client's flow.
- **It can't send a request again** after a 401.

### Libraries

For other schemes, httpx2's [Third Party Packages](https://pydantic.dev/docs/httpx2/community/third_party_packages/) page lists libraries that support them. Use a library's `Auth` class as `auth=`, not its client class.

## Retries

A busy server or a dropped connection can fail a request that would work a moment later. To retry those requests, give the client class `retry=Retry()`:

<!-- docs_src/configuration/retries.py -->
```python
from clientx import ClientX, Retry


class ExampleAPI(ClientX, base_url="https://api.example.com", retry=Retry()): ...


api = ExampleAPI()
```

`Retry()` retries a request up to 3 times when:

- **It couldn't connect.** The server never saw the request, so any method is retried.
  - Errors: `ConnectError`, `ConnectTimeout`.
- **The connection failed mid-request.** The server may already have acted on it, so only methods that are safe to repeat are retried. Repeating a `POST` could create an order twice.
  - Errors: `ReadError`, `ReadTimeout`, `WriteError`, `WriteTimeout`, `RemoteProtocolError`.
  - Methods: `GET`, `HEAD`, `PUT`, `DELETE`, `OPTIONS`, `TRACE`.
- **The server answered 413, 429 or 503 with a `Retry-After` header**, for those same methods.

`Retry` is modeled on urllib3's [`Retry`](https://urllib3.readthedocs.io/en/stable/reference/urllib3.util.html#urllib3.util.Retry) and keeps its option names. [`Retry`](reference.md#retry) in the reference lists them all. An `AsyncClientX` takes the same `retry=`.

### How long it waits

ClientX waits as long as `Retry-After` asks, up to 60 seconds (`retry_after_max`). Without the header, it backs off: no wait before the first retry, then 1, 2, 4... seconds, up to 120 (`backoff_factor` and `backoff_max`).

When the retries run out, you get what the last try got: a 503 raises `StatusError` as usual, and a connection error is raised.

For an API that sends its own wait header, such as `X-RateLimit-Reset`, subclass `Retry` and override [`get_wait`](reference.md#retry).

### Retrying more statuses

To retry statuses that come without `Retry-After`, such as 502 and 504, list them in `status_forcelist`:

<!-- docs_src/configuration/retry_statuses.py -->
```python
from clientx import ClientX, Retry


class ExampleAPI(ClientX, base_url="https://api.example.com", retry=Retry(status_forcelist={502, 503, 504})): ...


api = ExampleAPI()
```

### Retrying a `POST`

Retry a `POST` only when your API makes repeating it safe, such as with an idempotency key. Add it to `allowed_methods`:

<!-- docs_src/configuration/retry_post.py -->
```python
from clientx import ClientX, Retry


class ExampleAPI(
    ClientX, base_url="https://api.example.com", retry=Retry(allowed_methods={"GET", "PUT", "DELETE", "POST"})
): ...


api = ExampleAPI()
```

> [!NOTE]
> `allowed_methods` replaces the default list, so name every method you want retried.

### Limiting the total time

`timeout` applies to each try, not to the whole request: with `Retry-After: 60`, three retries can take three minutes. To cap a request's tries and waits together, set `max_duration` in seconds:

<!-- docs_src/configuration/retry_max_duration.py -->
```python
from clientx import ClientX, Retry


class ExampleAPI(ClientX, base_url="https://api.example.com", retry=Retry(max_duration=30)): ...


api = ExampleAPI(timeout=10.0)
```

ClientX then makes no retry whose wait would end past 30 seconds. A try that's running isn't cut short, so a request can run over by one `timeout`.

> [!NOTE]
> A retry resends the request as `auth=` signed it. If a signature is valid for only a few seconds, set `max_duration` under that window, or turn retries off for those endpoints.

### Changing the policy for one client

Pass `retry=` when creating a client to replace its class's policy, or `retry=False` to turn retries off:

<!-- docs_src/configuration/retry_per_client.py -->
```python
from clientx import ClientX, Retry


class ExampleAPI(ClientX, base_url="https://api.example.com", retry=Retry()): ...


patient = ExampleAPI(retry=Retry(total=10))
no_retries = ExampleAPI(retry=False)
```

### Retries by endpoint

An endpoint can set its own `retry=`, in place of the client's: a `Retry`, or `False` for a request that mustn't be sent twice, such as a payment:

<!-- docs_src/configuration/endpoint_retry.py -->
```python
from typing import Annotated

from clientx import ClientX, Json, Retry, method
from pydantic import BaseModel


class Payment(BaseModel):
    id: str
    amount: int


class PaymentsAPI(ClientX, base_url="https://api.example.com"):
    @method.get("/payments", retry=Retry(total=5, status_forcelist={502, 503, 504}))
    def list_payments(self) -> list[Payment]: ...

    @method.post("/payments", retry=False)
    def create_payment(self, amount: Annotated[int, Json()]) -> Payment: ...


api = PaymentsAPI()
```

`create_payment` is never retried, not even after a failed connection. `list_payments` is retried, though `PaymentsAPI` has no policy of its own.

An endpoint's `retry=` wins over the client's: `PaymentsAPI(retry=False)` changes only the endpoints without one.

> [!TIP]
> In a client library, your users can't change an endpoint's `retry=`. Use it for what must hold whatever they choose, such as `False` on a payment, and put the rest on the class, where they can replace it.

### What isn't retried

- **A body that can't be sent twice**: one that streams, from a generator or a file, and a multipart body (`files=`). Bytes, JSON and form bodies are sent again.
- **A 401**, so an `auth=` that refreshes its token on a 401 still works.
- **A connection that drops while the body is read**, after the status and headers arrived: httpx2 reads the body after the retry transport returns.

### Seeing retries

Each retry is logged at `INFO` on the `clientx` logger (see [Logging and event hooks](#logging-and-event-hooks)). Event hooks run once per call, not once per try. To follow each try in code, set httpx2's `trace` extension in a request hook: ClientX calls it with the event `"clientx.retry"` (see [`Retry`](reference.md#retry)).

Retries work with httpx2's transport options, such as `verify`, `proxy` and `mounts`, and with a `transport=` of your own. To place retries elsewhere among your transports, such as under a cache, see [`RetryTransport`](reference.md#retry).

## Closing a client

Close a client when you're done with it, to release its connections:

<!-- docs_src/configuration/closing.py -->
```python
from clientx import ClientX


class ExampleAPI(ClientX, base_url="https://api.example.com"): ...


# A script: the block closes the client, even after an exception.
with ExampleAPI() as api:
    print(api.base_url)

# A long-lived client, such as a web app's: create it once, close it at shutdown.
shared = ExampleAPI()
shared.close()
```

- **A script or a batch of calls:** use a `with` block. It closes the client when the block ends, even after an exception.
- **A long-lived client,** such as a web app's or a worker's: create it once and reuse it, so its connections are pooled. Close it at shutdown. A client per request would open new connections each time.
- **An `AsyncClientX`:** use `async with`, or `await client.aclose()`.

A closed client can't be reused. A call on it raises:

```text
RuntimeError: Cannot send a request, as the client has been closed.
```

`with` is optional. A client that's never closed still works, and its connections stay open until the process exits or the client is garbage-collected.

## Logging and event hooks

httpx2 logs every request at `INFO` on the `httpx2` logger. ClientX logs each [retry](#retries) at `INFO` on the `clientx` logger:

```
INFO:clientx:Retry 1 of GET https://api.example.com/users/42 after 503, in 0.0s
INFO:httpx2:HTTP Request: GET https://api.example.com/users/42 "HTTP/1.1 200 OK"
```

- ClientX logs nothing else, and leaves the query and credentials out of the URLs it logs.
- Neither logger shows at `INFO` until you turn it on, such as with `logging.basicConfig(level=logging.INFO)`.

> [!NOTE]
> httpx2's message holds the full URL, query string included, so values in `params=` reach your logs whenever its logger is on. To hide its records, raise its level:
>
> ```python no-check
> logging.getLogger("httpx2").setLevel(logging.WARNING)
> ```

### Logging requests your own way

To log requests in your own format, or on your own logger, pass httpx2's event hooks as `event_hooks=`:

<!-- docs_src/configuration/event_hooks.py -->
```python
import logging

import httpx2
from clientx import ClientX

log = logging.getLogger("myapp.http")


def log_request(request: httpx2.Request) -> None:
    log.info("-> %s %s", request.method, request.url.path)


def log_response(response: httpx2.Response) -> None:
    log.info("<- %s %s %s", response.request.method, response.request.url.path, response.status_code)


class ExampleAPI(ClientX): ...


api = ExampleAPI(
    "https://api.example.com",
    event_hooks={"request": [log_request], "response": [log_response]},
)
```

- **A request hook** receives the `httpx2.Request` just before it's sent. An endpoint's request carries its method and path template in `request.extensions["clientx.endpoint"]` (see [Metrics and tracing by endpoint](#metrics-and-tracing-by-endpoint)).
- **A response hook** receives the `httpx2.Response` once its headers arrive, before the body is read. Don't read the body there: for a streaming endpoint, that would load the whole stream.
- **Hooks run for every request,** streamed ones included.
- **Hooks see everything,** header values and query strings included, so redact anything sensitive yourself.
- **An `AsyncClientX`'s hooks** must be `async` functions.

See httpx2's [Event Hooks](https://pydantic.dev/docs/httpx2/advanced/event-hooks/) for more.

## Metrics and tracing by endpoint

Each request an endpoint sends carries the endpoint's method and path template, such as `GET /users/{user_id}`, in `request.extensions["clientx.endpoint"]`. Report requests by that label rather than by URL: a metrics backend needs a small, fixed set of labels, and each user ID in a URL would add one.

This hook logs each request's endpoint, status, and time until the response's headers arrived:

<!-- docs_src/configuration/endpoint_metrics.py -->
```python
import logging
import time

import httpx2
from clientx import ClientX

log = logging.getLogger("myapp.metrics")


def start_timer(request: httpx2.Request) -> None:
    request.extensions["myapp.started"] = time.perf_counter()


def record(response: httpx2.Response) -> None:
    request = response.request
    # "GET /users/{user_id}"; a one-off request, such as api.get(url), has none.
    endpoint = request.extensions.get("clientx.endpoint", request.method)
    seconds = time.perf_counter() - request.extensions["myapp.started"]
    log.info("%s %s %.3fs", endpoint, response.status_code, seconds)


class ExampleAPI(ClientX): ...


api = ExampleAPI(
    "https://api.example.com",
    event_hooks={"request": [start_timer], "response": [record]},
)
```

- **It's safe to send anywhere.** The label holds the path template, never the values in it, the query string or the headers.
- **A request you send yourself,** such as `api.get(url)`, isn't an endpoint's and has no label.
- **For OpenTelemetry,** the label suits a span name, and the template after the method suits the `url.template` attribute of its [HTTP client conventions](https://opentelemetry.io/docs/specs/semconv/http/http-spans/).
- **A [transport](https://pydantic.dev/docs/httpx2/advanced/transports/) can read it too,** for example to keep a rate limit per endpoint, or to answer by endpoint in a test's `MockTransport`.
