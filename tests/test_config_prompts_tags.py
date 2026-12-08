from newsagg.config import load_settings
from newsagg.llm.prompts import load_prompt
from newsagg.processors.tags import normalize_tag_string


def test_stage_config_merges_defaults() -> None:
    models = load_settings().models
    labeling = models.for_stage("labeling")
    assert labeling.max_tokens == 400
    assert labeling.reasoning_effort == "none"
    assert labeling.concurrency == 1
    assert labeling.model == models.chat_model
    assert models.for_stage("tag_normalization").concurrency == 1
    assert models.for_stage("unknown_stage").max_tokens == models.default_stage.max_tokens


def test_all_prompts_load_and_render() -> None:
    settings = load_settings()
    for name in ("labeling", "matching", "page_generation", "tag_normalization", "vacancies"):
        assert load_prompt(settings.prompts_dir, name).template
    assert "2026-09-12" in load_prompt(settings.prompts_dir, "matching").render(today="2026-09-12")
    rendered = load_prompt(settings.prompts_dir, "page_generation").render(
        instruction="И", interest_criteria="К", limits="Л"
    )
    assert "$" not in rendered


def test_normalize_tag_string() -> None:
    assert normalize_tag_string("#Data Science / NLP") == "data-science/nlp"
    assert normalize_tag_string("Психология/Когнитивные  искажения") == "психология/когнитивные-искажения"
    assert normalize_tag_string("ёлка_дед мороз") == "елка-дед-мороз"
    assert normalize_tag_string("a/b/c") == "a/b"
    assert normalize_tag_string("  #  ") is None
