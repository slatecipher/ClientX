from collections.abc import Generator
from http.cookiejar import CookieJar, DefaultCookiePolicy

from clientx import AsyncClientX, Auth, Request, Response, method
from clientx.fastmcp import fastmcp_tool
from clientx.tools import list_tools
from fastapi import FastAPI
from fastmcp import FastMCP
from fastmcp.server.auth.providers.jwt import JWTVerifier
from fastmcp.server.dependencies import get_access_token
from httpx2 import ASGITransport
from pydantic import BaseModel


class Order(BaseModel):
    id: int
    product: str


app = FastAPI()  # Your app, whose endpoints check the token.


class ShopTools(AsyncClientX, base_url="http://shop"):
    @method.get("/orders/{order_id}")
    async def retrieve_order(self, order_id: int) -> Order:
        """Fetch one of the user's orders."""
        ...


class CallerAuth(Auth):
    """Send the token of the user whose tool call is running."""

    def auth_flow(self, request: Request) -> Generator[Request, Response]:
        caller = get_access_token()
        if caller is None:
            raise RuntimeError("No signed-in user: give the server auth=.")
        request.headers["Authorization"] = f"Bearer {caller.token}"
        yield request


# The users share the client, so it keeps no cookies.
no_cookies = CookieJar(policy=DefaultCookiePolicy(allowed_domains=[]))
api = ShopTools(transport=ASGITransport(app=app), auth=CallerAuth(), cookies=no_cookies)
server = FastMCP(
    "shop",
    auth=JWTVerifier(
        jwks_uri="https://auth.example.com/.well-known/jwks.json",
        issuer="https://auth.example.com",
        audience="https://shop.example.com",
    ),
    tools=[fastmcp_tool(tool) for tool in list_tools(api)],
)

if __name__ == "__main__":
    server.run(transport="http")
