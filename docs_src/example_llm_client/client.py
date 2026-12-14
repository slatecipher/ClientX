import os
from collections.abc import Generator
from typing import Annotated, Any, Literal

from clientx import Auth, ClientX, Json, Request, Response, Retry, StatusError, method
from pydantic import BaseModel


class BearerAuth(Auth):
    def __init__(self, api_key: str) -> None:
        self.api_key = api_key

    def auth_flow(self, request: Request) -> Generator[Request, Response]:
        request.headers["Authorization"] = f"Bearer {self.api_key}"
        yield request


class Message(BaseModel):
    role: Literal["system", "user", "assistant"]
    content: str


class Choice(BaseModel):
    message: Message
    finish_reason: str | None = None


class Usage(BaseModel):
    prompt_tokens: int
    completion_tokens: int


class ChatCompletion(BaseModel):
    model: str
    choices: list[Choice]
    usage: Usage | None = None


class ErrorDetail(BaseModel):
    message: str
    code: int
    metadata: dict[str, Any] | None = None


class OpenRouterError(BaseModel):
    """OpenRouter's error body, such as ``{"error": {"message": ..., "code": 402}}``."""

    error: ErrorDetail


class OpenRouter(
    ClientX,
    base_url="https://openrouter.ai/api/v1",
    error_model=OpenRouterError,
    # A chat call is safe to repeat, so retry it; free models' 429s don't always
    # send Retry-After, so retry 429 without one too.
    retry=Retry(total=4, allowed_methods={"POST"}, status_forcelist={429}),
):
    @method.post("/chat/completions")
    def chat(
        self,
        model: Annotated[str, Json()],
        messages: Annotated[list[Message], Json()],
    ) -> ChatCompletion: ...


if __name__ == "__main__":
    with OpenRouter(auth=BearerAuth(os.environ["OPENROUTER_API_KEY"]), timeout=60) as router:
        try:
            completion = router.chat("openrouter/free", [Message(role="user", content="Say hello in five words.")])
        except StatusError as error:
            if isinstance(error.body, OpenRouterError):
                print(error.response.status_code, error.body.error.message)
            else:  # None: the body didn't fit, such as a proxy's HTML error page
                print(error.response.status_code, error.response.text[:200])
        else:
            print(completion.model, completion.choices[0].message.content)
