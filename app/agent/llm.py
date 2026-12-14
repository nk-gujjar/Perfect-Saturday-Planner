"""Async LangChain ChatCohere LLM client wrapper with structured output support."""

import json
import re
from typing import Any, Dict, Optional, Type, TypeVar

from langchain_cohere import ChatCohere
from langchain_core.messages import HumanMessage, SystemMessage
from pydantic import BaseModel

from app.config import get_settings

T = TypeVar("T", bound=BaseModel)


def get_chat_cohere(temperature: float = 0.0) -> Optional[ChatCohere]:
    """Instantiate a configured LangChain ChatCohere model, or None if key is missing."""
    settings = get_settings()
    api_key = settings.effective_cohere_api_key
    if not api_key:
        return None

    return ChatCohere(
        model=settings.effective_cohere_model,
        cohere_api_key=api_key,
        temperature=temperature,
        timeout_seconds=int(max(5, settings.external_api_timeout * 2)),
    )


def _extract_json_block(text: str) -> Optional[Dict[str, Any]]:
    """Strip markdown code fences if present and parse JSON object."""
    cleaned = text.strip()
    fence_match = re.search(r"```(?:json)?\s*(\{.*\})\s*```", cleaned, re.DOTALL)
    if fence_match:
        cleaned = fence_match.group(1)
    else:
        obj_match = re.search(r"\{.*\}", cleaned, re.DOTALL)
        if obj_match:
            cleaned = obj_match.group(0)
    try:
        parsed = json.loads(cleaned)
        return parsed if isinstance(parsed, dict) else None
    except json.JSONDecodeError:
        return None


async def invoke_structured_output(
    system_prompt: str,
    user_prompt: str,
    schema: Type[T],
    temperature: float = 0.0,
) -> Optional[T]:
    """Invoke ChatCohere and parse response into a Pydantic model, returning None on failure."""
    llm = get_chat_cohere(temperature=temperature)
    if llm is None:
        return None

    messages = [
        SystemMessage(content=system_prompt),
        HumanMessage(content=user_prompt),
    ]

    try:
        structured_llm = llm.with_structured_output(schema)
        result = await structured_llm.ainvoke(messages)
        if isinstance(result, schema):
            return result
        if isinstance(result, dict):
            return schema.model_validate(result)
    except Exception:
        pass

    # Fallback 1: json_mode with explicit JSON schema in prompt
    schema_json = json.dumps(schema.model_json_schema(), indent=2)
    json_messages = [
        SystemMessage(
            content=(
                f"{system_prompt}\n"
                f"Respond ONLY with a valid JSON object matching this JSON schema:\n{schema_json}"
            )
        ),
        HumanMessage(content=user_prompt),
    ]
    try:
        structured_json_llm = llm.with_structured_output(schema, method="json_mode")
        result = await structured_json_llm.ainvoke(json_messages)
        if isinstance(result, schema):
            return result
        if isinstance(result, dict):
            return schema.model_validate(result)
    except Exception:
        pass

    # Fallback 2: plain ChatCohere invoke + Pydantic validation
    try:
        raw_msg = await llm.ainvoke(json_messages)
        content = raw_msg.content if isinstance(raw_msg.content, str) else str(raw_msg.content)
        data = _extract_json_block(content)
        if data is not None:
            return schema.model_validate(data)
    except Exception:
        return None

    return None
