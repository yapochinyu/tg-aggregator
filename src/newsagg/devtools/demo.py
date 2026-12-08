"""MODULE_CONTRACT: devtools/demo.py
PURPOSE: fictional demo channels and posts for development without Telegram (`newsagg seed-demo`).
LINKS: DESIGN §2 (scenarios S5-S7), cli.main, storage.repositories.PostRepository.add_if_new
KEYWORDS: demo data, seed, fictional channels, matching and link scenarios, development
RATIONALE: day 0 (the day before yesterday) holds the source stories; day 1 (yesterday) covers the cases
    listed in DESIGN §2: continuation (EU 20th sanctions package), contradiction (LNG left out, while day 0
    said it might be in), additions (Jina v5 test, Dunning-Kruger meta-analysis, key-rate remarks),
    new stories (key-rate decision, OFZ placement), longread (transformers), noise (trip, course discount),
    vacancy (Middle Data Scientist post). See POSTS.
"""

from __future__ import annotations

from datetime import datetime, time, timedelta

from newsagg.config import Settings
from newsagg.pipeline.days import DayClock
from newsagg.sources.base import ChannelInfo, RawPost
from newsagg.storage.db import Database
from newsagg.storage.repositories import ChannelRepository, PostRepository

DEMO_TG_ID_BASE = 9_900_000_000

CHANNELS = {
    "econ": "[демо] Экономика без воды",
    "psy": "[демо] Психология без мифов",
    "ml": "[демо] ML-заметки",
    "geo": "[демо] Геополитика",
    "life": "[демо] Личный блог",
    "jobs": "[демо] DS-вакансии",
}

LONGREAD = (
    "Большая статья: «Как устроены трансформеры: полный разбор архитектуры от attention до RoPE». "
    "Разбираем по шагам: зачем нужен механизм внимания, как считается self-attention, почему "
    "multi-head, что такое позиционное кодирование и чем RoPE лучше синусоидального. "
) * 12 + "Ссылка: https://example.com/transformers-deep-dive"

# (day: 0 = the day before yesterday, 1 = yesterday; hour; channel key; text)
POSTS: list[tuple[int, int, str, str]] = [
    (
        0,
        9,
        "geo",
        "ЕС начал обсуждение 20-го пакета санкций против России, в него могут войти ограничения на СПГ",
    ),
    (0, 11, "ml", "Jina выпустила модель эмбеддингов v5: мультиязычная, на MTEB-ru обходит bge-m3"),
    (
        0,
        15,
        "psy",
        "Разбираю статью, где эффект Даннинга-Крюгера воспроизводят на случайных данных: "
        "возможно, это статистический артефакт, а не свойство психики",
    ),
    (
        1,
        9,
        "econ",
        "Банк России оставил ключевую ставку 16%. В релизе: инфляция устойчива, снижение "
        "будут оценивать на следующих заседаниях",
    ),
    (1, 10, "geo", "ЕС утвердил 20-й пакет санкций. Ограничения на СПГ в итоговую версию не вошли"),
    (
        1,
        11,
        "econ",
        "Набиуллина на пресс-конференции: инфляционные ожидания населения выросли до 13%, "
        "снижать ставку рано",
    ),
    (1, 12, "ml", "Потестил Jina v5 на поиске по юридическим документам: recall@10 на 8% выше, чем у bge-m3"),
    (
        1,
        13,
        "psy",
        "Новый метаанализ на 50 тыс. участников подтверждает эффект Даннинга-Крюгера даже "
        "после поправки на регрессию к среднему",
    ),
    (1, 14, "econ", "Минфин разместил ОФЗ на 200 млрд рублей, спрос в 2 раза превысил предложение"),
    (1, 15, "ml", LONGREAD),
    (1, 16, "life", "Наконец доехали до Карелии, фоток будет много!"),
    (
        1,
        17,
        "jobs",
        "Вакансия: Middle Data Scientist в ExampleTech, рекомендательные системы, Python, "
        "PySpark, от 300к, удалёнка. Писать @hr_example",
    ),
    (1, 18, "life", "Скидка 30% на мой курс по личной эффективности до пятницы!"),
    (
        1, 19, "ml",
        "Открыта регистрация на хакатон Example Data Jam https://example.com/data-jam "
        "и соревнование Example ML Cup https://example.org/ml-cup — приглашаем участников!",
    ),
]


def seed_demo(settings: Settings, db: Database) -> str:
    """PURPOSE: add the demo channels and the demo posts for the day before yesterday and yesterday.
    INVARIANTS: days are counted from DayClock.today() (the user's local day); channels are upserted by fixed
        demo tg_id values; posts go through add_if_new, so a repeated call adds no duplicates.
    Returns: a one-line summary for the console.
    """
    clock = DayClock.from_settings(settings)
    yesterday = clock.today() - timedelta(days=1)
    days = [yesterday - timedelta(days=1), yesterday]
    added = 0
    with db.session() as s:
        channels = ChannelRepository(s)
        posts = PostRepository(s)
        channel_ids = {}
        for n, (key, title) in enumerate(CHANNELS.items()):
            channel = channels.upsert(
                ChannelInfo(tg_id=DEMO_TG_ID_BASE + n, title=title, username=f"demo_{key}")
            )
            channel_ids[key] = channel.id
        for msg_id, (day_index, hour, key, text) in enumerate(POSTS, start=1):
            day = days[day_index]
            local = datetime.combine(day, time(hour, 0), tzinfo=clock.tz)
            raw = RawPost(
                tg_msg_id=msg_id,
                posted_at=local,
                text=text,
                url=f"https://t.me/demo_{key}/{msg_id}",
                links=tuple(w for w in text.split() if w.startswith("https://")),
            )
            if posts.add_if_new(channel_ids[key], raw, local_date=clock.local_date(local), run_id=None):
                added += 1
    return (
        f"Демо-постов добавлено: {added} (дни {days[0]:%d.%m} и {days[1]:%d.%m}). "
        "Дальше: newsagg run --no-fetch"
    )
