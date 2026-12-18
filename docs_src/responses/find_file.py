from clientx import ClientX, Response, method, raise_for_status
from pydantic import BaseModel


class Problem(BaseModel):
    error: str
    message: str


class FilesAPI(ClientX):
    @method.get("/files/{name}", raise_for_status=False)
    def get_file(self, name: str) -> Response: ...


def find_file(api: FilesAPI, name: str) -> Response | None:
    """Return `None` for a missing file, and raise for any other error."""
    response = api.get_file(name)
    if response.status_code == 404:
        return None
    return raise_for_status(response, error_model=Problem)
