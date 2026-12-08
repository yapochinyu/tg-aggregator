from datetime import UTC, date, datetime

from newsagg.retrieval.hybrid import build_fts_query
from newsagg.sources.base import ChannelInfo, RawPost
from newsagg.storage.db import Database
from newsagg.storage.enums import StageStatus
from newsagg.storage.repositories import ChannelRepository, DayStageRepository, PostRepository
from newsagg.storage.vectors import existing_ids, get_vector, knn, upsert_vector

DAY = date(2026, 9, 12)


def _vec(*head: float, dim: int = 1024) -> list[float]:
    return list(head) + [0.0] * (dim - len(head))


def test_post_dedup_fts_and_vectors(db: Database) -> None:
    with db.session() as s:
        channel = ChannelRepository(s).upsert(ChannelInfo(tg_id=1, title="Канал"))
        raw = RawPost(
            tg_msg_id=1,
            posted_at=datetime(2026, 9, 12, 10, tzinfo=UTC),
            text="Банк России сохранил ключевую ставку",
            url="https://t.me/x/1",
        )
        repo = PostRepository(s)
        post = repo.add_if_new(channel.id, raw, local_date=DAY, run_id=None)
        assert post is not None
        assert repo.add_if_new(channel.id, raw, local_date=DAY, run_id=None) is None

        query = build_fts_query("ставки")
        assert query is not None
        assert post.id in repo.search_ids(query)

        upsert_vector(s, "vec_posts", post.id, _vec(1.0, 0.0))
        upsert_vector(s, "vec_posts", 999, _vec(0.0, 1.0))
        upsert_vector(s, "vec_posts", post.id, _vec(1.0, 0.0))  # повторная запись не дублирует

        hits = knn(s, "vec_posts", _vec(0.9, 0.1), 2)
        assert hits[0][0] == post.id and hits[0][1] > 0.9
        assert existing_ids(s, "vec_posts", [post.id, 12345]) == {post.id}
        vector = get_vector(s, "vec_posts", post.id)
        assert vector is not None and vector[0] == 1.0


def test_day_stages_done_days_and_reset(db: Database) -> None:
    with db.session() as s:
        repo = DayStageRepository(s)
        for stage in ("a", "b"):
            repo.set_status(DAY, stage, StageStatus.DONE, run_id=None)
        repo.set_status(date(2026, 9, 13), "a", StageStatus.DONE, run_id=None)
    with db.session() as s:
        repo = DayStageRepository(s)
        assert repo.done_days(["a", "b"]) == {DAY}
        assert repo.reset("b") == 1
    with db.session() as s:
        assert DayStageRepository(s).done_days(["a", "b"]) == set()
