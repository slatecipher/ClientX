from clientx import ClientX, Resource, method
from pydantic import BaseModel


class Issue(BaseModel):
    number: int
    title: str


class Issues(Resource, prefix="/repos/{owner}/{repo}/issues"):
    @method.get("/{number}")
    def retrieve(self, owner: str, repo: str, number: int) -> Issue: ...


class Repos(Resource, prefix="/repos"):
    issues = Issues()


class GitHub(ClientX):
    repos = Repos()


with GitHub("https://api.github.com") as api:
    issue = api.repos.issues.retrieve("octo-org", "hello", 1)  # GET /repos/octo-org/hello/issues/1
