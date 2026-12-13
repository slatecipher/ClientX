from collections.abc import Iterator
from typing import Annotated

from clientx import ClientX, Json, method
from httpx2 import ServerSentEvent
from pydantic import BaseModel


class Chunk(BaseModel):
    text: str


class CompletionsAPI(ClientX):
    @method.post("/completions")
    def stream_completion(self, prompt: Annotated[str, Json()]) -> Iterator[ServerSentEvent]: ...


def chunks(events: Iterator[ServerSentEvent]) -> Iterator[Chunk]:
    for event in events:
        if event.data == "[DONE]":  # this API's end-of-stream marker, not part of SSE
            return
        yield Chunk.model_validate_json(event.data)


with CompletionsAPI("https://api.example.com") as api:
    for chunk in chunks(api.stream_completion("Write a haiku")):
        print(chunk.text, end="", flush=True)
