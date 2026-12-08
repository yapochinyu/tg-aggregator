"""MODULE_CONTRACT: storage/enums.py
PURPOSE: enumerations stored in the database as strings (DESIGN §6)
LINKS: DESIGN §6, storage.models.str_enum
KEYWORDS: enum, StrEnum, IntEnum, status, mode, kind, relation, reaction, vacancy level
INVARIANTS: enums used as model columns are persisted, so changing a stored value needs a data migration;
    MaterialType is not persisted (PostLabel.material_type is plain text) and its values are duplicated in
    llm.schemas.MaterialTypeLiteral; LinkRelation values are Russian strings shown to the user and the model.
"""

from __future__ import annotations

from enum import IntEnum, StrEnum


class ChannelMode(StrEnum):
    """PURPOSE: channel processing mode (DESIGN §5.3): auto, vacancies, or ignore."""

    AUTO = "auto"
    VACANCIES = "vacancies"
    IGNORE = "ignore"


class PostKind(StrEnum):
    """PURPOSE: post kind from labeling: content, or noise (noise posts get no tags)."""

    CONTENT = "content"
    NOISE = "noise"


class PostForm(StrEnum):
    """PURPOSE: post form from labeling (DESIGN §9.1): short or long text, article link, vacancy."""

    SHORT = "short"
    LONG = "long"
    ARTICLE_LINK = "article_link"
    VACANCY = "vacancy"


class MaterialType(StrEnum):
    """PURPOSE: material types of a post, with Russian values.
    INVARIANTS: not used by code yet; the same values are duplicated in llm.schemas.MaterialTypeLiteral.
    """

    NEWS = "новость"
    ANALYSIS = "разбор"
    RESEARCH = "исследование"
    REVIEW = "обзор"
    OPINION = "мнение"
    TUTORIAL = "туториал"
    VACANCY = "вакансия"
    ANNOUNCEMENT = "анонс"


class AreaStatus(StrEnum):
    """PURPOSE: area lifecycle (DESIGN §9.2): candidate, active, muted, merged."""

    CANDIDATE = "candidate"
    ACTIVE = "active"
    MUTED = "muted"
    MERGED = "merged"


class PageForm(StrEnum):
    """PURPOSE: page form and size rules (DESIGN §9.3): post, story, article."""

    POST = "post"
    STORY = "story"
    ARTICLE = "article"


class PageStatus(StrEnum):
    """PURPOSE: page state: dirty - must be (re)generated; ready - done; frozen - its day is closed."""

    DIRTY = "dirty"
    READY = "ready"
    FROZEN = "frozen"


class LinkRelation(StrEnum):
    """PURPOSE: relation types between pages (DESIGN §9.4); values are Russian, shown to the user."""

    CONTINUES = "продолжение-события"
    SAME_SUBJECT = "тот-же-предмет"
    RELATED = "по-теме"
    CONTRADICTS = "противоречит"


class AssignedBy(StrEnum):
    """PURPOSE: who set a link, alias, or post attachment: the model (llm), the user, or code (auto)."""

    LLM = "llm"
    USER = "user"
    AUTO = "auto"


class CaseStatus(StrEnum):
    """PURPOSE: state of a media case in the registry: candidate, confirmed, disputed.
    INVARIANTS: not used by code yet; only the MediaCase.status column refers to it (DESIGN §9.7).
    """

    CANDIDATE = "candidate"
    CONFIRMED = "confirmed"
    DISPUTED = "disputed"


class VacancyStatus(StrEnum):
    """PURPOSE: planned user status of a vacancy (new by default).
    INVARIANTS: not used by UI or services yet (DESIGN §9.8); only the Vacancy.status column refers to it.
    """

    NEW = "new"
    INTERESTING = "interesting"
    APPLIED = "applied"
    HIDDEN = "hidden"


class VacancyKind(StrEnum):
    """PURPOSE: what kind of post reached the Vacancies tab (DESIGN §9.8)."""

    VACANCY = "vacancy"  # one vacancy
    INTERNSHIP = "internship"  # internship intake
    INTERNSHIP_INFO = "internship_info"  # useful info about internships: digests, tips, programs
    DIGEST = "digest"  # digest of several vacancies
    OTHER = "other"  # neither a vacancy nor about internships - not shown in the tab


class EventKind(StrEnum):
    """PURPOSE: event categories used by the events stage and tab (DESIGN §9.12)."""

    HACKATHON = "hackathon"
    EVENT = "event"
    COMPETITION = "competition"


class VacancyLevel(StrEnum):
    """PURPOSE: seniority level of a vacancy; stored as strings in `vacancies.levels`."""

    INTERN = "intern"
    JUNIOR = "junior"
    MIDDLE = "middle"
    SENIOR = "senior"
    LEAD = "lead"


class Reaction(IntEnum):
    """PURPOSE: user reaction: -1 dislike, 0 none, +1 like; kept for future recommendations (DESIGN §9.11)."""

    DISLIKE = -1
    NONE = 0
    LIKE = 1


class RunStatus(StrEnum):
    """PURPOSE: status of a processing run."""

    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


class StageStatus(StrEnum):
    """PURPOSE: status of one stage for one day; drives resuming (ADR-0006)."""

    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"
