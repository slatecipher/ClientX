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
