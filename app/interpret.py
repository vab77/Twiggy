"""Optional food-language interpretation for requests the local planner cannot resolve."""

import json
import logging
import os
from dataclasses import dataclass
from urllib.parse import urlsplit

import httpx
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from .language import CUISINES, FOOD

logger = logging.getLogger(__name__)


class Suggestion(BaseModel):
    model_config = ConfigDict(extra="forbid")
    dish: str = Field(default="", max_length=80)
    cuisine: str = Field(default="", max_length=40)


class OpenAIUnavailable(RuntimeError):
    pass


@dataclass(frozen=True)
class ModelInterpretation:
    suggestion: str | None
    prompt_tokens: int
    completion_tokens: int


def model_enabled() -> bool:
    return bool(os.getenv("OPENAI_API_KEY", "").strip())


async def interpret(message: str) -> ModelInterpretation:
    """Return only an allowlisted food phrase that needs explicit approval."""
    key = os.getenv("OPENAI_API_KEY")
    model = os.getenv("OPENAI_MODEL", "gpt-4o-mini")
    url = os.getenv("OPENAI_BASE_URL", "https://api.openai.com/v1").rstrip("/")
    if not key:
        raise OpenAIUnavailable("Set OPENAI_API_KEY to use Genie.")
    if urlsplit(url).scheme != "https":
        raise OpenAIUnavailable("OPENAI_BASE_URL must use HTTPS.")
    prompt = (
        "Map the user's food preference to a dish or cuisine they might mean. "
        "If unclear return empty strings. Return JSON with only dish and cuisine strings. "
        "Use only dish words from "
        + ", ".join(sorted(FOOD))
        + ". Allowed cuisines: "
        + ", ".join(sorted(set(CUISINES.values())))
        + "."
    )
    try:
        async with httpx.AsyncClient(timeout=8, follow_redirects=False) as client:
            response = await client.post(
                url + "/chat/completions",
                headers={"Authorization": "Bearer " + key},
                json={
                    "model": model,
                    "max_tokens": 80,
                    "temperature": 0,
                    "response_format": {"type": "json_object"},
                    "messages": [
                        {"role": "system", "content": prompt},
                        {"role": "user", "content": message[:1500]},
                    ],
                },
            )
            response.raise_for_status()
            payload = response.json()
            data = payload["choices"][0]["message"]["content"]
            result = Suggestion.model_validate(json.loads(data))
            usage = payload.get("usage", {})
        dish = result.dish.strip().lower()
        if dish and all(w in FOOD for w in dish.split()):
            suggestion = dish
        else:
            suggestion = next((c for c in CUISINES.values() if c.lower() == result.cuisine.lower()), None)
        return ModelInterpretation(
            suggestion,
            int(usage.get("prompt_tokens", 0)),
            int(usage.get("completion_tokens", 0)),
        )
    except (httpx.HTTPError, ValueError, TypeError, IndexError, KeyError, ValidationError) as exc:
        logger.warning("Food interpretation unavailable")
        raise OpenAIUnavailable("OpenAI is unavailable. Check OPENAI_API_KEY and try again.") from exc
