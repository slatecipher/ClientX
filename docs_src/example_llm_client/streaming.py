import os
from collections.abc import Generator, Iterator
from typing import Annotated, Literal

from clientx import Auth, ClientX, Json, Request, Response, method
from httpx2 import ServerSentEvent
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


class Delta(BaseModel):
    content: str | None = None
    reasoning: str | None = None  # a reasoning model's thinking, sent first


class ChunkChoice(BaseModel):
    delta: Delta
    finish_reason: str | None = None


class ChatChunk(BaseModel):
    model: str
    choices: list[ChunkChoice]


class OpenRouter(ClientX, base_url="https://openrouter.ai/api/v1"):
    @method.post("/chat/completions")
    def chat_stream(
        self,
        model: Annotated[str, Json()],
        messages: Annotated[list[Message], Json()],
        stream: Annotated[Literal[True], Json()] = True,
    ) -> Iterator[ServerSentEvent]: ...


def chunks(events: Iterator[ServerSentEvent]) -> Iterator[ChatChunk]:
    """Yield a chunk for each event, up to OpenRouter's ``[DONE]``.

    Raises:
        RuntimeError: If OpenRouter reports an error partway through the stream.
    """
    for event in events:
        if event.data == "[DONE]":
            return
        body = event.json()
        if isinstance(body, dict) and "error" in body:
            raise RuntimeError(f"The stream failed: {body['error']}")
        yield ChatChunk.model_validate(body)


if __name__ == "__main__":
    question = [Message(role="user", content="Write a haiku about HTTP.")]
    with OpenRouter(auth=BearerAuth(os.environ["OPENROUTER_API_KEY"]), timeout=60) as router:
        thinking = False
        for chunk in chunks(router.chat_stream("openrouter/free", question)):
            for choice in chunk.choices:
                if choice.delta.reasoning:
                    if not thinking:
                        print("Thinking: ", end="")
                        thinking = True
                    print(choice.delta.reasoning, end="", flush=True)
                if choice.delta.content:
                    if thinking:
                        print("\n\nAnswer:\n", end="")
                        thinking = False
                    print(choice.delta.content, end="", flush=True)
        print()
