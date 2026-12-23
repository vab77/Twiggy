"""Optional language model for clarifying unrecognised food searches."""

import json
import logging
import os
from urllib.parse import urlsplit

import httpx
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from .language import CUISINES, FOOD

logger = logging.getLogger(__name__)


class Suggestion(BaseModel):
    model_config = ConfigDict(extra="forbid")
    dish: str = Field(default="", max_length=80)
    cuisine: str = Field(default="", max_length=40)


def configured() -> bool:
    return bool(os.getenv("GENIE_MODEL_KEY") and os.getenv("GENIE_MODEL"))


async def interpret(message: str) -> str | None:
    """Return only an allowlisted food phrase that needs explicit approval."""
    key = os.getenv("GENIE_MODEL_KEY")
    model = os.getenv("GENIE_MODEL")
    url = os.getenv("GENIE_MODEL_BASE_URL", "https://api.openai.com/v1").rstrip("/")
    if not key or not model or urlsplit(url).scheme != "https":
        return None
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
            data = response.json()["choices"][0]["message"]["content"]
            result = Suggestion.model_validate(json.loads(data))
        dish = result.dish.strip().lower()
        if dish and all(w in FOOD for w in dish.split()):
            return dish
        return next((c for c in CUISINES.values() if c.lower() == result.cuisine.lower()), None)
    except (httpx.HTTPError, ValueError, TypeError, IndexError, KeyError, ValidationError):
        logger.warning("Food interpretation unavailable")
        return None
