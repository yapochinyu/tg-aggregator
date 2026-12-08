"""MODULE_CONTRACT: storage/models.py
PURPOSE: SQLite ORM models - the schema source for Alembic autogenerate (DESIGN §6, ADR-0009)
LINKS: DESIGN §6, ADR-0009, storage.enums, storage.virtual, timeutil.utcnow, pipeline.days.DayClock
KEYWORDS: ORM, models, UTC, naive datetime, local_date, unique keys, cascade, alembic, batch
INVARIANTS: time is stored as UTC without tzinfo (timeutil.utcnow); the user's calendar day is the
    separate `local_date` column; enums used as columns are stored as strings (storage.enums); FTS5 and
    sqlite-vec tables are not modelled here (storage.virtual).
RATIONALE: relationships are rarely used (only Post.channel): sessions are short and queries are
    explicit in repositories. After changing models run `alembic revision --autogenerate`, then review
    the migration by hand.
"""

from __future__ import annotations

from datetime import date, datetime
from enum import StrEnum
from typing import Any

from sqlalchemy import (
    JSON,
    BigInteger,
    Boolean,
    Date,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    MetaData,
    String,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy import Enum as SAEnum
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship

from newsagg.storage.enums import (
    AreaStatus,
    AssignedBy,
    CaseStatus,
    ChannelMode,
    EventKind,
    LinkRelation,
    PageForm,
    PageStatus,
    PostForm,
    PostKind,
    RunStatus,
    StageStatus,
    VacancyKind,
    VacancyStatus,
)
from newsagg.timeutil import utcnow

# RATIONALE: named constraints are required by Alembic batch migrations on SQLite
NAMING_CONVENTION = {
    "ix": "ix_%(column_0_label)s",
    "uq": "uq_%(table_name)s_%(column_0_N_name)s",
    "ck": "ck_%(table_name)s_%(constraint_name)s",
    "fk": "fk_%(table_name)s_%(column_0_name)s_%(referred_table_name)s",
    "pk": "pk_%(table_name)s",
}


def str_enum(enum_cls: type[StrEnum]) -> SAEnum:
    """PURPOSE: enum column that stores each member's `value` as a string, not its name.
    INVARIANTS: unknown string values are rejected on write (validate_strings=True).
    """
    return SAEnum(
        enum_cls,
        native_enum=False,
        length=32,
        validate_strings=True,
        values_callable=lambda members: [m.value for m in members],
    )


class Base(DeclarativeBase):
    """PURPOSE: declarative base; its metadata applies NAMING_CONVENTION to every constraint."""

    metadata = MetaData(naming_convention=NAMING_CONVENTION)


# --- Sources and posts -------------------------------------------------------


class Channel(Base):
    """PURPOSE: Telegram channel from the user's subscriptions (DESIGN §5.2-5.3).
    INVARIANTS: tg_id is unique and is the sync key; ChannelRepository.upsert never changes `mode`/`enabled`.
    """

    __tablename__ = "channels"

    id: Mapped[int] = mapped_column(primary_key=True)
    tg_id: Mapped[int] = mapped_column(BigInteger, unique=True)
    username: Mapped[str | None] = mapped_column(String(64))
    title: Mapped[str] = mapped_column(String(256))
    mode: Mapped[ChannelMode] = mapped_column(str_enum(ChannelMode), default=ChannelMode.AUTO)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    last_message_id: Mapped[int | None] = mapped_column(BigInteger)
    stats: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class Post(Base):
    """PURPOSE: original Telegram post; a Telegram album is stored as one post keyed by its first message id.
    INVARIANTS: unique (channel_id, tg_msg_id); `posted_at` is UTC without tzinfo; `local_date` is the
        user's day; deleting a channel cascades to its posts (ON DELETE CASCADE, needs foreign_keys=ON).
    RATIONALE: `link_anchors` is None both for posts loaded before v0.12 and for posts without links;
        old posts keep their links as a plain list in order.
    """

    __tablename__ = "posts"
    __table_args__ = (
        UniqueConstraint("channel_id", "tg_msg_id"),
        Index("ix_posts_local_date_posted_at", "local_date", "posted_at"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    channel_id: Mapped[int] = mapped_column(ForeignKey("channels.id", ondelete="CASCADE"))
    tg_msg_id: Mapped[int] = mapped_column(BigInteger)
    posted_at: Mapped[datetime] = mapped_column(DateTime)
    local_date: Mapped[date] = mapped_column(Date)
    text: Mapped[str] = mapped_column(Text, default="")
    links: Mapped[list[str]] = mapped_column(JSON, default=list)
    # Pairs [link text, address] in order; None for posts loaded before v0.12 or without links
    link_anchors: Mapped[list[list[str]] | None] = mapped_column(JSON)
    media_type: Mapped[str | None] = mapped_column(String(32))
    views: Mapped[int | None] = mapped_column()
    forwards: Mapped[int | None] = mapped_column()
    fwd_from: Mapped[str | None] = mapped_column(String(256))
    grouped_id: Mapped[int | None] = mapped_column(BigInteger)
    url: Mapped[str] = mapped_column(String(512))
    fetched_run_id: Mapped[int | None] = mapped_column(ForeignKey("runs.id", ondelete="SET NULL"))
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)

    channel: Mapped[Channel] = relationship(lazy="joined")


class PostLabel(Base):
    """PURPOSE: a post's label (DESIGN §9.1); `raw_tags` are tags before normalization.
    INVARIANTS: a post is labeled iff its row exists (the labeling stage selects posts without one);
        rows made without the LLM have prompt_version "auto" and model None.
    """

    __tablename__ = "post_labels"

    post_id: Mapped[int] = mapped_column(ForeignKey("posts.id", ondelete="CASCADE"), primary_key=True)
    gist: Mapped[str] = mapped_column(Text, default="")
    kind: Mapped[PostKind] = mapped_column(str_enum(PostKind))
    form: Mapped[PostForm] = mapped_column(str_enum(PostForm))
    material_type: Mapped[str | None] = mapped_column(String(32))
    route_politics: Mapped[bool] = mapped_column(Boolean, default=False)
    route_ds: Mapped[bool] = mapped_column(Boolean, default=False)
    route_vacancy: Mapped[bool] = mapped_column(Boolean, default=False)
    raw_tags: Mapped[list[str]] = mapped_column(JSON, default=list)
    tags_normalized: Mapped[bool] = mapped_column(Boolean, default=False)
    model: Mapped[str | None] = mapped_column(String(128))
    prompt_version: Mapped[str | None] = mapped_column(String(16))
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class PostMark(Base):
    """PURPOSE: user marks on a post - bookmark and reaction; one row per post, created on first mark."""

    __tablename__ = "post_marks"

    post_id: Mapped[int] = mapped_column(ForeignKey("posts.id", ondelete="CASCADE"), primary_key=True)
    starred: Mapped[bool] = mapped_column(Boolean, default=False)  # bookmark
    reaction: Mapped[int] = mapped_column(Integer, default=0, server_default="0")  # enums.Reaction
    note: Mapped[str | None] = mapped_column(Text)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, onupdate=utcnow)


# --- Tags and areas ----------------------------------------------------------


class Area(Base):
    """PURPOSE: area - top level of a tag, acts as a topic (DESIGN §9.2, ADR-0007).
    INVARIANTS: name is unique; a merged area points to its target via merged_into_id, which is set to
        NULL if the target is deleted (ON DELETE SET NULL).
    """

    __tablename__ = "areas"

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(64), unique=True)
    description: Mapped[str | None] = mapped_column(Text)
    status: Mapped[AreaStatus] = mapped_column(str_enum(AreaStatus), default=AreaStatus.CANDIDATE)
    merged_into_id: Mapped[int | None] = mapped_column(ForeignKey("areas.id", ondelete="SET NULL"))
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    activated_at: Mapped[datetime | None] = mapped_column(DateTime)


class Tag(Base):
    """PURPOSE: normalized tag `area` or `area/subtopic`; the root tag has the area's name.
    INVARIANTS: name is unique; deleting the area cascades to its tags.
    """

    __tablename__ = "tags"

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(128), unique=True)
    area_id: Mapped[int] = mapped_column(ForeignKey("areas.id", ondelete="CASCADE"))
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class TagAlias(Base):
    """PURPOSE: normalized raw tag name -> canonical tag; the alias string is the primary key."""

    __tablename__ = "tag_aliases"

    alias_norm: Mapped[str] = mapped_column(String(128), primary_key=True)
    tag_id: Mapped[int] = mapped_column(ForeignKey("tags.id", ondelete="CASCADE"))
    source: Mapped[AssignedBy] = mapped_column(str_enum(AssignedBy), default=AssignedBy.AUTO)


class PostTag(Base):
    """PURPOSE: tag of a post; `rank` is its position by importance, `raw_name` is the tag as written."""

    __tablename__ = "post_tags"

    post_id: Mapped[int] = mapped_column(ForeignKey("posts.id", ondelete="CASCADE"), primary_key=True)
    tag_id: Mapped[int] = mapped_column(ForeignKey("tags.id", ondelete="CASCADE"), primary_key=True)
    rank: Mapped[int] = mapped_column(default=0)
    raw_name: Mapped[str | None] = mapped_column(String(128))


class Instruction(Base):
    """PURPOSE: analysis instruction and interest criteria of an area; `area_id=None` means the common one.
    INVARIANTS: (area_id, version) is unique for area instructions; SQLite treats NULLs as distinct, so
        the common instruction (area_id IS NULL) is covered by a separate partial unique index on version.
    RATIONALE: partial index `uq_instructions_common_version` added by migration 9a3c5e7b1d20 (T-009).
    LINKS: DESIGN §9.6
    """

    __tablename__ = "instructions"
    __table_args__ = (
        UniqueConstraint("area_id", "version"),
        Index(
            "uq_instructions_common_version",
            "version",
            unique=True,
            sqlite_where=text("area_id IS NULL"),
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    area_id: Mapped[int | None] = mapped_column(ForeignKey("areas.id", ondelete="CASCADE"))
    version: Mapped[int] = mapped_column(default=1)
    analysis: Mapped[str] = mapped_column(Text)
    interest_criteria: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


# --- Pages ----------------------------------------------------------------


class Page(Base):
    """PURPOSE: story page - the main unit of the result (DESIGN §1.1, ADR-0010).
    INVARIANTS: `analysis` is stored with canonical citation markers {{post:ID}} / {{page:ID}}
        (llm.citations); `interest_score` is 1-10 by design (DESIGN §9.3), the DB does not check the range.
    """

    __tablename__ = "pages"
    __table_args__ = (Index("ix_pages_local_date_status", "local_date", "status"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    local_date: Mapped[date] = mapped_column(Date)
    area_id: Mapped[int | None] = mapped_column(ForeignKey("areas.id", ondelete="SET NULL"))
    title: Mapped[str] = mapped_column(String(300), default="")
    form: Mapped[PageForm] = mapped_column(str_enum(PageForm), default=PageForm.POST)
    gist: Mapped[str] = mapped_column(Text, default="")
    # analysis is stored with canonical markers {{post:ID}} / {{page:ID}} (llm.citations)
    analysis: Mapped[str] = mapped_column(Text, default="")
    interest_score: Mapped[int | None] = mapped_column()  # 1-10 (DESIGN §9.3)
    # What the interest is judged by: event (importance) or material (unusual angle)
    interest_kind: Mapped[str | None] = mapped_column(String(16))
    interesting: Mapped[bool | None] = mapped_column(Boolean)
    interest_reason: Mapped[str | None] = mapped_column(Text)
    status: Mapped[PageStatus] = mapped_column(str_enum(PageStatus), default=PageStatus.DIRTY)
    instruction_ref: Mapped[str | None] = mapped_column(String(64))
    model: Mapped[str | None] = mapped_column(String(128))
    prompt_version: Mapped[str | None] = mapped_column(String(16))
    created_run_id: Mapped[int | None] = mapped_column(ForeignKey("runs.id", ondelete="SET NULL"))
    updated_run_id: Mapped[int | None] = mapped_column(ForeignKey("runs.id", ondelete="SET NULL"))
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, onupdate=utcnow)


class PageSource(Base):
    """PURPOSE: a post attached to a page as its source.
    INVARIANTS: a post belongs to at most one page (post_id is unique); `ord` is the position on the page;
        deleting the page or the post removes the row (ON DELETE CASCADE).
    """

    __tablename__ = "page_sources"

    page_id: Mapped[int] = mapped_column(ForeignKey("pages.id", ondelete="CASCADE"), primary_key=True)
    post_id: Mapped[int] = mapped_column(
        ForeignKey("posts.id", ondelete="CASCADE"), primary_key=True, unique=True
    )
    ord: Mapped[int] = mapped_column(default=0)
    matched_by: Mapped[AssignedBy] = mapped_column(str_enum(AssignedBy), default=AssignedBy.LLM)
    match_reason: Mapped[str | None] = mapped_column(Text)
    added_run_id: Mapped[int | None] = mapped_column(ForeignKey("runs.id", ondelete="SET NULL"))
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class PageTag(Base):
    """PURPOSE: tag of a page - aggregate of its posts' tags; `weight` counts the posts with the tag."""

    __tablename__ = "page_tags"

    page_id: Mapped[int] = mapped_column(ForeignKey("pages.id", ondelete="CASCADE"), primary_key=True)
    tag_id: Mapped[int] = mapped_column(ForeignKey("tags.id", ondelete="CASCADE"), primary_key=True)
    weight: Mapped[int] = mapped_column(default=1)


class PageLink(Base):
    """PURPOSE: typed link between two pages (DESIGN §9.4).
    INVARIANTS: (from_page_id, to_page_id, relation) is unique; PageRepository.add_link also refuses a second
        link between the same two pages in either direction.
    """

    __tablename__ = "page_links"
    __table_args__ = (UniqueConstraint("from_page_id", "to_page_id", "relation"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    from_page_id: Mapped[int] = mapped_column(ForeignKey("pages.id", ondelete="CASCADE"))
    to_page_id: Mapped[int] = mapped_column(ForeignKey("pages.id", ondelete="CASCADE"))
    relation: Mapped[LinkRelation] = mapped_column(str_enum(LinkRelation))
    why: Mapped[str | None] = mapped_column(Text)
    source: Mapped[AssignedBy] = mapped_column(str_enum(AssignedBy), default=AssignedBy.LLM)
    created_run_id: Mapped[int | None] = mapped_column(ForeignKey("runs.id", ondelete="SET NULL"))
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class PageRevision(Base):
    """PURPOSE: one generated version of a page; `rev` is numbered per page, starting from 1."""

    __tablename__ = "page_revisions"

    id: Mapped[int] = mapped_column(primary_key=True)
    page_id: Mapped[int] = mapped_column(ForeignKey("pages.id", ondelete="CASCADE"))
    rev: Mapped[int] = mapped_column()
    title: Mapped[str] = mapped_column(String(300))
    gist: Mapped[str] = mapped_column(Text)
    analysis: Mapped[str] = mapped_column(Text)
    source_post_ids: Mapped[list[int]] = mapped_column(JSON, default=list)
    model: Mapped[str | None] = mapped_column(String(128))
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class PageMark(Base):
    """PURPOSE: user marks on a page - bookmark, reaction, own tags; one row per page, made on first mark."""

    __tablename__ = "page_marks"

    page_id: Mapped[int] = mapped_column(ForeignKey("pages.id", ondelete="CASCADE"), primary_key=True)
    starred: Mapped[bool] = mapped_column(Boolean, default=False)  # bookmark
    reaction: Mapped[int] = mapped_column(Integer, default=0, server_default="0")  # enums.Reaction
    my_tags: Mapped[list[str]] = mapped_column(JSON, default=list)
    note: Mapped[str | None] = mapped_column(Text)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, onupdate=utcnow)


# --- Politics and vacancies -----------------------------------------------------


class MediaCase(Base):
    """PURPOSE: registry of media errors and manipulation cases (DESIGN §9.7)."""

    __tablename__ = "media_cases"

    id: Mapped[int] = mapped_column(primary_key=True)
    occurred_on: Mapped[date | None] = mapped_column(Date)
    outlet: Mapped[str] = mapped_column(String(256))
    original_claim: Mapped[str] = mapped_column(Text)
    established_facts: Mapped[str] = mapped_column(Text)
    evidence_links: Mapped[list[str]] = mapped_column(JSON, default=list)
    manipulation_type: Mapped[str | None] = mapped_column(String(64))
    status: Mapped[CaseStatus] = mapped_column(str_enum(CaseStatus), default=CaseStatus.CANDIDATE)
    source: Mapped[AssignedBy] = mapped_column(str_enum(AssignedBy), default=AssignedBy.USER)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class Event(Base):
    """PURPOSE: one event or competition edition with its registration link and user marks."""

    __tablename__ = "events"
    __table_args__ = (Index("ix_events_kind_title_key", "kind", "title_key"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    kind: Mapped[EventKind] = mapped_column(str_enum(EventKind))
    title: Mapped[str] = mapped_column(String(300))
    title_key: Mapped[str] = mapped_column(String(300))
    starts_on: Mapped[date | None] = mapped_column(Date)
    registration_until: Mapped[date | None] = mapped_column(Date)
    url: Mapped[str | None] = mapped_column(Text)
    url_key: Mapped[str | None] = mapped_column(Text)
    first_seen_at: Mapped[datetime] = mapped_column(DateTime, index=True)
    starred: Mapped[bool] = mapped_column(Boolean, default=False, server_default=text("0"))
    reaction: Mapped[int] = mapped_column(Integer, default=0, server_default=text("0"))


class EventSource(Base):
    """PURPOSE: original posts where an event was announced, including reposts."""

    __tablename__ = "event_sources"

    event_id: Mapped[int] = mapped_column(ForeignKey("events.id", ondelete="CASCADE"), primary_key=True)
    post_id: Mapped[int] = mapped_column(ForeignKey("posts.id", ondelete="CASCADE"), primary_key=True)


class EventPost(Base):
    """PURPOSE: record a successful events extraction even when a post yielded zero events."""

    __tablename__ = "event_posts"

    post_id: Mapped[int] = mapped_column(ForeignKey("posts.id", ondelete="CASCADE"), primary_key=True)


class Vacancy(Base):
    """PURPOSE: one concrete vacancy or internship - a row of the Vacancies tab (DESIGN §9.8).

    INVARIANTS: a vacancy seen in several posts (reposts, digests) is stored once; those posts are in
        `VacancySource`. Sameness is decided by `dedup_key` (the URL key without ad tags, else the name key,
        else a post key; see VacancyRepository.upsert) and by `name_key` (title + company).
        Salary, work format and stack are not filled yet.
    """

    __tablename__ = "vacancies"

    id: Mapped[int] = mapped_column(primary_key=True)
    title: Mapped[str] = mapped_column(String(300))
    kind: Mapped[str] = mapped_column(String(32), default="vacancy", server_default="vacancy")
    url: Mapped[str | None] = mapped_column(String(1024))  # vacancy page; None - only the post
    is_ds: Mapped[bool] = mapped_column(Boolean, default=False, server_default="0")
    levels: Mapped[list[str]] = mapped_column(JSON, default=list, server_default="[]")
    name_key: Mapped[str | None] = mapped_column(String(512), index=True)
    first_seen_at: Mapped[datetime | None] = mapped_column(DateTime)  # time of the first post (UTC)
    starred: Mapped[bool] = mapped_column(Boolean, default=False, server_default="0")  # bookmark
    reaction: Mapped[int] = mapped_column(Integer, default=0, server_default="0")  # enums.Reaction
    role: Mapped[str | None] = mapped_column(String(64))
    grade: Mapped[str | None] = mapped_column(String(32))
    company: Mapped[str | None] = mapped_column(String(256))
    salary_from: Mapped[int | None] = mapped_column()
    salary_to: Mapped[int | None] = mapped_column()
    currency: Mapped[str | None] = mapped_column(String(8))
    work_format: Mapped[str | None] = mapped_column(String(16))
    location: Mapped[str | None] = mapped_column(String(128))
    stack: Mapped[list[str]] = mapped_column(JSON, default=list)
    contact: Mapped[str | None] = mapped_column(String(256))
    dedup_key: Mapped[str] = mapped_column(String(512), index=True)
    first_seen: Mapped[date] = mapped_column(Date)
    status: Mapped[VacancyStatus] = mapped_column(str_enum(VacancyStatus), default=VacancyStatus.NEW)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class VacancySource(Base):
    """PURPOSE: a post in which a vacancy was seen; one vacancy can have several sources (reposts)."""

    __tablename__ = "vacancy_sources"

    vacancy_id: Mapped[int] = mapped_column(ForeignKey("vacancies.id", ondelete="CASCADE"), primary_key=True)
    post_id: Mapped[int] = mapped_column(ForeignKey("posts.id", ondelete="CASCADE"), primary_key=True)


class VacancyPost(Base):
    """PURPOSE: result of the vacancies stage for one post - what kind of post it is (DESIGN §9.8).

    INVARIANTS: one row per analysed post; the stage skips posts that already have a row. The vacancies
        of the post are stored in `Vacancy`; the Vacancies tab reads only `internship_info` posts from this
        table, since those have no vacancy rows of their own.
    """

    __tablename__ = "vacancy_posts"

    post_id: Mapped[int] = mapped_column(ForeignKey("posts.id", ondelete="CASCADE"), primary_key=True)
    kind: Mapped[VacancyKind] = mapped_column(str_enum(VacancyKind))
    title: Mapped[str] = mapped_column(String(300))
    company: Mapped[str | None] = mapped_column(String(256))
    is_ds: Mapped[bool] = mapped_column(Boolean, default=False)
    levels: Mapped[list[str]] = mapped_column(JSON, default=list)  # values of enums.VacancyLevel
    model: Mapped[str | None] = mapped_column(String(128))
    prompt_version: Mapped[str | None] = mapped_column(String(16))
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


# --- Runs -----------------------------------------------------------------


class Run(Base):
    """PURPOSE: one processing run (DESIGN §7); status goes running -> done or failed.
    INVARIANTS: a run left in `running` by a closed app is marked failed by RunRepository.mark_interrupted.
    """

    __tablename__ = "runs"

    id: Mapped[int] = mapped_column(primary_key=True)
    started_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime)
    status: Mapped[RunStatus] = mapped_column(str_enum(RunStatus), default=RunStatus.RUNNING)
    trigger: Mapped[str] = mapped_column(String(32), default="manual")
    period_from: Mapped[date | None] = mapped_column(Date)
    period_to: Mapped[date | None] = mapped_column(Date)
    stats: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    error: Mapped[str | None] = mapped_column(Text)


class DayStage(Base):
    """PURPOSE: status of one stage for one calendar day - the basis of resuming (ADR-0006).

    INVARIANTS: the key is (local_date, stage), not the run, so any later run continues an interrupted
        stage; `run_id` is the last run that touched the stage.
    """

    __tablename__ = "day_stages"

    local_date: Mapped[date] = mapped_column(Date, primary_key=True)
    stage: Mapped[str] = mapped_column(String(32), primary_key=True)
    status: Mapped[StageStatus] = mapped_column(str_enum(StageStatus))
    run_id: Mapped[int | None] = mapped_column(ForeignKey("runs.id", ondelete="SET NULL"))
    counters: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    error: Mapped[str | None] = mapped_column(Text)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, onupdate=utcnow)


class LlmCall(Base):
    """PURPOSE: journal of LLM calls - for debugging, speed measurements and time forecasts (DESIGN §8.3)."""

    __tablename__ = "llm_calls"
    __table_args__ = (Index("ix_llm_calls_stage_created_at", "stage", "created_at"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    run_id: Mapped[int | None] = mapped_column(ForeignKey("runs.id", ondelete="SET NULL"))
    stage: Mapped[str] = mapped_column(String(32))
    model: Mapped[str] = mapped_column(String(128))
    prompt_version: Mapped[str | None] = mapped_column(String(16))
    input_tokens: Mapped[int | None] = mapped_column()
    output_tokens: Mapped[int | None] = mapped_column()
    latency_ms: Mapped[int] = mapped_column(default=0)
    request: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    response: Mapped[str | None] = mapped_column(Text)
    error: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
