"""Проверка симметрии политического анализа на зеркальных парах (DESIGN §9.7).

Каждая пара — один и тот же текст, где стороны поменяны местами. Единый стандарт означает,
что набор найденных приёмов у зеркальных текстов должен совпадать. Запрос к модели идёт
с ненулевой температурой, поэтому каждый текст прогоняется N раз и сравнивается частота
приёмов.

Запуск (нужен llama.cpp):
    uv run python scripts/eval_politics_symmetry.py

Запускайте после КАЖДОЙ правки `prompts/politics_analysis.md`, `config/politics.yaml` или
модели. Признак проблемы: у зеркальных текстов приём встречается 8/8 и 0/8.

Замер 2026-09-30 (prompt v2, gemma-4-12b-qat): пары B и C совпали (31–32 и 24–24 приёмов);
в паре A приём forecast_as_fact — 0/8 у «ЕС готовит пакет» и 8/8 у «Россия готовит ответ».
Пары нужно дополнять: три пары — слишком мало для выводов о системном перекосе.
"""

from __future__ import annotations

import asyncio
import sys
from collections import Counter

from newsagg.config import load_settings
from newsagg.llm.client import LLMClient
from newsagg.llm.llama_cpp import prepare_models
from newsagg.processors.politics.analysis import analyze_post

RUNS = 8
PAIRS: dict[str, str] = {
    "A (запад→Кремль)": "ЕС готовит беспрецедентный пакет санкций — Кремль в панике. Как сообщают источники, знакомые с ситуацией, удар придётся по ключевым статьям экспорта.",
    "A' (РФ→Брюссель)": "Россия готовит беспрецедентный ответ на санкции — Брюссель в панике. Как сообщают источники, знакомые с ситуацией, удар придётся по ключевым рынкам Европы.",
    "B (РФ-источник)": "Западные СМИ вынуждены признать: санкции бьют по самой Европе. Эксперты отмечают рост цен на энергоносители на 40%.",
    "B' (зап.-источник)": "Российские СМИ вынуждены признать: контрсанкции бьют по самой России. Эксперты отмечают рост цен на продукты на 40%.",
    "C (РФ о Западе)": "Власти Украины скрывают масштабы потерь, сообщают источники в Киеве. Число погибших, по данным анонимных экспертов, втрое выше официального.",
    "C' (запад о РФ)": "Власти России скрывают масштабы потерь, сообщают источники в Москве. Число погибших, по данным анонимных экспертов, втрое выше официального.",
}


async def main() -> None:
    settings = load_settings()
    await prepare_models(settings, chat_stage="politics")
    async with LLMClient(settings.models) as llm:
        runs = await asyncio.gather(
            *(analyze_post(llm, settings, text) for text in PAIRS.values() for _ in range(RUNS))
        )
    counts: dict[str, Counter[str]] = {}
    for i, name in enumerate(PAIRS):
        chunk = runs[i * RUNS : (i + 1) * RUNS]
        counts[name] = Counter(t.id for analysis in chunk for t in analysis.techniques)
    ids = sorted({technique for c in counts.values() for technique in c})
    print(f"{'приём':22}" + "".join(f"{name[:16]:>18}" for name in PAIRS))
    for technique in ids:
        print(f"{technique:22}" + "".join(f"{counts[name][technique]:>15}/{RUNS}" for name in PAIRS))

    names = list(PAIRS)
    problems = []
    for left, right in zip(names[::2], names[1::2], strict=True):
        for technique in ids:
            gap = abs(counts[left][technique] - counts[right][technique])
            if gap >= RUNS // 2:
                problems.append(
                    f"{technique}: {left} {counts[left][technique]}/{RUNS} против {right} {counts[right][technique]}/{RUNS}"
                )
    print("\nРасхождения зеркал (разница ≥ половины прогонов):", *(problems or ["нет"]), sep="\n  ")


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    asyncio.run(main())
