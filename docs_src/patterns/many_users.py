from collections.abc import Generator
from contextvars import ContextVar
from http.cookiejar import CookieJar, DefaultCookiePolicy

import httpx2
from clientx import ClientX, method
from pydantic import BaseModel

# The user whose call is running, set by your server for each request.
current_user: ContextVar[str] = ContextVar("current_user")

# Each user's own token for the API: use a real store.
api_tokens: dict[str, str] = {}


class CurrentUserAuth(httpx2.Auth):
    """Send the API token of the user whose call is running."""

    def auth_flow(self, request: httpx2.Request) -> Generator[httpx2.Request, httpx2.Response, None]:
        request.headers["Authorization"] = f"Bearer {api_tokens[current_user.get()]}"
        yield request


class Order(BaseModel):
    id: int
    status: str


class ShopAPI(ClientX, base_url="https://api.shop.example.com"):
    @method.get("/orders/{order_id}")
    def order(self, order_id: int) -> Order:
        """Fetch one of the user's orders."""
        ...


# One client and one connection pool, for every user. A client keeps the
# cookies responses set and sends them on later requests, whoever makes them,
# so this jar refuses every cookie.
no_cookies = CookieJar(policy=DefaultCookiePolicy(allowed_domains=[]))
api = ShopAPI(auth=CurrentUserAuth(), cookies=no_cookies)
