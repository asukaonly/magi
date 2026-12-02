"""Capture real model HTTP requests with an offline SDK transport."""

import json
from contextlib import asynccontextmanager
from types import SimpleNamespace

import httpx
from openai import AsyncOpenAI

from magi.llm.openai import OpenAIAdapter


@asynccontextmanager
async def summary_transport(*, local=False, replies=()):
    url = "http://127.0.0.1:12000/v1" if local else "https://privacy-test.invalid/v1"
    bodies = []
    answers = iter(replies)

    def receive(request):
        body = json.loads(request.content)
        bodies.append(json.dumps(body, ensure_ascii=False))
        answer = next(answers, "The public reading group met.")
        if request.url.path.endswith("/responses"):
            output = {"id": "msg_1", "type": "message", "role": "assistant", "status": "completed",
                      "content": [{"type": "output_text", "text": answer, "annotations": []}]}
            return httpx.Response(200, json={"id": "resp_1", "object": "response", "status": "completed",
                                             "model": body["model"], "created_at": 1, "output": [output]})
        assert request.url.path.endswith("/chat/completions")
        return httpx.Response(200, json={
            "id": "response-1", "object": "chat.completion", "created": 1, "model": body["model"],
            "choices": [{"index": 0, "message": {"role": "assistant", "content": answer}, "finish_reason": "stop"}],
        })

    adapter = OpenAIAdapter(api_key="fixture", model="fixture-model", provider="custom", base_url=url)
    await adapter._client.close()
    async with httpx.AsyncClient(transport=httpx.MockTransport(receive)) as http:
        adapter._client = AsyncOpenAI(api_key="fixture", base_url=url, http_client=http)
        yield SimpleNamespace(get=lambda scenario: adapter), bodies
