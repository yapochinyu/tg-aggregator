"""Режимы каналов и одна связь на пару страниц."""

from datetime import date

from newsagg.config import Settings
from newsagg.services.channels import ChannelService
from newsagg.sources.base import ChannelInfo
from newsagg.storage.db import Database
from newsagg.storage.enums import AssignedBy, ChannelMode, LinkRelation, PageForm
from newsagg.storage.repositories import ChannelRepository, PageRepository

DAY = date(2026, 9, 28)


def test_only_one_link_per_page_pair(db: Database) -> None:
    with db.session() as s:
        repo = PageRepository(s)
        a = repo.create(DAY, title="A", gist="a", form=PageForm.POST, area_id=None, run_id=None)
        b = repo.create(DAY, title="B", gist="b", form=PageForm.POST, area_id=None, run_id=None)
        kwargs = {"why": None, "source": AssignedBy.LLM, "run_id": None}
        assert repo.add_link(a.id, b.id, LinkRelation.RELATED, **kwargs) is True
        # Та же пара в обратную сторону и с другим типом — не добавляется
        assert repo.add_link(b.id, a.id, LinkRelation.SAME_SUBJECT, **kwargs) is False
        assert repo.add_link(a.id, b.id, LinkRelation.CONTINUES, **kwargs) is False
        assert repo.add_link(a.id, a.id, LinkRelation.RELATED, **kwargs) is False
        assert len(repo.links_from(a.id)) + len(repo.links_from(b.id)) == 1


def test_enable_only_disables_the_rest(db: Database, settings: Settings) -> None:
    with db.session() as s:
        repo = ChannelRepository(s)
        for n, username in enumerate(["a", "b", "c"], start=1):
            repo.upsert(ChannelInfo(tg_id=n, title=f"Канал {username}", username=username))
    service = ChannelService(db, settings)
    result, disabled = service.enable_only(["@A", "c", "@missing"])
    assert result.changed == ["@a", "@c"]
    assert result.not_found == ["@missing"]
    assert disabled == 1
    state = {c.username: c.enabled for c in service.all_channels()}
    assert state == {"a": True, "b": False, "c": True}
    # Повторный вызов с другим набором включает выключенный обратно
    service.enable_only(["b"])
    assert {c.username: c.enabled for c in service.all_channels()} == {"a": False, "b": True, "c": False}


def test_channel_modes_and_vacancy_suggestions(db: Database, settings: Settings) -> None:
    with db.session() as s:
        repo = ChannelRepository(s)
        repo.upsert(ChannelInfo(tg_id=1, title="Data jobs — вакансии", username="datajob"))
        repo.upsert(ChannelInfo(tg_id=2, title="Толкователь", username="tolk_tolk"))
        repo.upsert(ChannelInfo(tg_id=3, title="Закрытый канал", username=None))
        repo.upsert(ChannelInfo(tg_id=4, title="Стажировки в IT", username="it_interns"))

    service = ChannelService(db, settings)
    suggested = {c.username for c in service.suggest_vacancy_channels()}
    assert suggested == {"datajob", "it_interns"}

    result = service.set_mode(["@DataJob", "Закрытый канал", "@nope"], ChannelMode.VACANCIES)
    assert result.changed == ["@datajob", "Закрытый канал"]
    assert result.not_found == ["@nope"]

    modes = {c.username or c.title: c.mode for c in service.all_channels()}
    assert modes["datajob"] == "vacancies"
    assert modes["Закрытый канал"] == "vacancies"
    assert modes["tolk_tolk"] == "auto"
    # Уже переведённый канал больше не предлагается
    assert {c.username for c in service.suggest_vacancy_channels()} == {"it_interns"}
