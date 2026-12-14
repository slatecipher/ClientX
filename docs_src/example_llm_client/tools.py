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
                ``tools`` or ``reasoning``.
            free_only: Whether to list only the models that cost nothing.
        """
        models = self.models(supports).data
        return [m.id for m in models if not free_only or m.pricing.prompt == m.pricing.completion == "0"]


def as_chat_tool(tool: Tool) -> dict[str, Any]:
    """Return ``tool`` in the Chat Completions format OpenRouter takes."""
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
