"""The section-title prior: the two misses that motivated it, and its guard rails.

These are the real questions from the Week 1 subset that failed retrieval, not
invented strings - if the prior stops matching them, the eval will show it.
"""

from __future__ import annotations

from askdocs_api.retrieval import title_overlap

Q011 = "When is profit on sale of a capital asset charged as capital gains?"
Q018 = "Who must compulsorily register under GST regardless of turnover?"


def test_capital_gains_title_matches_the_question_that_missed_it() -> None:
    # Section 45 was absent from both retrievers' top 50 while the cross-encoder
    # scored its text 0.9564. The title is the signal that was being thrown away.
    assert title_overlap(Q011, "Capital gains") > 0.9


def test_registration_title_matches_the_gst_question() -> None:
    assert title_overlap(Q018, "Compulsory registration in certain cases") > 0


def test_a_single_common_word_is_not_a_match() -> None:
    # "Income" and "Act" title half the statute; promoting them is noise.
    assert title_overlap("What is the income of a company?", "Income") == 0.0
    assert title_overlap("What is the penalty for late filing?", "Returns") == 0.0


def test_unrelated_title_scores_zero() -> None:
    assert title_overlap(Q011, "Penalty for failure to furnish returns") == 0.0


def test_short_title_needs_two_shared_words_or_one_long_one() -> None:
    # "Capital gains" shares two words: accepted. "Gains" alone: one short word,
    # rejected. "Registration" alone: long enough, accepted.
    assert title_overlap("capital gains on shares", "Capital gains") > 0
    assert title_overlap("capital gains on shares", "Gains") == 0.0
    assert title_overlap("registration is compulsory for exporters", "Registration") > 0


def test_overlap_is_case_and_suffix_insensitive() -> None:
    assert title_overlap("When must a person be REGISTERED?", "Registration") > 0
    assert title_overlap("appeals to the tribunal", "Appeal") > 0
