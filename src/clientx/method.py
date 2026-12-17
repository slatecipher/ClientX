"""The HTTP verb decorators that turn a client's methods into endpoints.

Use them as `@method.get("/users")`, and `@method.websocket(...)` for an
endpoint that opens a WebSocket session.
"""

from clientx._method import Method, WebSocketMethod

get = Method("GET")
post = Method("POST")
put = Method("PUT")
patch = Method("PATCH")
delete = Method("DELETE")
head = Method("HEAD")
options = Method("OPTIONS")
websocket = WebSocketMethod()

__all__ = ["delete", "get", "head", "options", "patch", "post", "put", "websocket"]
