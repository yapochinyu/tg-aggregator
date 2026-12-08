from newsagg.llm.citations import Ref, cited_refs, render_html, strip_markers, to_canonical

LABELS = {"P1": Ref("post", 10), "P2": Ref("post", 20), "P3": Ref("post", 30), "S1": Ref("page", 7)}


def test_to_canonical_accepts_all_label_formats() -> None:
    text, unknown = to_canonical("A [P1]. B [P1, P3]. C [P2][P3]. D [P9]. E [S1]", LABELS)
    assert "A {{post:10}}." in text
    assert "B {{post:10}}{{post:30}}." in text
    assert "C {{post:20}}{{post:30}}." in text
    assert "[P9]" not in text
    assert "{{page:7}}" in text
    assert unknown == {"P9"}


def test_cited_refs_in_order_without_duplicates() -> None:
    text, _ = to_canonical("[P2] x [P1][P2] [S1]", LABELS)
    assert cited_refs(text) == [Ref("post", 20), Ref("post", 10), Ref("page", 7)]


def test_render_html_numbers_paragraphs_and_escaping() -> None:
    text, _ = to_canonical("Ставка 16% [P1, P2].\n\nРубль укрепился [P2] <b>", LABELS)
    html = render_html(text, post_numbers={10: 1, 20: 2}, page_titles={})
    assert html.count("<p>") == 2
    assert "16%<sup>1,2</sup>." in html  # пробел перед номером поглощён
    assert "<sup>2</sup>" in html
    assert "&lt;b&gt;" in html


def test_render_html_page_reference_without_inline_numbers() -> None:
    text, _ = to_canonical("Ранее [S1][P1].", LABELS)
    html = render_html(text, post_numbers={10: 1}, page_titles={7: "Старый сюжет"}, inline=False)
    assert "Ранее (см. «Старый сюжет»)." in html
    assert "<sup>" not in html


def test_strip_markers() -> None:
    text, _ = to_canonical("Факт [P1].", LABELS)
    assert strip_markers(text) == "Факт."
