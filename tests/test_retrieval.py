from datetime import UTC, date, datetime, timedelta

from newsagg.config import Settings
from newsagg.retrieval.hybrid import PageRetriever, build_fts_query, recency_weight, reciprocal_rank_fusion
from newsagg.storage.db import Database
from newsagg.storage.enums import PageForm
from newsagg.storage.repositories import PageRepository
from newsagg.storage.vectors import upsert_vector


def test_rrf_rewards_items_ranked_high_in_several_lists() -> None:
    scores = reciprocal_rank_fusion([[1, 2, 3], [3, 1]])
    assert scores[1] > scores[2]
    assert scores[3] > scores[2]


def test_recency_weight() -> None:
    assert recency_weight(0, 30) == 1.0
    assert abs(recency_weight(30, 30) - 0.5) < 1e-9
    assert recency_weight(5, 0) == 0.0


def test_build_fts_query() -> None:
    query = build_fts_query("ЕС утвердил 20-й пакет санкций, Jina v5")
    assert query is not None
    assert '"20-й"' in query
    assert '"v5"' in query
    assert '"санкц" *' in query
    assert '"jina" *' in query
    assert '"ес"' not in query


def test_build_fts_query_without_meaningful_words() -> None:
    assert build_fts_query("и в на") is None


def _unit(index: int, dim: int = 1024) -> list[float]:
    vec = [0.0] * dim
    vec[index] = 1.0
    return vec


def test_retriever_filters_future_and_lookback(db: Database, settings: Settings) -> None:
    day = date(2026, 9, 12)
    with db.session() as s:
        repo = PageRepository(s)
        today = repo.create(
            day,
            title="ЦБ сохранил ставку",
            gist="Ключевая ставка 16%",
            form=PageForm.POST,
            area_id=None,
            run_id=None,
        )
        old = repo.create(
            day - timedelta(days=40),
            title="ЦБ и ставка",
            gist="Прошлое решение по ставке",
            form=PageForm.POST,
            area_id=None,
            run_id=None,
        )
        future = repo.create(
            day + timedelta(days=1),
            title="ЦБ завтра",
            gist="Ставка",
            form=PageForm.POST,
            area_id=None,
            run_id=None,
        )
        for page in (today, old, future):
            upsert_vector(s, "vec_pages", page.id, _unit(0))

    with db.session() as s:
        found = PageRetriever(s, settings.pages).candidates(vector=_unit(0), text="ставка ЦБ", day=day)
        ids = [c.page.id for c in found]
        assert today.id in ids and old.id in ids and future.id not in ids
        assert ids[0] == today.id  # свежая страница выше при равном сходстве

        windowed = settings.pages.model_copy(update={"lookback_days": 7})
        ids_7 = [c.page.id for c in PageRetriever(s, windowed).candidates(vector=_unit(0), text="", day=day)]
        assert ids_7 == [today.id]


def test_now_is_timezone_aware() -> None:
    assert datetime.now(UTC).tzinfo is not None
