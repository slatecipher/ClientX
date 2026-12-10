from collections.abc import AsyncIterator

from clientx import AsyncClientX, method
from clientx.paging import LinkHeader
from pydantic import BaseModel


class Repo(BaseModel):
    full_name: str


class GitHubAPI(AsyncClientX):
    @method.get("/user/repos", paginate=LinkHeader())
    async def repos(self) -> AsyncIterator[Repo]: ...


async def print_repos() -> None:
    async with GitHubAPI("https://api.github.com") as api:
        async for repo in await api.repos():
            print(repo.full_name)
