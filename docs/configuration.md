# Client Configuration

Configure a client when you create it:

<!-- docs_src/configuration/creating.py -->
```python
from clientx import ClientX


class ExampleAPI(ClientX): ...


api = ExampleAPI("https://api.example.com", user_agent="my-app/1.0", timeout=5.0)
```

- `base_url`: the API's base URL, which every endpoint's path is relative to. It's required unless the class sets one (see [Class defaults](#class-defaults)), and it wins over the class's. A client has one base URL, so an API served from two hosts needs a client class for each, and work that combines them goes in your own function.
- `user_agent`: your app's product, such as `my-app/1.0`, sent first in the `User-Agent`, before the class's and ClientX's (see [User-Agent](#user-agent)). A `User-Agent` in `headers=` goes first the same way.
- `raise_for_status`: whether a 4xx or 5xx response raises `clientx.StatusError`, a subclass of `httpx2.HTTPStatusError`. It's on by default; see [Errors for 4xx and 5xx responses](responses.md#errors-for-4xx-and-5xx-responses).
- Any other `httpx2.Client` option, such as `timeout`, `headers`, `params`, `auth` (see [Authentication](#authentication)), `transport`, `proxy` or `follow_redirects`.

A `ClientX` is an `httpx2.Client`, so those options, and everything else httpx2 documents for a client, work as they do there. That includes changing `headers`, `params`, `auth` or `timeout` on a client after it's created: the change applies to every endpoint. Each client has its own connections, settings and credentials, so clients for production and staging, or one per account, can be used side by side.

A client's `repr` shows its class, its base URL, its `User-Agent`, and the names of its class's `headers=` but not their values, with any username and password in the base URL replaced by `[redacted]`: `ExampleAPI(base_url='https://api.example.com', user_agent='my-app/1.0 ClientX/<version>')`.

For `async def` endpoints, `AsyncClientX` takes the same arguments and class arguments (see [Async clients](async.md)).

## Class defaults

A client class can set the base URL its clients use, its own product in their `User-Agent`, and headers they send on every request, as class arguments:

<!-- docs_src/configuration/class_defaults.py -->
```python
from clientx import ClientX


class ExampleAPI(ClientX, base_url="https://api.example.com", user_agent="example-api/1.0"): ...


api = ExampleAPI()  # https://api.example.com, User-Agent: example-api/1.0
staging = ExampleAPI("https://staging.example.com")
```

A subclass keeps its parent's class arguments unless it sets its own. A `base_url` given when creating a client wins over the class's, and a `user_agent` goes in front of it (see [User-Agent](#user-agent)).

- A client needs a base URL from one or the other. Without either, creating it raises `TypeError`, as a missing argument does. Type checkers can't see whether a class sets one, so they don't catch this.
- A base URL must be absolute, with a scheme and a host, such as `https://api.example.com`, since httpx2 would take `api.example.com` alone as a relative path and fail only on the first request. A class's raises `DefinitionError` when the class is defined, and one passed when creating a client raises `ValueError`.

`headers=` sets headers a client sends on every request, such as the API version an API asks for:

<!-- docs_src/configuration/class_headers.py -->
```python
from clientx import ClientX


class ExampleAPI(ClientX, base_url="https://api.example.com", headers={"X-API-Version": "2026-01-01"}): ...


api = ExampleAPI()  # sends X-API-Version: 2026-01-01 on every request
pinned = ExampleAPI(headers={"X-API-Version": "2025-06-01"})  # the caller's wins
```

- A subclass's headers are merged over its parent's, name by name, whatever the case of each name.
- Headers in `headers=` when creating a client win over the class's, name by name.
- A resource's or an endpoint's `headers=` win over both for that endpoint's requests, and a [`Header()`](requests.md#headers) argument passed on a call wins over all of them. One that isn't passed, or is `None`, is left out, so the next header in that order is sent (see [Headers](resources.md#headers)).
- A class can't set the `User-Agent`, which its `user_agent=` goes in (see [User-Agent](#user-agent)), or credentials: `Authorization` and `Proxy-Authorization` go in each client's `auth=` (see [Authentication](#authentication)). It can't set `Cookie` either, which would replace the cookies httpx2 sends from the client's cookie jar: pass cookies with `cookies=` when creating the client. Those, and a name or value that isn't ASCII, raise `DefinitionError` when the class is defined.

`base_url`, `user_agent`, `headers` and `error_model` (see [Error bodies](responses.md#error-bodies)) are the only class arguments. Pass every other option when creating the client: Python rejects any other keyword in the class statement, a misspelling included, with `TypeError: ExampleAPI.__init_subclass__() takes no keyword arguments`.

## Constructors of your own

To create clients in a way of your own, such as for one of an API's regions, each served from its own host, add a classmethod that creates the client. `ExampleAPI(url)` keeps working, and `**options: Unpack[ClientXOptions]` takes every other option a client does, type-checked:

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

- For an `AsyncClientX`, use `AsyncClientXOptions`, whose transports and event hooks are async.
- When the constructor picks the base URL, pick it from a fixed set, as `REGIONS` does here, rather than building it from a string the caller passes: the client sends its credentials to that host.

## User-Agent

A client's `User-Agent` lists up to three products, most significant first, as [RFC 9110](https://www.rfc-editor.org/rfc/rfc9110#section-10.1.5) describes:

1. The app's, from `user_agent=` or a `User-Agent` in `headers=` when the client is created, such as `my-app/1.0 (me@example.com)`.
2. The client class's, from its `user_agent=` class argument, such as `example-client/0.1`.
3. ClientX's own, `ClientX/<version>`.

A product that isn't set is left out. If you publish a client package, set its name and version as the class's `user_agent=`: the API can then tell which package and version sent a request, whatever your users pass. To send one exact `User-Agent` instead, set it on the client after creating it, as for any `httpx2.Client` header:

<!-- docs_src/configuration/user_agent.py -->
```python
from clientx import ClientX


class ExampleAPI(ClientX, base_url="https://api.example.com", user_agent="example-client/0.1"): ...


api = ExampleAPI(user_agent="my-app/1.0 (me@example.com)")
print(api.headers["User-Agent"])  # my-app/1.0 (me@example.com) example-client/0.1 ClientX/<version>

api.headers["User-Agent"] = "my-app/1.0"  # sent as it is
```

## Authentication

Give a client its credentials with `auth=` when you create it. `auth=` is httpx2's authentication option: the client applies it to every request. For what it accepts and how to write your own scheme, see httpx2's [Authentication](https://pydantic.dev/docs/httpx2/advanced/authentication/) documentation.

Keep credentials out of endpoint parameters: every caller would have to pass them.

Don't add credentials in a request [event hook](#logging-and-event-hooks). httpx2 documents hooks for logging, monitoring and tracing, and a hook can't do what `auth=` does:

- A request hook runs again for every redirect, so it would put back an `Authorization` header that httpx2 dropped for another host.
- It can't send a token request through the client's flow.
- It can't send a request again after a 401.

For other schemes, httpx2's [Third Party Packages](https://pydantic.dev/docs/httpx2/community/third_party_packages/) page lists libraries that support it. Use a library's `Auth` class as `auth=`, not its client class.

## Retries

To retry a request that failed for a reason that may pass, such as a server that's busy or a connection that dropped, give the client class `retry=`, or pass it when creating a client, where it replaces the class's:

<!-- docs_src/configuration/retries.py -->
```python
from clientx import ClientX, Retry


class ExampleAPI(
    ClientX, base_url="https://api.example.com", retry=Retry(total=5, status_forcelist={502, 503, 504})
): ...


api = ExampleAPI()
```

`Retry` is the policy: when to retry, how many times, and how long to wait. It's inspired by urllib3's [`Retry`](https://urllib3.readthedocs.io/en/stable/reference/urllib3.util.html#urllib3.util.Retry), the policy `requests` and much of the Python ecosystem use, and keeps its names and rules, so if you've configured that, you know this. By default, `Retry()` retries up to 3 times:

- **A connection that failed** (`ConnectError`, `ConnectTimeout`), for any method: the request never reached the server.
- **A read or write error** (`ReadError`, `ReadTimeout`, `WriteError`, `WriteTimeout`, `RemoteProtocolError`), only for the idempotent methods in `allowed_methods`: `GET`, `HEAD`, `PUT`, `DELETE`, `OPTIONS` and `TRACE`. The server may have started on the request, and repeating a `POST` could, say, create an order twice.
- **A 413, 429 or 503 with a `Retry-After` header**, for those same methods, after the wait it asks for, in seconds or as an HTTP date, at most `retry_after_max` (60 seconds). Add statuses to retry without one, such as 502 and 504, with `status_forcelist`.

Between tries it waits `Retry-After`, or else backs off exponentially: no wait before the first retry, then `backoff_factor` (0.5 seconds) times 2, 4, 8... up to `backoff_max`. When the retries run out, the last response is returned, so a 503 still raises `StatusError` as usual, and the last error is raised.

- To retry a `POST` too, when your API makes it safe, such as with an idempotency key, add it: `Retry(allowed_methods={"GET", "PUT", "POST"})`. `allowed_methods` and `status_forcelist` replace the defaults, so list every method or status you want.
- A body that streams, from a generator or a file, is never retried: httpx2 can't send one twice. Neither is a multipart body (`files=`), even of bytes. Bytes, JSON and form bodies are sent again.
- Only the standard `Retry-After` header sets the wait. For an API that sends its own, such as `X-RateLimit-Reset`, subclass `Retry` and override `get_wait(response)`.
- `timeout` applies to each try, not to all of them together: with `Retry-After: 60`, `total=3` can wait three minutes. For a call that must return sooner, set `max_duration`, the most seconds a request may take, its tries and waits together: `Retry(max_duration=30)` makes no retry whose wait would end past it. A try in progress isn't cut short, so a request can run over by one try's `timeout`.
- A retry resends the request as `auth=` signed it. A 401 isn't retried, so an auth that refreshes its token on a 401 still works. For a signature valid only briefly, such as a timestamp window of a few seconds, set `max_duration` under that window, or `retry=False` on those endpoints.
- A connection that drops while the body is being read, after the status and headers arrived, isn't retried: httpx2 reads the body after the transport returns.
- Each retry is logged at `INFO` on the `clientx` logger, as `Retry 1 of GET https://api.example.com/users after 503, in 2.0s`, without the URL's query or credentials. Event hooks run once per call, not once per try: they see the request and the final response. To follow each try in code, set httpx2's [`trace` extension](https://pydantic.dev/docs/httpx2/advanced/extensions/) in a request hook: ClientX calls it with `"clientx.retry"` before each retry, with the `request`, the retry's number, its `wait` in seconds and the failed `response` or the `error`, next to httpcore2's own connection events. An `AsyncClientX`'s callback is `async`.
- `retry=False` when creating a client turns off the class's policy, and an `AsyncClientX` takes the same `retry=`, waiting with `anyio.sleep`.

ClientX applies the policy by wrapping each transport the client has in a `RetryTransport` (an `AsyncRetryTransport` for an `AsyncClientX`), after httpx2 builds them, so `verify`, `limits`, `proxy`, `mounts` and proxies from the environment, such as `HTTPS_PROXY`, work as usual, and requests through a proxy are retried too. A transport you pass is wrapped as well; without a policy, the wrapper sends each request once and changes nothing. To arrange transports yourself, such as retries under a cache, pass `transport=RetryTransport(your_transport, retry=...)`: the client leaves a `RetryTransport` as it is, and raises `TypeError` if it has a `retry=` too, as the two would multiply their retries. Leave an `httpx2.HTTPTransport`'s own `retries=` at 0, or connection failures are retried twice over. A transport of your own that retries isn't detected, so don't give its endpoints `retry=`. See httpx2's [Transports](https://pydantic.dev/docs/httpx2/advanced/transports/).

See [`Retry`](reference.md#retry) for every option.

### Retries by endpoint

An endpoint can set its own policy with `retry=`, in place of the client's: a `Retry`, or `False` for no retries, such as for a payment that mustn't be sent twice:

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

`create_payment` isn't sent twice, even after a connection that failed, which a policy retries for any method. An endpoint without `retry=` uses the client's policy, and an endpoint's own `retry=` works without one on the client: `list_payments` is retried even though `PaymentsAPI` has none.

The endpoint's policy wins, then the client's, then none: `PaymentsAPI(retry=Retry(total=10))` or `PaymentsAPI(retry=False)` changes the endpoints without a `retry=` of their own, not `list_payments` or `create_payment`. In a client library, that puts each endpoint's `retry=` beyond your users' reach, so use it for what must hold whatever they choose, such as `False` on a payment, and leave the rest to the client class's `retry=`, which they can replace when creating a client.

## Closing a client

Close a client when you're done with it, to release its connections:

- For a script or one batch of calls, use a `with` block. It closes the client when the block ends, even if an exception is raised.
- For a long-lived client, such as one in a web app or a worker, create it once, reuse it for every request so its connections are pooled, and call `close()` at shutdown. Don't create a client for each request.
- A closed client can't be reused: a call raises `RuntimeError: Cannot send a request, as the client has been closed.` Create a new one.
- An `AsyncClientX` closes the same way, with `async with` or `await client.aclose()`.
- `with` is optional. A client that's never closed still works; its connections stay open until the process exits or the client is garbage-collected.

## Logging and event hooks

httpx2 logs every request at `INFO` level on the `httpx2` logger, and ClientX logs each [retry](#retries) at `INFO` on the `clientx` logger:

```
INFO:clientx:Retry 1 of GET https://api.example.com/users/42 after 503, in 0.0s
INFO:httpx2:HTTP Request: GET https://api.example.com/users/42 "HTTP/1.1 200 OK"
```

ClientX logs nothing else, and leaves the query and credentials out of the URLs it logs. Neither logger shows at `INFO` until you turn it on, as with `logging.basicConfig(level=logging.INFO)`.

The message includes the full URL, query string included, so values in `params=` appear in your logs whenever that logger is on. That's one more reason to keep credentials in `auth=`. To hide these records, use `logging.getLogger("httpx2").setLevel(logging.WARNING)`.

To log requests in your own format, or with your own logger, use httpx2's event hooks, which a client takes as `event_hooks=`:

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

- Request hooks receive the `httpx2.Request` just before it's sent. A request an endpoint sends carries the endpoint's method and path template, such as `GET /users/{user_id}`, in `request.extensions["clientx.endpoint"]` (see [Metrics and tracing by endpoint](#metrics-and-tracing-by-endpoint)). Response hooks receive the `httpx2.Response` once its headers arrive, before the body is read.
- Hooks run for every request, including streamed ones. Don't read the body in a response hook: for a streaming endpoint, that would load the whole stream.
- Hooks see everything, including header values and query strings, so redact anything sensitive yourself.
- An `AsyncClientX`'s hooks must be `async` functions. See httpx2's [Event Hooks](https://pydantic.dev/docs/httpx2/advanced/event-hooks/) documentation for more.

## Metrics and tracing by endpoint

Each request an endpoint sends carries the endpoint's method and path template, such as `GET /users/{user_id}`, in `request.extensions["clientx.endpoint"]`. Use it to report requests by endpoint rather than by URL: a metrics backend needs a small, fixed set of labels, and each user ID in a URL would add one. This hook logs each request's endpoint, status and time until the response's headers arrived:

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

- The label holds the path template, never the values in it, the query string or the headers, so it's safe to send to a metrics or tracing backend.
- A request you send yourself, such as `api.get(url)`, isn't an endpoint's and has no label.
- For OpenTelemetry, the label suits a span name, and the template after the method suits the `url.template` attribute of its [HTTP client conventions](https://opentelemetry.io/docs/specs/semconv/http/http-spans/).
- A [transport](https://pydantic.dev/docs/httpx2/advanced/transports/) can read it too, for example to keep a rate limit per endpoint, or to answer by endpoint in a test's `MockTransport`.
