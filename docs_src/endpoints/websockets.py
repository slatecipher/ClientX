from typing import Annotated

from clientx import ClientX, Query, method
from httpx2.websockets import WebSocketSession
from pydantic import BaseModel


class Trade(BaseModel):
    symbol: str
    price: float


class MarketAPI(ClientX):
    @method.websocket("/v1/trades/{symbol}")
    def trades(self, symbol: str, depth: Annotated[int, Query()] = 1) -> WebSocketSession: ...


with MarketAPI("https://api.example.com") as api, api.trades("BTC-USD") as ws:
    ws.send_text("subscribe")
    trade = Trade.model_validate_json(ws.receive_text())
