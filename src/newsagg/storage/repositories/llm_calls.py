"""MODULE_CONTRACT: storage/repositories/llm_calls.py
PURPOSE: writes the LLM call journal to the DB - the storage implementation of llm.client.CallLogger
LINKS: llm.client.CallLogger, llm.client.LlmCallRecord, storage.models.LlmCall, DESIGN §8.3
KEYWORDS: llm_calls, journal, CallLogger, latency, tokens, run_id
"""

from __future__ import annotations

from newsagg.llm.client import LlmCallRecord
from newsagg.logging_setup import log_event
from newsagg.storage.db import Database
from newsagg.storage.models import LlmCall


class DbCallLogger:
    """PURPOSE: CallLogger that writes every LLM call to `llm_calls` in its own short transaction.
    INVARIANTS: a failure to write is logged and never raised to the caller.
    """

    def __init__(self, db: Database, run_id: int | None) -> None:
        self._db = db
        self._run_id = run_id

    def log(self, record: LlmCallRecord) -> None:
        """PURPOSE: append one LLM call record, in a new session of its own.
        INVARIANTS: catches Exception only (a BaseException propagates); a failure is written as ERROR event
            `llm_call_log_failed` with stage and exc_type only - no traceback and no exception text, because
            the SQL error repeats the request and the response (prompt and model answer).
        RATIONALE: the call journal must never break processing.
        """
        # START_BLOCK: write_call
        try:
            with self._db.session() as s:
                s.add(
                    LlmCall(
                        run_id=self._run_id,
                        stage=record.stage,
                        model=record.model,
                        prompt_version=record.prompt_version,
                        input_tokens=record.input_tokens,
                        output_tokens=record.output_tokens,
                        latency_ms=record.latency_ms,
                        request=record.request,
                        response=record.response,
                        error=record.error,
                    )
                )
        except Exception as exc:  # the journal must never break processing
            log_event(
                "llm_call_log_failed",
                fn="log",
                block="write_call",
                level="ERROR",
                stage=record.stage,
                exc_type=type(exc).__name__,
            )
        # END_BLOCK: write_call
