"""MODULE_CONTRACT: llm/client.py
PURPOSE: the only point that calls LLM models through llama.cpp's OpenAI-compatible API.
LINKS: DESIGN §8.3, ADR-0014, ADR-0005, llm.schema.strict_json_schema, config.ModelsConfig.for_stage
INVARIANTS: no other module calls the OpenAI API; per-stage settings (model, temperature, max_tokens,
    reasoning_effort when set, concurrency) come from ModelsConfig.for_stage.
KEYWORDS: LLMClient, structured, json_schema, retries, concurrency, reasoning_effort, embeddings, call log
"""

from __future__ import annotations

import asyncio
import time
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any, Protocol, TypeVar

from openai import AsyncOpenAI, OpenAIError
from pydantic import BaseModel, ValidationError

from newsagg.config import ModelsConfig, ResolvedStageConfig
from newsagg.llm.schema import strict_json_schema
from newsagg.logging_setup import log_event

T = TypeVar("T", bound=BaseModel)

EMBEDDING_BATCH = 32


@dataclass
class LlmCallRecord:
    """PURPOSE: one row of the LLM call log - one attempt, successful or failed.
    INVARIANTS: `request` holds messages, temperature and max_tokens; `response` is None when the call
        produced no answer, and `error` holds the repr of the exception on a failed attempt.
    """

    stage: str
    model: str
    prompt_version: str | None
    latency_ms: int
    request: dict[str, Any]
    response: str | None
    error: str | None
    input_tokens: int | None = None
    output_tokens: int | None = None


class CallLogger(Protocol):
    """PURPOSE: sink for LlmCallRecord, one call per attempt; see `LLMClient._log`."""

    def log(self, record: LlmCallRecord) -> None: ...


class LLMError(RuntimeError):
    """PURPOSE: the model gave no valid answer after all attempts (the last error is chained as cause)."""


class LLMClient:
    """PURPOSE: async LLM client with per-stage settings, validated structured output, retries and call log.
    INVARIANTS: create it inside the event loop where it is used (asyncio objects are bound to that loop);
        concurrency per stage is capped by a semaphore sized from the stage config (at least 1), created on
        the first call of that stage; the SDK's own retries are off (max_retries=0), so retries happen only
        in `_complete`.
    """

    def __init__(self, cfg: ModelsConfig, *, call_logger: CallLogger | None = None) -> None:
        self._cfg = cfg
        self._client = AsyncOpenAI(
            base_url=cfg.base_url, api_key=cfg.api_key, timeout=cfg.request_timeout_sec, max_retries=0
        )
        embedding_url, embedding_key = cfg.embedding_endpoint
        self._embedding_client = self._client
        if (embedding_url, embedding_key) != (cfg.base_url, cfg.api_key):
            self._embedding_client = AsyncOpenAI(
                base_url=embedding_url, api_key=embedding_key, timeout=cfg.request_timeout_sec, max_retries=0
            )
        self._journal = call_logger
        self._semaphores: dict[str, asyncio.Semaphore] = {}

    async def __aenter__(self) -> LLMClient:
        return self

    async def __aexit__(self, *_exc: object) -> None:
        await self.close()

    async def close(self) -> None:
        try:
            await self._client.close()
        finally:
            if self._embedding_client is not self._client:
                await self._embedding_client.close()

    def stage_config(self, stage: str) -> ResolvedStageConfig:
        return self._cfg.for_stage(stage)

    async def structured(
        self,
        stage: str,
        *,
        system: str,
        user: str,
        schema: type[T],
        prompt_version: str | None = None,
        json_schema: dict[str, Any] | None = None,
    ) -> T:
        """PURPOSE: one request whose answer must be a valid instance of `schema`.
        INVARIANTS: the request carries a strict json_schema response_format; the answer is validated by
            `schema` on every attempt, so a non-matching answer triggers a retry, not a return; exceptions
            other than OpenAIError, ValidationError and ValueError are not retried and propagate as is.
        RATIONALE: the schema is sent to the model as its answer format, so field descriptions are part
            of the model's instruction (see llm/schemas.py). The validated answer is parsed a second time
            into the typed object (`model_validate_json`) so the caller receives an instance of `schema`.

        Args:
            stage: stage name - selects the model and its parameters.
            system: system prompt (the fixed part goes first, for the prompt prefix cache).
            user: user message (the data).
            schema: pydantic model of the answer; the answer is validated against it.
            prompt_version: prompt version written to the call log.
            json_schema: a ready schema used instead of the one generated from `schema`
                (for example with dynamic enums - `llm.schemas.match_decision_schema`); the answer is
                still validated by `schema`.

        Returns:
            The validated `schema` instance.

        Raises:
            LLMError: no valid answer after `max_retries + 1` attempts.
        """
        # START_BLOCK: request_and_validate
        sc = self.stage_config(stage)
        response_format = {
            "type": "json_schema",
            "json_schema": {
                "name": schema.__name__,
                "strict": True,
                "schema": json_schema or strict_json_schema(schema),
            },
        }
        content = await self._complete(
            stage, sc, system, user, prompt_version, response_format=response_format, validator=schema
        )
        # END_BLOCK: request_and_validate
        return schema.model_validate_json(content)

    async def text(self, stage: str, *, system: str, user: str, prompt_version: str | None = None) -> str:
        """PURPOSE: one request with a free-text answer (no schema validation of the content).
        INVARIANTS: same retry policy as `structured`; a truncated answer (finish_reason length) counts
            as a failed attempt.
        """
        sc = self.stage_config(stage)
        return await self._complete(stage, sc, system, user, prompt_version)

    async def embed(self, texts: Sequence[str]) -> list[list[float]]:
        """PURPOSE: embedding vectors of texts with the `embedding_model`, sent in batches of EMBEDDING_BATCH.
        INVARIANTS: returns one vector per input text, in input order; calls are serialized by a semaphore
            of size 1 stored under the key "embeddings" in the same per-stage semaphore dict as the stages;
            a malformed batch is rejected before any vectors are returned; API errors propagate.
        """
        vectors: list[list[float]] = []
        for start in range(0, len(texts), EMBEDDING_BATCH):
            batch = list(texts[start : start + EMBEDDING_BATCH])
            async with self._semaphore("embeddings", 1):
                resp = await self._embedding_client.embeddings.create(
                    model=self._cfg.embedding_model, input=batch, encoding_format="float"
                )
            ordered = sorted(resp.data, key=lambda item: item.index)
            if [item.index for item in ordered] != list(range(len(batch))):
                raise LLMError("llama.cpp вернул неверный набор индексов эмбеддингов")
            for item in ordered:
                if len(item.embedding) != self._cfg.embedding_dim:
                    raise LLMError(
                        f"llama.cpp вернул эмбеддинг из {len(item.embedding)} чисел, "
                        f"ожидалось {self._cfg.embedding_dim}. Проверьте модель эмбеддингов."
                    )
                vectors.append(item.embedding)
        return vectors

    # --- internal ---

    def _semaphore(self, stage: str, concurrency: int) -> asyncio.Semaphore:
        if stage not in self._semaphores:
            self._semaphores[stage] = asyncio.Semaphore(max(1, concurrency))
        return self._semaphores[stage]

    async def _complete(
        self,
        stage: str,
        sc: ResolvedStageConfig,
        system: str,
        user: str,
        prompt_version: str | None,
        *,
        response_format: dict[str, Any] | None = None,
        validator: type[BaseModel] | None = None,
    ) -> str:
        """PURPOSE: run one request with retries and return the raw answer text.
        INVARIANTS: makes at most `max_retries + 1` attempts; the stage semaphore is held only around the API
            call; every attempt is written to the call log; a successful answer is returned already validated
            by `validator`, if given.
        RATIONALE: backoff gives a recovering llama.cpp server time before the next HTTP request.
        Raises:
            LLMError: no valid answer after all attempts; the last error is the cause.
        """
        # START_BLOCK: build_request
        messages = [{"role": "system", "content": system}, {"role": "user", "content": user}]
        extra_body = {"reasoning_effort": sc.reasoning_effort} if sc.reasoning_effort else None
        request_log = {"messages": messages, "temperature": sc.temperature, "max_tokens": sc.max_tokens}
        last_error: Exception | None = None
        # END_BLOCK: build_request

        # START_BLOCK: attempt_loop
        for attempt in range(self._cfg.max_retries + 1):
            started = time.perf_counter()
            content: str | None = None
            usage: Any = None
            try:
                async with self._semaphore(stage, sc.concurrency):
                    kwargs: dict[str, Any] = {
                        "model": sc.model,
                        "messages": messages,
                        "temperature": sc.temperature,
                        "max_tokens": sc.max_tokens,
                        "extra_body": extra_body,
                    }
                    if response_format is not None:
                        kwargs["response_format"] = response_format
                    resp = await self._client.chat.completions.create(**kwargs)
                usage = resp.usage
                content = resp.choices[0].message.content or ""
                if resp.choices[0].finish_reason == "length":
                    raise ValueError("ответ обрезан по max_tokens")
                if validator is not None:
                    validator.model_validate_json(content)
                self._log(stage, sc, prompt_version, started, request_log, content, None, usage)
                return content
            except (OpenAIError, ValidationError, ValueError) as exc:
                last_error = exc
                self._log(stage, sc, prompt_version, started, request_log, content, repr(exc), usage)
                # RATIONALE: only exc_type goes to the event and no traceback is written - the text of
                # ValidationError and of an API error may hold a fragment of the model answer
                log_event(
                    "llm_attempt_failed",
                    fn="_complete",
                    block="attempt_loop",
                    level="WARNING",
                    stage=stage,
                    attempt=attempt + 1,
                    exc_type=type(exc).__name__,
                )
                if attempt < self._cfg.max_retries:
                    await asyncio.sleep(min(2**attempt, 10))
        # END_BLOCK: attempt_loop

        raise LLMError(f"Стадия {stage}: не удалось получить валидный ответ модели") from last_error

    def _log(
        self,
        stage: str,
        sc: ResolvedStageConfig,
        prompt_version: str | None,
        started: float,
        request: dict[str, Any],
        response: str | None,
        error: str | None,
        usage: Any,
    ) -> None:
        if self._journal is None:
            return
        self._journal.log(
            LlmCallRecord(
                stage=stage,
                model=sc.model,
                prompt_version=prompt_version,
                latency_ms=int((time.perf_counter() - started) * 1000),
                request=request,
                response=response,
                error=error,
                input_tokens=getattr(usage, "prompt_tokens", None),
                output_tokens=getattr(usage, "completion_tokens", None),
            )
        )
