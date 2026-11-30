"""Hybrid retrieval: dense ∥ full-text → Reciprocal Rank Fusion → rerank → dedupe.

Why each step exists (ADR-003):

* dense alone misses exact statutory phrasing ("notwithstanding anything
  contained in"), because the words carry little semantic weight;
* full-text alone misses paraphrase ("deduction for my kid's school fees");
* RRF is rank-based, so cosine similarity and `ts_rank_cd` never have to be
  calibrated against each other - pretending those two numbers are comparable is
  the bug this design avoids;
* the cross-encoder sees query and passage together, which is where most of the
  accuracy on short statute passages comes from;
* two chunks of the same section would otherwise eat the whole prompt, so the
  final selection is section-aware.
"""

from __future__ import annotations

import math
import re
import time
from dataclasses import dataclass, field
from typing import Any

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from askdocs_api.config import get_settings
from askdocs_api.embeddings import embed_query

_COLUMNS = """c.id, c.doc_id, c.section, c.section_title, c.chapter, c.page,
           c.chunk_index, c.text, c.chars,
           d.title AS doc_title, d.vintage, d.applies_to_ay, d.doc_type"""

_SELECT = f"""
    SELECT {_COLUMNS}
      FROM chunks c
      JOIN documents d ON d.doc_id = c.doc_id
"""


@dataclass(slots=True)
class Candidate:
    """One passage on its way from the database to the prompt."""

    chunk_id: str
    doc_id: str
    doc_title: str
    doc_type: str
    vintage: str | None
    applies_to_ay: str | None
    section: str | None
    section_title: str | None
    chapter: str | None
    page: int | None
    text: str
    chars: int
    scores: dict[str, float] = field(default_factory=dict)

    @property
    def label(self) -> str:
        """`doc · section · chapter · page · vintage` - the citation's address."""
        bits = [self.doc_title]
        if self.section:
            bits.append(f"Section {self.section}")
        if self.chapter:
            bits.append(f"Chapter {self.chapter}")
        if self.page:
            bits.append(f"p. {self.page}")
        if self.vintage:
            bits.append(f"(as on {self.vintage})")
        return " — ".join(bits)


@dataclass(slots=True)
class RetrievalResult:
    candidates: list[Candidate]  # fused, pre-rerank (for the debug view)
    reranked: list[Candidate]  # cross-encoder order, pre-dedupe (for recall@10)
    selected: list[Candidate]  # what goes into the prompt
    fused_count: int
    retrieval_ms: int
    rerank_ms: int
    degraded: str | None = None

    @property
    def top_score(self) -> float:
        return self.selected[0].scores.get("rerank", 0.0) if self.selected else 0.0


def _row_to_candidate(row: Any) -> Candidate:
    return Candidate(
        chunk_id=row.id,
        doc_id=row.doc_id,
        doc_title=row.doc_title,
        doc_type=row.doc_type,
        vintage=row.vintage,
        applies_to_ay=row.applies_to_ay,
        section=row.section,
        section_title=row.section_title,
        chapter=row.chapter,
        page=row.page,
        text=row.text,
        chars=row.chars,
    )


def _scope_clause(doc_scope: list[str] | None, alias: str = "c") -> tuple[str, dict[str, Any]]:
    if not doc_scope:
        return "", {}
    return f" AND {alias}.doc_id = ANY(:doc_scope)", {"doc_scope": doc_scope}



# Which instrument a question is about, when it says so. Three of the four Week 1
# misses were the right section number inside the wrong document: both Acts are in
# one index and a question that does not name its vintage leaves the retriever to
# guess. Reading the instrument out of the question is the cheapest half of that
# fix and it is measurable.
_ACT_1961_RE = re.compile(r"\b(1961|income[- ]tax act,?\s*1961)\b", re.IGNORECASE)
_ACT_2025_RE = re.compile(r"\b(2025|income[- ]tax act,?\s*2025)\b", re.IGNORECASE)
_GST_RE = re.compile(r"\b(cgst|gst|goods and services tax)\b", re.IGNORECASE)


def infer_doc_scope(question: str) -> list[str] | None:
    """Documents the question names, or None to search everything."""
    scopes: list[str] = []
    if _ACT_1961_RE.search(question):
        scopes.append("it-act-1961")
    if _ACT_2025_RE.search(question):
        scopes.extend(["it-act-2025", "it-rules-2026"])
    if _GST_RE.search(question):
        scopes.extend(["cgst-act-2017", "cgst-rules-2017"])
    return list(dict.fromkeys(scopes)) or None


async def dense_search(
    session: AsyncSession, query: str, limit: int, doc_scope: list[str] | None
) -> list[Candidate]:
    vector = embed_query(query)
    literal = "[" + ",".join(f"{v:.6f}" for v in vector.tolist()) + "]"
    clause, params = _scope_clause(doc_scope)
    sql = f"""
        SELECT {_COLUMNS},
               1 - (c.embedding <=> CAST(:vector AS vector)) AS dense_sim
          FROM chunks c
          JOIN documents d ON d.doc_id = c.doc_id
         WHERE c.embedding IS NOT NULL AND NOT c.omitted{clause}
         ORDER BY c.embedding <=> CAST(:vector AS vector)
         LIMIT :limit
    """
    rows = (await session.execute(text(sql), {"vector": literal, "limit": limit, **params})).all()
    found = []
    for rank, row in enumerate(rows, start=1):
        candidate = _row_to_candidate(row)
        candidate.scores["dense"] = float(row._mapping.get("dense_sim") or 0.0)
        candidate.scores["dense_rank"] = float(rank)
        found.append(candidate)
    return found


async def lexical_search(
    session: AsyncSession,
    query: str,
    limit: int,
    doc_scope: list[str] | None,
    terms: int | None = None,
) -> list[Candidate]:
    """Full-text candidates ranked by inverse document frequency.

    Three measured failures shaped this, in order:

    * `websearch_to_tsquery` ANDs every term, so a natural-language question
      matched almost nothing (recall@10 0.08);
    * a plain OR ranked with `ts_rank_cd`, which knows term frequency and proximity
      but not rarity - "deduct" appears in 1,653 chunks, "80C" in 12, so the common
      stem won (recall@10 0.16);
    * keeping only the rarest terms was worse still (0.32 at best): rarity is not
      informativeness, and "regardless" is rarer than "registration".

    So every lexeme is kept and each contributes `1/(1+ndoc)` when the chunk
    matches it - a document-frequency weight computed from `lexeme_stats`, which
    `load_db.py` rebuilds from `ts_stat` on load. A chunk that matches "80C" gains
    more than one that only says "deduction" seven times. This is a lexical
    relevance model that knows what the corpus is about, which is what makes the
    second retriever worth its latency next to the dense one.
    """
    clause, params = _scope_clause(doc_scope)
    lexical_terms = terms or get_settings().lexical_terms
    sql = f"""
        WITH qlex AS (
            SELECT DISTINCT lexeme
              FROM unnest(to_tsvector('english', :q_text))
             WHERE length(lexeme) > 1
        ), weighted AS (
            SELECT q.lexeme, 1.0 / (1 + coalesce(s.ndoc, 1)) AS weight
              FROM qlex q
              LEFT JOIN lexeme_stats s ON s.lexeme = q.lexeme
             ORDER BY weight DESC
             LIMIT :terms
        ), tsq AS (
            SELECT to_tsquery('english',
                       array_to_string(ARRAY(SELECT lexeme FROM weighted), ' | ')) AS q
        )
        SELECT {_COLUMNS},
               sum(w.weight) AS lexical
          FROM chunks c
          JOIN documents d ON d.doc_id = c.doc_id
          CROSS JOIN tsq
          JOIN weighted w ON c.tsv @@ to_tsquery('english', w.lexeme)
         WHERE c.tsv @@ tsq.q AND NOT c.omitted{clause}
         GROUP BY c.id, d.doc_id
         ORDER BY lexical DESC
         LIMIT :limit
    """
    try:
        rows = (await session.execute(
            text(sql), {"q_text": query, "limit": limit, "terms": lexical_terms, **params}
        )).all()
    except Exception:
        return []
    found = []
    for rank, row in enumerate(rows, start=1):
        candidate = _row_to_candidate(row)
        candidate.scores["lexical"] = float(row._mapping.get("lexical") or 0.0)
        candidate.scores["lexical_rank"] = float(rank)
        found.append(candidate)
    return found


def reciprocal_rank_fusion(
    dense: list[Candidate], lexical: list[Candidate], k: int = 60
) -> list[Candidate]:
    """RRF: score = Σ 1/(k + rank), rank starting at 1 in each list."""
    merged: dict[str, Candidate] = {}
    for listing in (dense, lexical):
        for rank, candidate in enumerate(listing, start=1):
            existing = merged.get(candidate.chunk_id)
            if existing is None:
                candidate.scores["rrf"] = 1.0 / (k + rank)
                merged[candidate.chunk_id] = candidate
            else:
                existing.scores["rrf"] = existing.scores.get("rrf", 0.0) + 1.0 / (k + rank)
                for name in ("dense", "lexical", "dense_rank", "lexical_rank"):
                    if name in candidate.scores:
                        existing.scores.setdefault(name, candidate.scores[name])
    return sorted(merged.values(), key=lambda c: c.scores["rrf"], reverse=True)


_reranker: Any = None


def _cross_encoder() -> Any:
    global _reranker
    if _reranker is None:
        from sentence_transformers import CrossEncoder

        _reranker = CrossEncoder(get_settings().rerank_model, device="cpu")
    return _reranker


def rerank_input(candidate: Candidate) -> str:
    """What the cross-encoder sees: the citation address, then the passage.

    Feeding raw chunk text scored worse than the dense baseline on questions that
    name a section ("...under section 80C..."), because a chunk body often never
    repeats its own number. Prefixing `Section · title` gives the reranker the same
    handle the question uses - the section is the citation unit, so it belongs in
    the model's input as well as in the answer.
    """
    bits = []
    if candidate.section:
        bits.append(f"Section {candidate.section}")
    if candidate.section_title:
        bits.append(candidate.section_title)
    if candidate.doc_title:
        bits.append(f"({candidate.doc_title})")
    return (" — ".join(bits) + ": " + candidate.text) if bits else candidate.text


def rerank(query: str, candidates: list[Candidate]) -> list[Candidate]:
    """Cross-encoder score for (query, passage); returns a new sorted list."""
    if not candidates:
        return []
    settings = get_settings()
    # `RERANK_LABEL=0` scores the raw passage instead of `Section — title — doc: text`.
    # It exists because prompt_coverage disagrees with hit@1 about which input is
    # better, and only a measured comparison settles that.
    pairs = [
        (query, rerank_input(c) if settings.rerank_label else c.text) for c in candidates
    ]
    scores = _cross_encoder().predict(pairs, batch_size=32, show_progress_bar=False)
    for candidate, score in zip(candidates, scores, strict=True):
        # `predict` returns raw logits (sentence-transformers >= 4), not the 0..1
        # relevance the refusal threshold was written against: on Windows a
        # clearly relevant pair scored -4.8 and every question was refused at
        # tau=0.35. The sigmoid is monotonic, so ranking is untouched and only
        # the threshold regains its meaning.
        candidate.scores["rerank"] = _sigmoid(float(score))
    return sorted(candidates, key=lambda c: c.scores["rerank"], reverse=True)


def _sigmoid(x: float) -> float:
    """Logit -> probability, without overflowing on extreme scores."""
    if x >= 0:
        return 1.0 / (1.0 + math.exp(-x))
    z = math.exp(x)
    return z / (1.0 + z)


def dedupe_by_section(
    candidates: list[Candidate], top_k: int, per_section: int = 1
) -> list[Candidate]:
    """Take the best passage per section first, then fill up to `top_k`.

    A second pass allows a second chunk from a section (cap 2) so a genuinely
    multi-paragraph provision can still answer, without one section taking the
    whole context window.
    """
    chosen: list[Candidate] = []
    used: dict[tuple[str, str | None], int] = {}

    for candidate in candidates:
        key = (candidate.doc_id, candidate.section)
        if used.get(key, 0) < per_section:
            chosen.append(candidate)
            used[key] = used.get(key, 0) + 1
        if len(chosen) == top_k:
            return chosen

    if len(chosen) < top_k:
        for candidate in candidates:
            if candidate in chosen:
                continue
            key = (candidate.doc_id, candidate.section)
            if used.get(key, 0) < 2:
                chosen.append(candidate)
                used[key] = used.get(key, 0) + 1
            if len(chosen) == top_k:
                break
    return chosen


def apply_rrf_floor(
    selected: list[Candidate], fused: list[Candidate], top_k: int, slots: int
) -> list[Candidate]:
    """Re-admit sections RRF ranked highly that the cross-encoder dropped.

    RRF is the recall stage and the cross-encoder is the precision stage, but the
    reranker can delete the right section outright - prompt coverage fell from 0.89
    (RRF alone) to 0.83 with rerank. The floor keeps rerank's *order* and only
    restores what RRF had already earned, appending at most `slots` extra sources so
    the prompt cannot grow without bound. Sections are compared by (doc_id, section)
    because "section 80C" exists in more than one instrument.

    Disabled when slots is 0, which is what RERANK_RRF_FLOOR=0 does.
    """
    if slots <= 0:
        return selected
    have = {(c.doc_id, c.section) for c in selected}
    floor_sections: list[tuple[str, str | None]] = []
    for candidate in fused:
        key = (candidate.doc_id, candidate.section)
        if key not in have:
            floor_sections.append(key)
            have.add(key)
        if len(floor_sections) == slots:
            break
    if not floor_sections:
        return selected
    wanted = set(floor_sections)
    additions = [c for c in fused if (c.doc_id, c.section) in wanted]
    # keep fused order (RRF rank), then the rerank order for everything else
    return [*selected, *additions[:slots]]


# --- section-title prior -----------------------------------------------------
# Two measured misses share one shape.
#
# q011 "When is profit on sale of a capital asset charged as capital gains?" never
# put section 45 - title: "Capital gains" - into either retriever's top 50, while
# the cross-encoder scored that same chunk 0.9564 when handed it directly. q018
# "Who must compulsorily register under GST regardless of turnover?" did retrieve
# section 24, but the reranker scored it 0.0004 against text that says
# "notwithstanding" where the user says "regardless".
#
# A stronger reranker was tested and rejected: bge-reranker-base gave the same
# recall, worse MRR (0.72 vs 0.79) and p95 9,288 ms vs 1,735 ms on identical
# candidates. So the missing signal is not model quality - it is the section
# title, which a concept question tends to quote verbatim and which neither the
# dense index nor the full-text index surfaces on its own.
#
# Both halves are needed: injection gets a title-matched section that retrieval
# never ranked into the pool, and the boost lifts it once reranked. The boost
# lands in scores["final"]; scores["rerank"] stays the model's honest opinion.

_TITLE_STOP = {
    "the", "and", "for", "under", "with", "from", "that", "this", "shall", "may",
    "not", "any", "all", "such", "its", "who", "which", "when", "what", "how",
    "into", "upon", "thereof", "therein", "also", "been", "have", "has",
}


def _stems(value: str) -> dict[str, int]:
    """Word -> longest original spelling. Prefix stems, not linguistically exact.

    A real stemmer would not fit in this file, and the pairs that matter are
    morphological families: "compulsorily"/"compulsory", "register"/"registration",
    "appeal"/"appeals". Six-character prefixes cover those; the recorded original
    length is kept so a single shared word still has to be distinctive.
    """
    out: dict[str, int] = {}
    for word in re.findall(r"[a-z]+", value.lower()):
        if len(word) < 3 or word in _TITLE_STOP:
            continue
        stem = word[:6] if len(word) >= 6 else word
        out[stem] = max(out.get(stem, 0), len(word))
    return out


def title_overlap(query: str, title: str | None) -> float:
    """Share of the title's words the question also uses, 0..1; 0 means "no".

    Two shared words, or one of seven letters or more, before anything counts: a
    single common word ("income", "gains") appears in hundreds of titles and
    would promote noise instead of the section the question is about.
    """
    if not title:
        return 0.0
    title_words = _stems(title)
    if not title_words:
        return 0.0
    query_words = _stems(query)
    shared = title_words.keys() & query_words.keys()
    if not shared:
        return 0.0
    longest = max(query_words[stem] for stem in shared)
    if len(shared) < 2 and longest < 7:
        return 0.0
    return len(shared) / len(title_words)


_TITLE_ROWS: list[tuple[str, str | None, str | None, str]] | None = None


async def _title_rows(session: AsyncSession) -> list[tuple[str, str | None, str | None, str]]:
    """First chunk of every section, with its title. Cached per process.

    The cache is safe because the corpus is pinned at startup (`corpus_hash` in
    /healthz); a reloaded corpus is a restarted process.
    """
    global _TITLE_ROWS
    if _TITLE_ROWS is None:
        rows = (
            await session.execute(
                text(
                    """
                    select distinct on (doc_id, section)
                           doc_id, section, section_title, id
                    from chunks
                    where section_title is not null and not omitted
                    order by doc_id, section, chunk_index
                    """
                )
            )
        ).all()
        _TITLE_ROWS = [(row[0], row[1], row[2], row[3]) for row in rows]
    return _TITLE_ROWS


async def title_candidates(
    session: AsyncSession, query: str, limit: int, doc_scope: list[str] | None
) -> list[Candidate]:
    """Sections whose title the question quotes, as ready-to-rerank candidates."""
    if limit <= 0:
        return []
    scored: list[tuple[float, str, str | None]] = []
    for doc_id, section, title, chunk_id in await _title_rows(session):
        if doc_scope and doc_id not in doc_scope:
            continue
        overlap = title_overlap(query, title)
        if overlap > 0:
            scored.append((overlap, chunk_id, section))
    if not scored:
        return []

    scored.sort(reverse=True)
    chosen = scored[:limit]
    ids = [chunk_id for _, chunk_id, _ in chosen]
    overlaps = {chunk_id: overlap for overlap, chunk_id, _ in chosen}
    rows = (
        await session.execute(
            text(
                """
                select id, c.doc_id, d.title, d.doc_type, d.vintage, d.applies_to_ay,
                       c.section, c.section_title, c.chapter, c.page, c.text, c.chars
                from chunks c
                join documents d on d.doc_id = c.doc_id
                where id = any(:ids)
                """
            ),
            {"ids": ids},
        )
    ).all()
    return [
        Candidate(
            chunk_id=row[0], doc_id=row[1], doc_title=row[2], doc_type=row[3],
            vintage=row[4], applies_to_ay=row[5], section=row[6],
            section_title=row[7], chapter=row[8], page=row[9], text=row[10],
            chars=row[11], scores={"title": overlaps[row[0]]},
        )
        for row in rows
    ]



def apply_title_rescue(
    selected: list[Candidate],
    injected: list[Candidate],
    top_k: int,
    min_overlap: float,
    slots: int,
) -> list[Candidate]:
    """Guarantee the best title match a place, at the cost of the weakest slot.

    The global boost was measured and rejected: weight 0.15 lifted q018's section
    24 out of the reranker's cellar but also pushed the right answer off rank 1
    across the set (hit@1 0.72 -> 0.48, MRR 0.79 -> 0.67). Injection alone keeps
    precision but leaves a section the model has already called irrelevant below
    ten better-scored ones, so it never enters the prompt.

    So the title prior gets one reserved seat, at the end of the list, only when
    the model scored that section below `rescue_below` and the title really does
    quote the question. It cannot displace rank 1, and it cannot add more than
    `slots` passages to a prompt.
    """
    # Keyed by (doc, section): CGST Rules section 24 and CGST Act section 24 are
    # different provisions, and the first attempt at this rescued nothing because
    # the Rules section had already taken the bare "24" key.
    taken = {(c.doc_id, c.section) for c in selected if c.section}
    queue = [
        candidate
        for candidate in sorted(
            injected, key=lambda c: c.scores.get("title", 0.0), reverse=True
        )
        if candidate.scores.get("title", 0.0) >= min_overlap
        and (candidate.doc_id, candidate.section) not in taken
        and candidate.scores.get("rerank", 0.0) < 0.2
    ]
    out = list(selected)
    for candidate in queue[:slots]:
        if len(out) >= top_k:
            out.pop()
        out.append(candidate)
        if candidate.section:
            taken.add((candidate.doc_id, candidate.section))
    return out


async def retrieve(
    session: AsyncSession,
    query: str,
    *,
    doc_scope: list[str] | None = None,
    top_k: int | None = None,
    use_dense: bool = True,
    use_lexical: bool = True,
    use_rerank: bool = True,
) -> RetrievalResult:
    """Full pipeline. `use_*` flags exist for the Week 1 ablation, not tuning."""
    settings = get_settings()
    top_k = top_k or settings.rerank_top_k
    if doc_scope is None:
        doc_scope = infer_doc_scope(query)
    started = time.perf_counter()

    dense = (
        await dense_search(session, query, settings.dense_top_k, doc_scope) if use_dense else []
    )
    lexical = (
        await lexical_search(
            session, query, settings.lexical_top_k, doc_scope, settings.lexical_terms
        )
        if use_lexical
        else []
    )
    retrieval_ms = int((time.perf_counter() - started) * 1000)

    fused = reciprocal_rank_fusion(dense, lexical, k=settings.rrf_k)
    rerank_started = time.perf_counter()
    degraded = None
    injected: list[Candidate] = []
    if use_rerank and settings.title_boost:
        # Savepoint, not a bare try/except: a failed statement leaves the session's
        # transaction aborted, so swallowing the error there makes the *next* query
        # fail with "current transaction is aborted" and the real cause vanishes
        # into a misleading traceback. That happened once - a mistyped column name
        # in this very query surfaced as a dense-search error three frames later.
        # begin_nested() rolls back only this step, leaving the caller's writes
        # (the /ask persistence) untouched.
        try:
            async with session.begin_nested():
                injected = await title_candidates(
                    session, query, settings.title_inject, doc_scope
                )
        except Exception:
            injected = []
            degraded = "title"
            # `degraded` is reported in the response so a silently missing prior is
            # visible in the API contract rather than only in retrieval quality.
    if use_rerank:
        seen = {candidate.chunk_id for candidate in injected}
        pool = injected + [c for c in fused if c.chunk_id not in seen]
        try:
            ordered = rerank(query, pool[: settings.rerank_candidates])
        except Exception:
            ordered = fused
            degraded = "rerank"
    else:
        ordered = fused
    if use_rerank and settings.title_boost and settings.title_boost_weight > 0:
        # Ordering only: scores["rerank"] keeps the model's own opinion so the
        # eval and the citation panel still report what the model actually said.
        for candidate in ordered:
            overlap = title_overlap(query, candidate.section_title)
            candidate.scores["title"] = overlap
            candidate.scores["final"] = (
                candidate.scores.get("rerank", 0.0)
                + settings.title_boost_weight * overlap
            )
        ordered.sort(key=lambda c: c.scores["final"], reverse=True)
    rerank_ms = int((time.perf_counter() - rerank_started) * 1000)

    selected = dedupe_by_section(ordered, top_k)
    if use_rerank and settings.rerank_rrf_floor:
        selected = apply_rrf_floor(selected, fused, top_k, settings.rerank_floor_slots)
    if use_rerank and settings.title_boost and settings.title_rescue_slots > 0:
        selected = apply_title_rescue(
            selected, injected, top_k,
            settings.title_rescue_min_overlap, settings.title_rescue_slots,
        )

    return RetrievalResult(
        candidates=fused,
        reranked=ordered,
        selected=selected,
        fused_count=len(fused),
        retrieval_ms=retrieval_ms,
        rerank_ms=rerank_ms,
        degraded=degraded,
    )
