from clientx import ClientX, WebSocketOptions, method
from httpx2.websockets import WebSocketSession


class ChatAPI(ClientX):
    @method.websocket(
        "/v1/chat",
        websocket_options=WebSocketOptions(subprotocols=["chat.v1"], keepalive_ping_interval_seconds=20),
    )
    def chat(self) -> WebSocketSession: ...
