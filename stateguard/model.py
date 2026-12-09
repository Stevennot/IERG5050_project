"""Adapt Responses and Chat Completions to the same ReAct tool loop."""

import httpx

from .react import ModelError


class OpenAIModel:
    def __init__(
        self,
        client: httpx.Client,
        base_url: str,
        model: str,
        api_key: str | None,
        *,
        api_mode: str,
        reasoning_effort: str | None,
    ):
        self.client = client
        endpoint = "responses" if api_mode == "responses" else "chat/completions"
        self.url = f"{base_url.rstrip('/')}/{endpoint}"
        self.model = model
        self.api_mode = api_mode
        self.reasoning_effort = reasoning_effort
        self.headers = {"Authorization": f"Bearer {api_key}"} if api_key else {}
        self.messages: list[dict] | None = None
        self.message_count = 0
        self.response_items: list[dict] = []

    def _post(self, request: dict) -> dict:
        try:
            response = self.client.post(self.url, headers=self.headers, json=request)
            response.raise_for_status()
        except httpx.HTTPStatusError as error:
            raise ModelError(f"Model endpoint returned HTTP {error.response.status_code}.") from error
        except httpx.RequestError as error:
            raise ModelError(f"Could not reach the model endpoint ({type(error).__name__}).") from error
        return response.json()

    def _chat_turn(self, messages: list[dict], tools: list[dict]) -> tuple[dict, dict | None]:
        request = {"model": self.model, "messages": messages, "tools": tools, "max_completion_tokens": 1024}
        if self.reasoning_effort is not None:
            request["reasoning_effort"] = self.reasoning_effort
        payload = self._post(request)
        return payload["choices"][0]["message"], payload.get("usage")

    def _responses_turn(self, messages: list[dict], tools: list[dict]) -> tuple[dict, dict | None]:
        if self.messages is not messages:
            self.messages = messages
            self.message_count = 0
            self.response_items = []
        for message in messages[self.message_count:]:
            if message["role"] == "tool":
                self.response_items.append({
                    "type": "function_call_output",
                    "call_id": message["tool_call_id"],
                    "output": message["content"],
                })
            elif message["role"] != "assistant":
                self.response_items.append(message)
        self.message_count = len(messages)

        request = {
            "model": self.model,
            "input": self.response_items,
            "tools": [{"type": "function", **item["function"], "strict": False} for item in tools],
            "max_output_tokens": 4096,
            "store": False,
            "include": ["reasoning.encrypted_content"],
        }
        if self.reasoning_effort is not None:
            request["reasoning"] = {"effort": self.reasoning_effort}
        payload = self._post(request)
        if payload.get("status") != "completed":
            raise ModelError("The Responses API did not complete the model turn.")

        calls = []
        text = []
        for item in payload["output"]:
            if item["type"] == "function_call":
                calls.append({
                    "id": item["call_id"],
                    "type": "function",
                    "function": {"name": item["name"], "arguments": item["arguments"]},
                })
            elif item["type"] == "message":
                text.extend(part["text"] for part in item["content"] if part["type"] == "output_text")

        # Carry the original response items, including encrypted reasoning, into the next turn.
        self.response_items.extend(payload["output"])
        usage = payload.get("usage")
        normalized_usage = None if usage is None else {
            "prompt_tokens": usage["input_tokens"], "completion_tokens": usage["output_tokens"],
        }
        return {"content": "\n".join(text) or None, "tool_calls": calls}, normalized_usage

    def __call__(self, messages: list[dict], tools: list[dict]) -> tuple[dict, dict | None]:
        try:
            if self.api_mode == "responses":
                turn, usage = self._responses_turn(messages, tools)
            else:
                turn, usage = self._chat_turn(messages, tools)
            for call in turn.get("tool_calls") or []:
                fields = (call["id"], call["function"]["name"], call["function"]["arguments"])
                if not all(isinstance(value, str) and value for value in fields):
                    raise ValueError("Invalid tool call fields")
            if usage is not None and not all(
                type(usage.get(key)) is int and usage[key] >= 0
                for key in ("prompt_tokens", "completion_tokens")
            ):
                raise ValueError("Invalid token usage")
        except (AttributeError, IndexError, KeyError, TypeError, ValueError) as error:
            raise ModelError(f"Model endpoint returned an invalid {self.api_mode} response.") from error
        return turn, usage
