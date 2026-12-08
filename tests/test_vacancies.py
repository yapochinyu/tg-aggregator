"""Вакансии: метки ссылок, выделение вакансий из постов, сведение повторов, данные вкладки."""

from datetime import UTC, date, datetime

from sqlalchemy import select

from newsagg.config import Settings
from newsagg.llm.schemas import VacancyItemOut, vacancy_post_schema
from newsagg.pipeline.progress import ProgressReporter
from newsagg.pipeline.runner import PipelineRunner
from newsagg.pipeline.stages import StageContext
from newsagg.processors.labeling import LabelPostsStage
from newsagg.processors.vacancies import VacanciesStage, to_draft
from newsagg.processors.vacancy_links import clean_url, mark_links, name_key, url_key
from newsagg.services.marks import MarkService, Reaction
from newsagg.services.vacancies import VacancyService
from newsagg.sources.base import ChannelInfo, RawPost
from newsagg.storage.db import Database
from newsagg.storage.enums import ChannelMode, VacancyKind
from newsagg.storage.models import Vacancy, VacancyPost, VacancySource
from newsagg.storage.repositories import ChannelRepository, PostRepository
from tests.conftest import FakeLLM

DAY = date(2026, 9, 12)
JOB = "https://jobs.example/qa/101"


def test_url_and_name_keys() -> None:
    a = "https://www.Jobs.example/qa/101/?utm_source=telegram&utm_campaign=digest&erid=abc#top"
    b = "http://jobs.example/qa/101?utm_medium=single"
    assert clean_url(a) == "https://www.Jobs.example/qa/101/"
    assert url_key(a) == url_key(b) == "jobs.example/qa/101"
    assert url_key("https://hh.ru/vacancy?id=5&utm_source=x") == "hh.ru/vacancy?id=5", (
        "значимый параметр остаётся"
    )
    assert url_key("https://hh.ru/vacancy?id=5") != url_key("https://hh.ru/vacancy?id=6")
    assert (
        name_key("QA Engineer (Java)", "Aston")
        == name_key("qa engineer  java", "ASTON")
        == "qa engineer java aston"
    )
    assert name_key("Data Scientist", "") is None, "без компании должность ничего не доказывает"


def test_mark_links_puts_labels_after_link_text() -> None:
    text = "Подборка\n- QA в Aston\n- Откликнуться\n- Откликнуться\nВсе вакансии │ Канал"
    anchors = [
        ["QA в Aston", "https://jobs.example/1"],
        ["Откликнуться", "https://jobs.example/2"],
        ["Откликнуться", "https://jobs.example/3"],
        ["Канал", "https://t.me/+AbCdEf"],  # приглашение в канал — не ссылка на вакансию
        ["нет в тексте", "https://jobs.example/4"],
        ["QA в Aston", "https://jobs.example/1"],  # тот же адрес — та же метка
    ]
    marked = mark_links(text, anchors, [], max_chars=1000)
    assert marked.labels == {
        "L1": "https://jobs.example/1",
        "L2": "https://jobs.example/2",
        "L3": "https://jobs.example/3",
        "L4": "https://jobs.example/4",
    }
    assert "- QA в Aston [L1]\n- Откликнуться [L2]\n- Откликнуться [L3]\n" in marked.text
    assert "Канал [" not in marked.text
    assert marked.text.endswith("Ещё ссылки поста:\n[L4] нет в тексте\n[L1] QA в Aston")


def test_mark_links_lists_links_for_posts_without_anchors() -> None:
    links = ["https://jobs.example/1?utm_source=tg", "https://t.me/joinchat/xyz", "https://jobs.example/2"]
    marked = mark_links("Две вакансии", None, links, max_chars=1000)
    assert list(marked.labels.values()) == [links[0], links[2]]
    assert marked.text == (
        "Две вакансии\n\nСсылки поста по порядку:\n"
        "[L1] https://jobs.example/1?utm_source=tg\n[L2] https://jobs.example/2"
    )
    assert mark_links("Без ссылок", None, [], max_chars=1000).text == "Без ссылок"


def test_service_links_get_no_label() -> None:
    from newsagg.processors.vacancy_links import is_navigation, shared_link_keys

    assert is_navigation("https://t.me/+AbC") and is_navigation("ДОМ.РФ") and is_navigation("http://ya.ru/")
    assert not is_navigation("https://jobs.example/qa/1") and not is_navigation("jobs.example/qa/1")

    channel_posts = [
        ["https://ds.example/jobs/1203", "https://ds.example/jobs/1696"],
        ["https://ds.example/jobs/1203?utm_source=tg", "https://ds.example/jobs/1697"],
        ["https://www.ds.example/jobs/1203/", "https://ds.example/jobs/1698", "https://ds.example/jobs/1697"],
    ]
    shared = shared_link_keys(channel_posts, min_posts=3)
    assert shared == {"ds.example/jobs/1203"}, "ссылка из каждого поста канала — служебная"
    marked = mark_links("MLOps-инженер", None, channel_posts[0], max_chars=100, skip_keys=shared)
    assert marked.labels == {"L1": "https://ds.example/jobs/1696"}


def test_same_link_with_different_titles_is_not_merged(db: Database, settings: Settings) -> None:
    from newsagg.storage.repositories import VacancyRepository
    from newsagg.storage.repositories.vacancies import VacancyDraft, similar_titles

    assert similar_titles("QA Engineer Java (ученик)", "QA Engineer Java/Инженер-тестировщик Java (ученик)")
    assert similar_titles("Junior QA Engineer", "QA engineer, junior")
    assert not similar_titles("Middle/Senior MLOps-инженер", "Data Scientist")

    with db.session() as s:
        channel_id = ChannelRepository(s).upsert(ChannelInfo(tg_id=1, title="Канал")).id
    posts = [_add_post(db, channel_id, n, f"пост {n}") for n in (1, 2, 3)]

    def draft(title: str) -> VacancyDraft:
        return VacancyDraft(
            title=title,
            company="Т-Банк",
            kind=VacancyKind.VACANCY,
            is_ds=True,
            levels=[],
            url="https://ds.example/jobs/1203",
            url_key="ds.example/jobs/1203",
            name_key=name_key(title, "Т-Банк"),
        )

    seen = datetime(2026, 9, 12, 9, 0)
    with db.session() as s:
        repo = VacancyRepository(s)
        first, new_1 = repo.upsert(
            draft("MLOps-инженер"), post_id=posts[0], day=DAY, seen_at=seen, window_days=14
        )
        other, new_2 = repo.upsert(
            draft("Data Scientist"), post_id=posts[1], day=DAY, seen_at=seen, window_days=14
        )
        again, new_3 = repo.upsert(
            draft("MLOps инженер"), post_id=posts[2], day=DAY, seen_at=seen, window_days=14
        )
        assert (new_1, new_2, new_3) == (True, True, False)
        assert other.id != first.id and other.url is None, (
            "чужая должность под тем же адресом — отдельная вакансия"
        )
        assert again.id == first.id and first.url == "https://ds.example/jobs/1203"


def test_telegram_post_keeps_link_texts() -> None:
    from types import SimpleNamespace

    from telethon.tl.types import MessageEntityBold, MessageEntityTextUrl, MessageEntityUrl

    from newsagg.sources.telegram import _to_raw_post

    entities = [
        (MessageEntityTextUrl(offset=0, length=2, url="https://jobs.example/1"), "QA"),
        (MessageEntityBold(offset=0, length=2), "QA"),
        (MessageEntityUrl(offset=3, length=22), "https://jobs.example/2"),
        (MessageEntityTextUrl(offset=30, length=2, url="https://jobs.example/1"), "ещё"),
    ]
    message = SimpleNamespace(
        id=7,
        date=datetime(2026, 9, 12, tzinfo=UTC),
        message="QA https://jobs.example/2 и ещё",
        media=None,
        fwd_from=None,
        views=1,
        forwards=0,
        grouped_id=None,
        get_entities_text=lambda: entities,
    )
    raw = _to_raw_post([message], ChannelInfo(tg_id=5, title="Канал", username="jobs"))  # type: ignore[list-item]
    assert raw.links == ("https://jobs.example/1", "https://jobs.example/2")
    assert raw.link_anchors == (
        ("QA", "https://jobs.example/1"),
        ("https://jobs.example/2", "https://jobs.example/2"),
        ("ещё", "https://jobs.example/1"),
    )


def test_schema_restricts_links_to_post_labels() -> None:
    schema = vacancy_post_schema(["L1", "L2"])
    assert schema["properties"]["vacancies"]["items"]["properties"]["link"]["enum"] == ["L1", "L2", "none"]


def test_to_draft_fixes_model_output() -> None:
    item = VacancyItemOut(
        title=" Стажёр-аналитик ",
        company=" ",
        internship=True,
        is_data_science=True,
        levels=["junior", "junior"],
        link="L1",
    )
    labels = {"L1": "https://jobs.example/7?utm_source=tg"}
    draft = to_draft(item, VacancyKind.DIGEST, labels)
    assert draft.kind == VacancyKind.INTERNSHIP and draft.levels == ["intern", "junior"]
    assert (draft.title, draft.company) == ("Стажёр-аналитик", None)
    assert (draft.url, draft.url_key, draft.name_key) == ("https://jobs.example/7", "jobs.example/7", None)

    unknown = to_draft(
        item.model_copy(update={"link": "L9", "internship": False}), VacancyKind.VACANCY, labels
    )
    assert unknown.url is None and unknown.url_key is None, "метка, которой не было в посте, отброшена"
    assert unknown.kind == VacancyKind.VACANCY and unknown.levels == ["junior"]
    # Пост целиком — набор на стажировку: вакансия в нём — стажировка, даже если модель не отметила
    assert to_draft(item.model_copy(update={"internship": False}), VacancyKind.INTERNSHIP, labels).kind == (
        VacancyKind.INTERNSHIP
    )


def _add_post(
    db: Database, channel_id: int, msg_id: int, body: str, anchors: list[tuple[str, str]] | None = None
) -> int:
    with db.session() as s:
        raw = RawPost(
            tg_msg_id=msg_id,
            posted_at=datetime(2026, 9, 12, 9, msg_id, tzinfo=UTC),
            text=body,
            url=f"https://t.me/c/{channel_id}/{msg_id}",
            links=tuple(url for _, url in anchors or []),
            link_anchors=tuple(anchors or []),
        )
        post = PostRepository(s).add_if_new(channel_id, raw, local_date=DAY, run_id=None)
        assert post is not None
        return post.id


async def test_vacancies_stage_extracts_vacancies_and_merges_repeats(
    db: Database, settings: Settings, fake_llm: FakeLLM
) -> None:
    with db.session() as s:
        channels = ChannelRepository(s)
        jobs_a = channels.upsert(ChannelInfo(tg_id=1, title="Подборки"))
        jobs_b = channels.upsert(ChannelInfo(tg_id=2, title="Вакансии DS"))
        jobs_a.mode = jobs_b.mode = ChannelMode.VACANCIES
        news_id = channels.upsert(ChannelInfo(tg_id=3, title="Новости")).id
        a_id, b_id = jobs_a.id, jobs_b.id

    digest = _add_post(
        db,
        a_id,
        1,
        "Подборка для джунов\n- Junior QA Engineer в Aston\n- Junior Data Scientist в Ozon\nВсе вакансии",
        [
            ("Junior QA Engineer в Aston", f"{JOB}?utm_source=telegram&utm_campaign=digest"),
            ("Junior Data Scientist в Ozon", "https://jobs.example/ds/202?utm_campaign=digest"),
            ("Все вакансии", "https://t.me/+Invite"),
        ],
    )
    single = _add_post(
        db,
        b_id,
        2,
        "Junior QA Engineer в Aston\nОткликнуться",
        [("Откликнуться", f"{JOB}?utm_campaign=single")],
    )
    no_link_1 = _add_post(db, a_id, 3, "Ищем: Junior ML Engineer в Сбер. Писать в личку")
    no_link_2 = _add_post(db, b_id, 4, "Junior ML Engineer в Сбер — резюме на почту")
    intern = _add_post(db, news_id, 5, "Аналитик данных в Яндекс: открыт набор на Стажировку")
    info = _add_post(
        db, news_id, 6, "Советы: как пройти отбор на стажировку", [("отбор", "https://guide.example/tips")]
    )
    other = _add_post(db, a_id, 7, "Скидка на курс по Python")
    _add_post(db, news_id, 8, "Банк России оставил ключевую ставку без изменений на заседании")

    runner = PipelineRunner(settings, db, ProgressReporter(), stages=[LabelPostsStage(), VacanciesStage()])
    results = await runner.process_day(DAY, fake_llm, run_id=None)  # type: ignore[arg-type]
    assert results["vacancies"]["vacancies_new"] == 4 and results["vacancies"]["vacancies_repeated"] == 2

    with db.session() as s:
        kinds = {v.post_id: v.kind for v in s.scalars(select(VacancyPost))}
        vacancies = {v.title: v for v in s.scalars(select(Vacancy))}
        sources: dict[int, set[int]] = {}
        for link in s.scalars(select(VacancySource)):
            sources.setdefault(link.vacancy_id, set()).add(link.post_id)
    assert kinds == {
        digest: VacancyKind.DIGEST,
        single: VacancyKind.VACANCY,
        no_link_1: VacancyKind.VACANCY,
        no_link_2: VacancyKind.VACANCY,
        intern: VacancyKind.INTERNSHIP,
        info: VacancyKind.INTERNSHIP_INFO,
        other: VacancyKind.OTHER,
    }, "новость о ставке в стадию не попадает"
    assert set(vacancies) == {
        "Junior QA Engineer",
        "Junior Data Scientist",
        "Junior ML Engineer",
        "Аналитик данных",
    }

    qa = vacancies["Junior QA Engineer"]
    assert qa.url == JOB and qa.dedup_key == "jobs.example/qa/101", "адрес без рекламных меток"
    assert sources[qa.id] == {digest, single}, "одна ссылка в двух постах — одна вакансия"
    ml = vacancies["Junior ML Engineer"]
    assert ml.url is None and sources[ml.id] == {no_link_1, no_link_2}, "без ссылки — по должности и компании"
    assert vacancies["Junior Data Scientist"].is_ds and vacancies["Junior Data Scientist"].levels == [
        "junior"
    ]
    assert vacancies["Аналитик данных"].kind == "internship" and vacancies["Аналитик данных"].levels == [
        "intern"
    ]

    # Повторный прогон стадии не разбирает те же посты заново
    calls = fake_llm.calls.count("vacancies")
    assert calls == 7
    ctx = StageContext(
        settings=settings,
        db=db,
        llm=fake_llm,  # type: ignore[arg-type]
        clock=runner.clock,
        progress=runner.progress,
        day=DAY,
        run_id=None,
    )
    await VacanciesStage().run(ctx)
    assert fake_llm.calls.count("vacancies") == calls

    service = VacancyService(db, settings)
    items = service.items()
    assert [(i.target, i.title) for i in items] == [
        ("post", "Советы: как пройти отбор на стажировку"),
        ("vacancy", "Аналитик данных"),
        ("vacancy", "Junior ML Engineer"),
        ("vacancy", "Junior Data Scientist"),
        ("vacancy", "Junior QA Engineer"),
    ], "от новых к старым; вакансия стоит там, где появилась впервые"
    by_title = {i.title: i for i in items}
    qa_view = by_title["Junior QA Engineer"]
    assert (qa_view.url, qa_view.direct, qa_view.site) == (JOB, True, "jobs.example")
    assert qa_view.channels == ["Подборки", "Вакансии DS"] and qa_view.company == "Aston"
    ml_view = by_title["Junior ML Engineer"]
    assert not ml_view.direct and ml_view.url == ml_view.post_url == f"https://t.me/c/{a_id}/3"
    info_view = items[0]
    assert (info_view.url, info_view.direct, info_view.kind) == (
        "https://guide.example/tips",
        True,
        "internship_info",
    )
    assert by_title["Аналитик данных"].about_internship and not qa_view.about_internship
    assert qa_view.matches_levels({"junior"}, include_unknown=False)
    assert not qa_view.matches_levels({"intern"}, include_unknown=True)
    assert service.items(days=3) == [], "посты 2026-09-12 давно вне трёх последних дней"

    marks = MarkService(db)
    assert marks.toggle_bookmark("vacancy", qa_view.target_id) is True
    assert marks.toggle_reaction("vacancy", qa_view.target_id, Reaction.LIKE) == Reaction.LIKE
    assert marks.toggle_bookmark("post", info_view.target_id) is True
    saved = service.bookmarked()
    assert [(i.target, i.title, i.bookmarked) for i in saved] == [
        ("vacancy", "Junior QA Engineer", True),
        ("post", "Советы: как пройти отбор на стажировку", True),
    ]
    assert saved[0].reaction == Reaction.LIKE
