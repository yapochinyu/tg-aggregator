"""MODULE_CONTRACT: services/__init__.py
PURPOSE: service layer with the data the UI needs (ADR-0001). The UI reaches data through Services;
    the one exception is ui/app.py startup, which uses Database and RunRepository.mark_interrupted.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from newsagg.services.channels import ChannelService
    from newsagg.services.events import EventService
    from newsagg.services.feed import FeedService
    from newsagg.services.marks import MarkService
    from newsagg.services.preferences import PreferenceService
    from newsagg.services.runs import RunService
    from newsagg.services.vacancies import VacancyService


@dataclass(frozen=True)
class Services:
    """PURPOSE: the services the UI receives; built in `ui.app.run_app`."""

    feed: FeedService
    runs: RunService
    marks: MarkService
    vacancies: VacancyService
    events: EventService
    channels: ChannelService
    preferences: PreferenceService
