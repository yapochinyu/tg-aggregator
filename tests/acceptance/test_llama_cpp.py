"""PURPOSE: exercise the llama.cpp HTTP boundary and local launch with controlled responses."""

import json
from functools import partial
from pathlib import Path

import httpx
import pytest
from openai import AsyncOpenAI
from pydantic import BaseModel

from newsagg.config import ModelsConfig, load_settings
from newsagg.llm import client, llama_cpp


def test_local_environment_overrides_yaml_without_exposing_keys(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.delenv("TG_API_ID", raising=False)
    monkeypatch.delenv("TG_PROXY", raising=False)
    monkeypatch.delenv("NEWSAGG_EMBEDDING_API_KEY", raising=False)
    monkeypatch.setenv("NEWSAGG_LLM_API_KEY", "env-chat")
    (tmp_path / ".env").write_text(
        "TG_API_ID=\nTG_PROXY=socks5://127.0.0.1:10808\n"
        "NEWSAGG_LLM_API_KEY=dotenv-chat\nNEWSAGG_EMBEDDING_API_KEY=dotenv-embed\n",
        encoding="utf-8",
    )
    (tmp_path / "models.local.yaml").write_text(
        "base_url: http://localhost:8080/v1/\nembedding_base_url: http://localhost:8081/v1\n",
        encoding="utf-8",
    )
    settings = load_settings(tmp_path, tmp_path)
    assert settings.secrets.tg_api_id is None
    assert settings.app.telegram.proxy == "socks5://127.0.0.1:10808"
    assert settings.models.base_url == "http://localhost:8080/v1"
    assert settings.models.api_key == "env-chat"
    assert settings.models.embedding_endpoint == ("http://localhost:8081/v1", "dotenv-embed")
    assert all(value not in repr(settings) for value in ("env-chat", "dotenv-embed", "10808"))


class _StructuredAnswer(BaseModel):
    answer: str


async def test_structured_and_embeddings_on_separate_servers(monkeypatch: pytest.MonkeyPatch) -> None:
    cfg = ModelsConfig(embedding_base_url="http://127.0.0.1:8081/v1", embedding_api_key="embed")
    calls: list[tuple[str, str | None]] = []

    def respond(request: httpx.Request) -> httpx.Response:
        calls.append((str(request.url), request.headers.get("Authorization")))
        payload = json.loads(request.content)
        if request.url.path.endswith("/embeddings"):
            assert payload["model"] == cfg.embedding_model
            assert payload["encoding_format"] == "float"
            return httpx.Response(
                200,
                json={"data": [{"index": index, "embedding": [float(index)] * 1024} for index in (1, 0)]},
            )
        assert payload["model"] == cfg.chat_model
        assert payload["reasoning_effort"] == "none"
        assert payload["response_format"]["json_schema"]["schema"]["properties"]["answer"]["type"] == "string"
        return httpx.Response(
            200, json={"choices": [{"finish_reason": "stop", "message": {"content": '{"answer":"готово"}'}}]}
        )

    def api_client(**kwargs: str | float) -> AsyncOpenAI:
        http_client = httpx.AsyncClient(transport=httpx.MockTransport(respond))
        return AsyncOpenAI(**kwargs, http_client=http_client)  # type: ignore[arg-type]

    monkeypatch.setattr(client, "AsyncOpenAI", api_client)
    async with client.LLMClient(cfg) as llm:
        result = await llm.structured("labeling", system="Инструкция", user="Пост", schema=_StructuredAnswer)
        assert result.answer == "готово"
        assert await llm.embed(["первый", "второй"]) == [[0.0] * 1024, [1.0] * 1024]

    assert calls == [
        ("http://127.0.0.1:8080/v1/chat/completions", "Bearer llama.cpp"),
        ("http://127.0.0.1:8081/v1/embeddings", "Bearer embed"),
    ]


async def test_shared_router_requires_both_aliases(monkeypatch: pytest.MonkeyPatch) -> None:
    cfg = ModelsConfig()

    def respond(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/v1/models"
        return httpx.Response(200, json={"data": [{"id": cfg.chat_model}]})

    monkeypatch.setattr(
        httpx, "AsyncClient", partial(httpx.AsyncClient, transport=httpx.MockTransport(respond))
    )
    await llama_cpp.ensure_ready(cfg, chat_stage="interest")
    with pytest.raises(llama_cpp.LlamaCppUnavailableError, match=r"в /v1/models нет bge-m3"):
        await llama_cpp.ensure_ready(cfg)


async def test_prepare_starts_local_router_only_on_connection_error(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    (tmp_path / "models.local.yaml").write_text(
        "launch:\n  executable: llama-server.exe\n  models_preset: models.ini\n", encoding="utf-8"
    )
    settings = load_settings(tmp_path, tmp_path)
    (tmp_path / "llama-server.exe").touch()
    (tmp_path / "models.ini").touch()
    launches: list[list[str]] = []

    def respond(request: httpx.Request) -> httpx.Response:
        if not launches:
            raise httpx.ConnectError("refused", request=request)
        return httpx.Response(
            200, json={"data": [{"id": settings.models.chat_model}, {"id": settings.models.embedding_model}]}
        )

    monkeypatch.setattr(
        httpx, "AsyncClient", partial(httpx.AsyncClient, transport=httpx.MockTransport(respond))
    )
    monkeypatch.setattr(llama_cpp.subprocess, "Popen", lambda cmd, **_: launches.append(cmd))
    await llama_cpp.prepare_models(settings)
    await llama_cpp.prepare_models(settings)

    assert len(launches) == 1
    assert launches[0][:7] == [
        str(tmp_path / "llama-server.exe"),
        "--host",
        "127.0.0.1",
        "--port",
        "8080",
        "--models-preset",
        str(tmp_path / "models.ini"),
    ]
