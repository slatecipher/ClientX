# Example: an LLM API client

This page builds a client for [OpenRouter](https://openrouter.ai)'s chat API, step by step. It shows ClientX on a typical modern API:

- Bearer authentication, JSON bodies, typed responses, typed errors, retries.

It's an example of a third-party API, not an official OpenRouter client.

## Before you start

OpenRouter serves many providers' models through one OpenAI-style API, described in its [API reference](https://openrouter.ai/docs/api_reference/overview). Some of its [models](https://openrouter.ai/models) are free. To run the samples:

1. [Create an API key](https://openrouter.ai/settings/keys).
2. Set it as `OPENROUTER_API_KEY`.

The samples use `openrouter/free`, a router that picks a free model for each request.

## The client

The client sends a chat request and decodes the reply, with typed errors and retries:

<!-- docs_src/example_llm_client/client.py -->
```python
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
    """OpenRouter's error body, such as `{"error": {"message": ..., "code": 402}}`."""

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
```

- **Authentication:** OpenRouter takes the key as a bearer token. `BearerAuth` is an `httpx2.Auth`, so the key never appears in an endpoint's signature, a log line or a tool. See [Authentication](configuration.md#authentication).
- **The request:** `model` and `messages` are `Json()` parameters, sent as the body's keys. A `Message` is sent as its JSON.
- **The response:** `-> ChatCompletion` validates the JSON body. The models declare only the fields the sample reads, and Pydantic ignores the rest.
- **Errors:** OpenRouter's error body is `{"error": {"message": ..., "code": ...}}`. `error_model=OpenRouterError` decodes it into `StatusError.body`, so an account without credits prints the API's message, not a bare status line. See [Error bodies](responses.md#error-bodies).
- **Retries:** ClientX retries only idempotent methods by default, and a 429 only with a `Retry-After` header. Free models are often rate-limited without one. So the class retries `POST` and 429, waiting 0, 1, 2 and 4 seconds before it raises. See [Retries](configuration.md#retries).

### What the call sends

The sample's call sends the key, and the messages as JSON:

```http
POST /api/v1/chat/completions
Authorization: Bearer <key>

{
  "model": "openrouter/free",
  "messages": [
    {
      "role": "user",
      "content": "Say hello in five words."
    }
  ]
}
```

## Streaming

With `"stream": true` in the body, OpenRouter sends the reply as it's generated, as [server-sent events](responses.md#server-sent-events). `-> Iterator[ServerSentEvent]` yields them one by one, parsed by httpx2:

<!-- docs_src/example_llm_client/streaming.py -->
```python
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
    """Yield a chunk for each event, up to OpenRouter's `[DONE]`.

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
```

- **The request:** `stream` is a `Literal[True]` `Json()` parameter with a default. So it's always sent as `"stream": true`, and a caller can't pass anything else. The endpoint sends `Accept: text/event-stream` by itself.
- **The events:** each event's `data` is one JSON chunk, whose `delta` holds the next piece of the reply. `chunks()` turns them into `ChatChunk` models.

> [!NOTE]
> To keep the sample short, its client leaves out the error model and retries of [The client](#the-client). They work the same on a stream.

### Reading the stream

OpenRouter's stream has a few habits the sample handles:

- **Reasoning:** a reasoning model first streams its thinking in `delta.reasoning`, with `content` empty, sometimes for many seconds. A loop that prints only `content` looks hung meanwhile, so the sample prints the thinking too. `openrouter/free` picks a model for each request, so only some runs have reasoning.
- **OpenRouter's conventions:** the last event's data is `[DONE]`. An error after the stream starts arrives as an event with an `error` key, since the status line was already sent. Neither is part of SSE, so `chunks()` handles them, not ClientX.
- **Closing:** the response closes when the events run out, or when their iterator is closed. When `chunks()` stops at `[DONE]` or raises, it lets go of the iterator, which CPython then closes right away. See [Streaming](responses.md#streaming).

## Giving the model tools

A model can call your client's endpoints as tools: see [AI tools](tools.md). Here the tool is the client's own: OpenRouter's public list of models. It answers "Which free models support tool calling?" from live data, not the model's memory:

<!-- docs_src/example_llm_client/tools.py -->
```python
import json
import os
from collections.abc import Generator
from typing import Annotated, Any, Literal

from clientx import Auth, ClientX, Json, Query, Request, Response, method
from clientx.tools import Tool, ToolError, list_tools, tool
from pydantic import BaseModel


class BearerAuth(Auth):
    def __init__(self, api_key: str) -> None:
        self.api_key = api_key

    def auth_flow(self, request: Request) -> Generator[Request, Response]:
        request.headers["Authorization"] = f"Bearer {self.api_key}"
        yield request


class FunctionCall(BaseModel):
    name: str
    arguments: str  # JSON text, as the model wrote it


class ToolCall(BaseModel):
    id: str
    function: FunctionCall


class AssistantMessage(BaseModel):
    role: Literal["assistant"]
    content: str | None = None
    tool_calls: list[ToolCall] | None = None


class Choice(BaseModel):
    message: AssistantMessage


class ChatCompletion(BaseModel):
    choices: list[Choice]


class Pricing(BaseModel):
    prompt: str
    completion: str


class ModelInfo(BaseModel):
    id: str
    pricing: Pricing


class ModelList(BaseModel):
    data: list[ModelInfo]


class OpenRouter(ClientX, base_url="https://openrouter.ai/api/v1"):
    @method.post("/chat/completions", include_in_tools=False)
    def chat(
        self,
        model: Annotated[str, Json()],
        messages: Annotated[list[dict[str, Any]], Json()],
        tools: Annotated[list[dict[str, Any]], Json()],
    ) -> ChatCompletion: ...

    @method.get("/models", include_in_tools=False)
    def models(self, supported_parameters: Annotated[str | None, Query()] = None) -> ModelList: ...

    @tool(read_only=True)
    def find_models(self, supports: str | None = None, free_only: bool = True) -> list[str]:
        """List the IDs of the models on OpenRouter.

        Args:
            supports: A request parameter the models must support, such as
                `tools` or `reasoning`.
            free_only: Whether to list only the models that cost nothing.
        """
        models = self.models(supports).data
        return [m.id for m in models if not free_only or m.pricing.prompt == m.pricing.completion == "0"]


def as_chat_tool(tool: Tool) -> dict[str, Any]:
    """Return `tool` in the Chat Completions format OpenRouter takes."""
    return {
        "type": "function",
        "function": {"name": tool.name, "description": tool.description, "parameters": tool.input_schema},
    }


def run(tools: dict[str, Tool], call: ToolCall) -> str:
    """Run a tool call, and return its result, or what went wrong, for the model."""
    if (found := tools.get(call.function.name)) is None:
        return f"There's no tool named {call.function.name!r}."
    try:
        return json.dumps(found.call(json.loads(call.function.arguments)))
    except json.JSONDecodeError as error:
        return f"The arguments aren't valid JSON: {error}"
    except ToolError as error:
        return str(error)


if __name__ == "__main__":
    question = "Which free models on OpenRouter support tool calling?"
    messages: list[dict[str, Any]] = [{"role": "user", "content": question}]
    with OpenRouter(auth=BearerAuth(os.environ["OPENROUTER_API_KEY"]), timeout=60) as router:
        tools = {found.name: found for found in list_tools(router)}
        for _ in range(5):  # Rounds of tool calls before giving up
            message = router.chat("openrouter/free", messages, [as_chat_tool(t) for t in tools.values()])
            message = message.choices[0].message
            if not message.tool_calls:
                print(message.content)
                break
            messages.append(message.model_dump(exclude_none=True))
            for call in message.tool_calls:
                print(f"Calling {call.function.name}({call.function.arguments})")
                result = run(tools, call)
                messages.append({"role": "tool", "tool_call_id": call.id, "content": result})
```

- **Shape the tool's result:** `GET /models` answers with about 1 MB of JSON, more than a free model's context should hold. `find_models`, a [`@tool` method](tools.md#tools-that-arent-endpoints), asks the endpoint and returns only the matching IDs, a few hundred bytes.
- **Keep the raw endpoints out:** `include_in_tools=False` keeps `models` and `chat` out of the tool list.
- **The definition:** `as_chat_tool` puts a tool's `name`, `description` and `input_schema` into the Chat Completions format, with no conversion. The descriptions come from the method's docstring. See [Using a framework](tools.md#using-a-framework).
### The tool loop

The sample's `__main__` block runs the conversation until the model stops calling tools:

- **The loop:** while the model answers with `tool_calls`, `run` calls each one and sends the result back as a `tool` message. A `ToolError`'s message goes back as the result too, so the model can fix its arguments or explain what failed.
- **The cost:** every round sends the whole conversation and every tool's definition again. One small tool is cheap, but a client with dozens of endpoints isn't. So choose the tools a model gets: see [Choosing tools](tools.md#choosing-tools).
