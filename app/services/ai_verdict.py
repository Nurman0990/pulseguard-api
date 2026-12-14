import hashlib
import json
from decimal import Decimal
from typing import Literal

import httpx
import structlog
from pydantic import BaseModel
from redis.asyncio import Redis

from app.core.config import settings

logger = structlog.get_logger(__name__)

_AI_CACHE_PREFIX = "antifraud:ai_verdict:"
_AI_CACHE_TTL_SECONDS = 300


class AIVerdict(BaseModel):
    """Structured anti-fraud AI risk verdict."""

    risk_level: Literal["LOW", "MEDIUM", "HIGH", "CRITICAL"]
    summary: str
    triggered_rules: list[str]
    recommendation: str
    source: Literal["llm", "fallback"]


class AIVerdictService:
    """Generates structured AI risk verdicts with Redis caching and deterministic fallback."""

    def __init__(self, redis: Redis) -> None:
        self._redis = redis

    async def generate_verdict(
        self,
        *,
        amount: Decimal,
        currency: str,
        risk_score: int,
        triggered_rules: list[str],
    ) -> AIVerdict:
        """Return an LLM-generated verdict or an instant deterministic fallback."""
        cache_key = self._build_cache_key(
            amount=amount,
            currency=currency,
            risk_score=risk_score,
            triggered_rules=triggered_rules,
        )
        cached = await self._redis.get(cache_key)
        if cached is not None:
            try:
                return AIVerdict.model_validate_json(cached)
            except Exception:
                pass

        verdict: AIVerdict | None = None
        if settings.LLM_API_KEY:
            verdict = await self._call_llm(
                amount=amount,
                currency=currency,
                risk_score=risk_score,
                triggered_rules=triggered_rules,
            )

        if verdict is None:
            verdict = self._deterministic_fallback(
                amount=amount,
                currency=currency,
                risk_score=risk_score,
                triggered_rules=triggered_rules,
            )

        await self._redis.set(cache_key, verdict.model_dump_json(), ex=_AI_CACHE_TTL_SECONDS)
        return verdict

    async def _call_llm(
        self,
        *,
        amount: Decimal,
        currency: str,
        risk_score: int,
        triggered_rules: list[str],
    ) -> AIVerdict | None:
        prompt = (
            "Analyze this flagged payment and return ONLY valid JSON matching keys: "
            "risk_level (LOW|MEDIUM|HIGH|CRITICAL), summary (string), "
            "triggered_rules (list of strings), recommendation (string).\n"
            f"Amount: {amount:.2f} {currency}\n"
            f"Risk Score: {risk_score}/100\n"
            f"Triggered Rules: {', '.join(triggered_rules) or 'NONE'}"
        )
        headers = {
            "Authorization": f"Bearer {settings.LLM_API_KEY}",
            "Content-Type": "application/json",
        }
        body = {
            "model": settings.LLM_MODEL,
            "messages": [
                {
                    "role": "system",
                    "content": "You are a financial anti-fraud analyst. Respond strictly in JSON.",
                },
                {"role": "user", "content": prompt},
            ],
            "max_tokens": settings.LLM_MAX_TOKENS,
            "temperature": 0.1,
            "response_format": {"type": "json_object"},
        }

        try:
            async with httpx.AsyncClient(timeout=settings.LLM_TIMEOUT_SECONDS) as client:
                response = await client.post(settings.LLM_API_URL, headers=headers, json=body)
                response.raise_for_status()
                data = response.json()
                content = data["choices"][0]["message"]["content"]
                parsed = json.loads(content)
                return AIVerdict(
                    risk_level=parsed["risk_level"],
                    summary=str(parsed["summary"]),
                    triggered_rules=list(parsed.get("triggered_rules", triggered_rules)),
                    recommendation=str(parsed["recommendation"]),
                    source="llm",
                )
        except Exception:
            logger.warning("llm_verdict_failed_using_fallback", exc_info=True)
            return None

    @staticmethod
    def _deterministic_fallback(
        *,
        amount: Decimal,
        currency: str,
        risk_score: int,
        triggered_rules: list[str],
    ) -> AIVerdict:
        if risk_score >= 85:
            risk_level: Literal["LOW", "MEDIUM", "HIGH", "CRITICAL"] = "CRITICAL"
        elif risk_score >= 50:
            risk_level = "HIGH"
        elif risk_score >= 25:
            risk_level = "MEDIUM"
        else:
            risk_level = "LOW"

        rules_text = ", ".join(triggered_rules) if triggered_rules else "RISK_THRESHOLD_EXCEEDED"
        return AIVerdict(
            risk_level=risk_level,
            summary=(
                f"Transfer of {amount:.2f} {currency} flagged with risk score {risk_score}/100 "
                f"due to: {rules_text}."
            ),
            triggered_rules=list(triggered_rules),
            recommendation="Require hardware ECDSA biometric confirmation from paired device.",
            source="fallback",
        )

    @staticmethod
    def _build_cache_key(
        *,
        amount: Decimal,
        currency: str,
        risk_score: int,
        triggered_rules: list[str],
    ) -> str:
        raw = f"{amount:.2f}:{currency}:{risk_score}:{','.join(sorted(triggered_rules))}"
        digest = hashlib.sha256(raw.encode("utf-8")).hexdigest()[:24]
        return f"{_AI_CACHE_PREFIX}{digest}"
