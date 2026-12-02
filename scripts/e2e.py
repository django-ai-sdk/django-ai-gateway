from __future__ import annotations

import os

from haystack.components.generators.chat import OpenAIChatGenerator
from haystack.dataclasses import ChatMessage
from haystack.utils import Secret
from haystack_integrations.components.generators.anthropic import AnthropicChatGenerator

url = os.environ["GATEWAY_URL"]
token = Secret.from_token(os.environ["GATEWAY_TOKEN"])
model = os.environ.get("GATEWAY_MODEL", "pony-xs")
question = [ChatMessage.from_user("Say hi in three words.")]
limits = {"max_tokens": 200}

reply = OpenAIChatGenerator(
    api_key=token, api_base_url=f"{url}/v1", model=model, generation_kwargs=limits
).run(question)
print("openai    ", reply["replies"][0].text, reply["replies"][0].meta.get("usage"))

chunks: list[str] = []
OpenAIChatGenerator(
    api_key=token,
    api_base_url=f"{url}/v1",
    model=model,
    generation_kwargs=limits,
    streaming_callback=lambda chunk: chunks.append(chunk.content),
).run(question)
print("streaming ", len(chunks), "chunks:", "".join(chunks).strip())

os.environ["ANTHROPIC_BASE_URL"] = url
reply = AnthropicChatGenerator(api_key=token, model=model, generation_kwargs=limits).run(question)
print("anthropic ", reply["replies"][0].text, reply["replies"][0].meta.get("usage"))
