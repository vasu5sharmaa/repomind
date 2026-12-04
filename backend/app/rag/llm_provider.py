"""Optional, strictly local-only Ollama LLM provider using httpx with resilient fallback errors."""

import json
import logging
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Protocol

import httpx

from app.core.config import Settings, validate_local_ollama_url
from app.core.exceptions import InvalidLlmEndpointError, RagRetrievalError
from app.rag.context_builder import (
    BuiltRagContext,
    extract_verified_citation_ids,
    sanitize_untrusted_repo_text,
)
from app.services.github_client import sanitize_error_message

logger = logging.getLogger(__name__)

_MAX_RAW_HTTP_BODY_BYTES = 262_144  # 256 KiB hard cap on local JSON HTTP payloads


@dataclass(frozen=True, slots=True)
class OllamaStatus:
    """Non-blocking status probe result for the configured local Ollama server."""

    enabled: bool
    available: bool
    base_url: str
    model: str
    model_present: bool | None
    reason: str | None = None


@dataclass(frozen=True, slots=True)
class LlmGenerationResult:
    """Outcome of an optional local LLM synthesis attempt."""

    success: bool
    answer_text: str | None
    referenced_evidence_ids: tuple[str, ...]
    model_name: str
    failure_category: str | None = None
    error_detail: str | None = None


class LlmAnswerProvider(Protocol):
    """Protocol for optional local LLM backends (never required by RepoMind)."""

    def check_availability(self) -> OllamaStatus:
        """Probe whether the configured local LLM backend and model are reachable."""

    def generate_answer(
        self,
        *,
        question: str,
        context: BuiltRagContext,
        history_messages: Sequence[dict[str, str]] = (),
    ) -> LlmGenerationResult:
        """Generate a grounded answer citing only [E#] evidence IDs or return a failure."""


def _sanitize_history_messages(
    history_messages: Sequence[dict[str, str]],
    *,
    max_turns: int,
    max_chars: int,
) -> list[dict[str, str]]:
    """Keep bounded sanitized prior user/assistant messages; never permit system role."""
    if max_turns <= 0 or max_chars <= 0 or not history_messages:
        return []

    kept: list[dict[str, str]] = []
    remaining_chars = max_chars
    recent = list(history_messages)[-max_turns:]

    for item in recent:
        role = item.get("role")
        content = item.get("content", "")
        if role not in {"user", "assistant"} or not isinstance(content, str):
            continue
        cleaned = sanitize_untrusted_repo_text(content).strip()
        if not cleaned:
            continue
        if len(cleaned) > remaining_chars:
            if remaining_chars < 32:
                break
            cleaned = f"{cleaned[: remaining_chars - 3]}..."
        kept.append({"role": role, "content": cleaned})
        remaining_chars -= len(cleaned)
        if remaining_chars <= 0:
            break
    return kept


class OllamaLlmProvider:
    """Local-only Ollama /api/chat provider with strict timeout, proxy, and citation controls."""

    def __init__(
        self,
        settings: Settings,
        *,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        self.settings = settings
        self._transport = transport

    def _validated_base_url(self) -> str:
        return validate_local_ollama_url(
            self.settings.ollama_base_url,
            allowed_ports=self.settings.ollama_allowed_ports,
        )

    def _build_client(self, *, read_timeout: float | None = None) -> httpx.Client:
        connect_t = self.settings.ollama_connect_timeout_seconds
        default_read_t = self.settings.ollama_read_timeout_seconds
        read_t = read_timeout if read_timeout is not None else default_read_t
        timeout = httpx.Timeout(
            connect=connect_t,
            read=read_t,
            write=connect_t,
            pool=connect_t,
        )
        client_kwargs: dict[str, object] = {
            "timeout": timeout,
            "follow_redirects": False,
            "trust_env": False,
        }
        if self._transport is not None:
            client_kwargs["transport"] = self._transport
        return httpx.Client(**client_kwargs)  # type: ignore[arg-type]

    def check_availability(self) -> OllamaStatus:
        """Check local Ollama reachability and model availability only when invoked."""
        if not self.settings.ollama_enabled:
            return OllamaStatus(
                enabled=False,
                available=False,
                base_url=self.settings.ollama_base_url,
                model=self.settings.ollama_model,
                model_present=None,
                reason="ollama_disabled",
            )

        try:
            base_url = self._validated_base_url()
        except InvalidLlmEndpointError as exc:
            return OllamaStatus(
                enabled=True,
                available=False,
                base_url="<invalid>",
                model=self.settings.ollama_model,
                model_present=False,
                reason=sanitize_error_message(exc.message),
            )

        tags_url = f"{base_url}/api/tags"
        try:
            with self._build_client(
                read_timeout=min(self.settings.ollama_read_timeout_seconds, 3.0)
            ) as client:
                response = client.get(tags_url)
        except httpx.TimeoutException:
            return OllamaStatus(
                enabled=True,
                available=False,
                base_url=base_url,
                model=self.settings.ollama_model,
                model_present=None,
                reason="ollama_timeout",
            )
        except httpx.HTTPError:
            return OllamaStatus(
                enabled=True,
                available=False,
                base_url=base_url,
                model=self.settings.ollama_model,
                model_present=None,
                reason="ollama_unavailable",
            )

        if 300 <= response.status_code < 400 or response.status_code >= 400:
            return OllamaStatus(
                enabled=True,
                available=False,
                base_url=base_url,
                model=self.settings.ollama_model,
                model_present=None,
                reason="ollama_http_error",
            )

        if len(response.content) > _MAX_RAW_HTTP_BODY_BYTES:
            return OllamaStatus(
                enabled=True,
                available=True,
                base_url=base_url,
                model=self.settings.ollama_model,
                model_present=None,
                reason="ollama_invalid_response",
            )

        try:
            payload = response.json()
        except (ValueError, json.JSONDecodeError):
            return OllamaStatus(
                enabled=True,
                available=True,
                base_url=base_url,
                model=self.settings.ollama_model,
                model_present=None,
                reason="ollama_invalid_response",
            )

        if not isinstance(payload, dict) or not isinstance(payload.get("models"), list):
            return OllamaStatus(
                enabled=True,
                available=True,
                base_url=base_url,
                model=self.settings.ollama_model,
                model_present=None,
                reason="ollama_invalid_response",
            )

        target_model = self.settings.ollama_model
        names = {
            str(entry.get("name", ""))
            for entry in payload["models"]
            if isinstance(entry, dict)
        }
        present = target_model in names or f"{target_model}:latest" in names
        return OllamaStatus(
            enabled=True,
            available=True,
            base_url=base_url,
            model=target_model,
            model_present=present,
            reason=None if present else "ollama_model_missing",
        )

    def _build_chat_messages(
        self,
        *,
        question: str,
        context: BuiltRagContext,
        history_messages: Sequence[dict[str, str]],
    ) -> list[dict[str, str]]:
        """Assemble system, optional history, untrusted evidence, and question messages."""
        system_msg = context.prompt_messages[0]
        evidence_msg = context.prompt_messages[1]
        if system_msg.get("role") != "system" or evidence_msg.get("role") != "user":
            raise RagRetrievalError("Phase 2 prompt_messages must preserve system/user separation.")

        messages: list[dict[str, str]] = [{"role": "system", "content": system_msg["content"]}]
        messages.extend(
            _sanitize_history_messages(
                history_messages,
                max_turns=self.settings.rag_max_history_turns,
                max_chars=self.settings.rag_max_history_chars,
            )
        )
        messages.append({"role": "user", "content": evidence_msg["content"]})

        safe_question = sanitize_untrusted_repo_text(question.strip())
        messages.append(
            {
                "role": "user",
                "content": (
                    "Answer the following question strictly using the untrusted repository "
                    "evidence provided above. Cite ONLY valid evidence IDs such as [E1] and "
                    "never invent file paths or line numbers.\n"
                    f"Question: {safe_question}"
                ),
            }
        )
        return messages

    def generate_answer(
        self,
        *,
        question: str,
        context: BuiltRagContext,
        history_messages: Sequence[dict[str, str]] = (),
    ) -> LlmGenerationResult:
        """Call local Ollama /api/chat cleanly, returning failure category on any issue."""
        model_name = self.settings.ollama_model

        if not self.settings.ollama_enabled:
            return LlmGenerationResult(
                success=False,
                answer_text=None,
                referenced_evidence_ids=(),
                model_name=model_name,
                failure_category="ollama_disabled",
                error_detail="Local Ollama provider is disabled by configuration.",
            )

        base_url = self._validated_base_url()
        messages = self._build_chat_messages(
            question=question,
            context=context,
            history_messages=history_messages,
        )

        num_predict = max(128, min(self.settings.ollama_max_response_chars // 3, 2048))
        payload = {
            "model": model_name,
            "messages": messages,
            "stream": False,
            "options": {
                "temperature": self.settings.ollama_temperature,
                "num_ctx": self.settings.ollama_num_ctx,
                "num_predict": num_predict,
            },
        }
        chat_url = f"{base_url}/api/chat"

        try:
            with self._build_client() as client:
                response = client.post(chat_url, json=payload)
        except httpx.TimeoutException as exc:
            logger.warning("Local Ollama request timed out for model %s", model_name)
            return LlmGenerationResult(
                success=False,
                answer_text=None,
                referenced_evidence_ids=(),
                model_name=model_name,
                failure_category="ollama_timeout",
                error_detail=sanitize_error_message(f"Local Ollama timed out: {exc}"),
            )
        except httpx.RequestError as exc:
            logger.warning("Local Ollama connection unavailable for model %s", model_name)
            return LlmGenerationResult(
                success=False,
                answer_text=None,
                referenced_evidence_ids=(),
                model_name=model_name,
                failure_category="ollama_unavailable",
                error_detail=sanitize_error_message(f"Local Ollama unavailable: {exc}"),
            )

        if 300 <= response.status_code < 400:
            logger.warning(
                "Rejected unexpected redirect status %d from Ollama",
                response.status_code,
            )
            return LlmGenerationResult(
                success=False,
                answer_text=None,
                referenced_evidence_ids=(),
                model_name=model_name,
                failure_category="ollama_http_error",
                error_detail=f"Unexpected HTTP redirect ({response.status_code}) rejected.",
            )

        if response.status_code == 404:
            return LlmGenerationResult(
                success=False,
                answer_text=None,
                referenced_evidence_ids=(),
                model_name=model_name,
                failure_category="ollama_model_missing",
                error_detail=f"Configured Ollama model '{model_name}' was not found (HTTP 404).",
            )

        if response.status_code >= 400:
            return LlmGenerationResult(
                success=False,
                answer_text=None,
                referenced_evidence_ids=(),
                model_name=model_name,
                failure_category="ollama_http_error",
                error_detail=f"Local Ollama returned HTTP {response.status_code}.",
            )

        if len(response.content) > _MAX_RAW_HTTP_BODY_BYTES:
            return LlmGenerationResult(
                success=False,
                answer_text=None,
                referenced_evidence_ids=(),
                model_name=model_name,
                failure_category="ollama_invalid_response",
                error_detail="Ollama HTTP response exceeded maximum allowed payload size.",
            )

        try:
            data = response.json()
        except (ValueError, json.JSONDecodeError):
            return LlmGenerationResult(
                success=False,
                answer_text=None,
                referenced_evidence_ids=(),
                model_name=model_name,
                failure_category="ollama_invalid_response",
                error_detail="Ollama returned invalid JSON.",
            )

        if not isinstance(data, dict):
            return LlmGenerationResult(
                success=False,
                answer_text=None,
                referenced_evidence_ids=(),
                model_name=model_name,
                failure_category="ollama_invalid_response",
                error_detail="Ollama response JSON must be an object.",
            )

        if isinstance(data.get("error"), str):
            err_msg = sanitize_error_message(data["error"])
            if "not found" in err_msg.lower():
                return LlmGenerationResult(
                    success=False,
                    answer_text=None,
                    referenced_evidence_ids=(),
                    model_name=model_name,
                    failure_category="ollama_model_missing",
                    error_detail=f"Ollama reported missing model: {err_msg}",
                )
            return LlmGenerationResult(
                success=False,
                answer_text=None,
                referenced_evidence_ids=(),
                model_name=model_name,
                failure_category="ollama_http_error",
                error_detail=f"Ollama error: {err_msg}",
            )

        message_obj = data.get("message")
        if not isinstance(message_obj, dict):
            return LlmGenerationResult(
                success=False,
                answer_text=None,
                referenced_evidence_ids=(),
                model_name=model_name,
                failure_category="ollama_invalid_response",
                error_detail="Ollama response omitted 'message' object.",
            )

        content = message_obj.get("content")
        if not isinstance(content, str) or not content.strip():
            return LlmGenerationResult(
                success=False,
                answer_text=None,
                referenced_evidence_ids=(),
                model_name=model_name,
                failure_category="ollama_invalid_response",
                error_detail="Ollama returned empty response content.",
            )

        trimmed_content = content.strip()
        if len(trimmed_content) > self.settings.ollama_max_response_chars:
            return LlmGenerationResult(
                success=False,
                answer_text=None,
                referenced_evidence_ids=(),
                model_name=model_name,
                failure_category="ollama_invalid_response",
                error_detail="Ollama response exceeded ollama_max_response_chars limit.",
            )

        try:
            ref_ids = extract_verified_citation_ids(
                trimmed_content,
                context.citation_map,
                reject_unknown=True,
            )
        except RagRetrievalError as exc:
            return LlmGenerationResult(
                success=False,
                answer_text=None,
                referenced_evidence_ids=(),
                model_name=model_name,
                failure_category="ollama_invalid_response",
                error_detail=sanitize_error_message(exc.message),
            )

        return LlmGenerationResult(
            success=True,
            answer_text=trimmed_content,
            referenced_evidence_ids=tuple(ref_ids),
            model_name=model_name,
            failure_category=None,
            error_detail=None,
        )
