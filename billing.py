"""Per-agent token billing listener for CrewAI.

Subscribes to LLMCallCompletedEvent and ships one CloudEvent per token bucket
(input + output) to Kong Konnect Metering & Billing.
"""

from __future__ import annotations

import logging
import os
import uuid
from datetime import datetime, timezone
from typing import Any

import httpx
from crewai.events import BaseEventListener, LLMCallCompletedEvent

logger = logging.getLogger(__name__)

EVENT_TYPE = "crewai.llm_call"
CLOUDEVENTS_SPEC_VERSION = "1.0"


class KongBillingListener(BaseEventListener):
    """Forwards CrewAI LLM token usage to Kong M&B as CloudEvents.

    One LLM call produces two events: one for prompt (input) tokens and
    one for completion (output) tokens. Both carry the agent_role so the
    meter can group spend per agent in the crew.
    """

    def __init__(
        self,
        ingest_url: str,
        api_key: str,
        subject: str,
        source: str = "crewai-research-crew",
        timeout: float = 5.0,
    ) -> None:
        self.ingest_url = ingest_url
        self.subject = subject
        self.source = source
        self._client = httpx.Client(
            headers={
                "Authorization": f"Bearer {api_key}",
                "Content-Type": "application/cloudevents+json",
            },
            timeout=timeout,
        )
        self.events_sent = 0
        self.tokens_by_agent: dict[str, dict[str, int]] = {}
        super().__init__()

    def setup_listeners(self, crewai_event_bus: Any) -> None:
        @crewai_event_bus.on(LLMCallCompletedEvent)
        def handle_llm_call(_source: Any, event: LLMCallCompletedEvent) -> None:
            self._record(event)

    def _record(self, event: LLMCallCompletedEvent) -> None:
        usage = event.usage or {}
        agent_role = getattr(event, "agent_role", None) or "unknown"
        model = event.model or "unknown"
        call_id = event.call_id

        prompt_tokens = int(usage.get("prompt_tokens", 0) or 0)
        completion_tokens = int(usage.get("completion_tokens", 0) or 0)

        bucket = self.tokens_by_agent.setdefault(
            agent_role, {"input": 0, "output": 0}
        )

        if prompt_tokens:
            self._emit(call_id, agent_role, model, "input", prompt_tokens)
            bucket["input"] += prompt_tokens

        if completion_tokens:
            self._emit(call_id, agent_role, model, "output", completion_tokens)
            bucket["output"] += completion_tokens

    def _emit(
        self,
        call_id: str,
        agent_role: str,
        model: str,
        token_type: str,
        tokens: int,
    ) -> None:
        payload = {
            "specversion": CLOUDEVENTS_SPEC_VERSION,
            "id": f"{call_id}-{token_type}-{uuid.uuid4().hex[:8]}",
            "source": self.source,
            "type": EVENT_TYPE,
            "subject": self.subject,
            "time": datetime.now(timezone.utc).isoformat(),
            "datacontenttype": "application/json",
            "data": {
                "tokens": tokens,
                "type": token_type,
                "agent_role": agent_role,
                "model": model,
                "call_id": call_id,
            },
        }

        try:
            response = self._client.post(self.ingest_url, json=payload)
            response.raise_for_status()
            self.events_sent += 1
        except httpx.HTTPError as exc:
            logger.warning(
                "Kong M&B ingest failed for %s (%s tokens): %s",
                agent_role,
                tokens,
                exc,
            )

    def close(self) -> None:
        self._client.close()

    def summary(self) -> str:
        lines = ["Per-agent token usage:"]
        for role, counts in self.tokens_by_agent.items():
            total = counts["input"] + counts["output"]
            lines.append(
                f"  {role:25s}  input={counts['input']:6d}  "
                f"output={counts['output']:6d}  total={total:6d}"
            )
        lines.append(f"Events sent to Kong M&B: {self.events_sent}")
        return "\n".join(lines)


def from_env() -> KongBillingListener:
    ingest_url = os.environ["KONG_INGEST_URL"]
    api_key = os.environ["KONG_PAT"]
    subject = os.environ.get("CUSTOMER_ID", "acme")
    source = os.environ.get("EVENT_SOURCE", "crewai-research-crew")
    return KongBillingListener(
        ingest_url=ingest_url,
        api_key=api_key,
        subject=subject,
        source=source,
    )
