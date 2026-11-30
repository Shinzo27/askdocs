"""History helpers: the parts that are logic rather than SQL.

The SQL half (ownership filtering, cascades) is exercised end-to-end against a
live database; these cover the pure functions that decide what a title looks
like and which verdicts are legal, because those are the ones that quietly
widen a contract.
"""

from __future__ import annotations

from askdocs_api.history import TITLE_CHARS, VERDICTS, title_from


def test_title_collapses_whitespace() -> None:
    assert title_from("How   much\tcan I deduct\nunder 80C?") == (
        "How much can I deduct under 80C?"
    )


def test_short_title_is_kept_whole() -> None:
    assert title_from("80C tuition fees") == "80C tuition fees"


def test_long_title_is_truncated_with_an_ellipsis() -> None:
    question = (
        "What is the deduction available for a taxpayer who pays tuition fees "
        "for two children"
    )
    title = title_from(question)
    assert len(title) <= TITLE_CHARS
    assert title.endswith("…")
    assert not title.endswith(" …")


def test_verdicts_match_the_documented_set() -> None:
    assert {
        "helpful",
        "wrong_citation",
        "wrong_fact",
        "refused_wrongly",
        "other",
    } == VERDICTS
