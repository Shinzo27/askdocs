"""Conversations, messages and feedback — the product's memory.

A conversation belongs to an anonymous session id (ADR-008). Every read and
write filters on that id *in SQL*, so a guessed UUID returns 404 instead of
somebody else's transcript; ownership is not a post-fetch `if`.

Persistence happens behind a flag so evaluation runs stay side-effect free: the
eval harness passes no conversation id, and nothing is written.
"""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from askdocs_api.models import Citation, Conversation, Feedback, Message
from askdocs_api.prompts import Source

VERDICTS = frozenset({"helpful", "wrong_citation", "wrong_fact", "refused_wrongly", "other"})
TITLE_CHARS = 80


def title_from(question: str) -> str:
    """A conversation title that fits a list row and is derived, not invented."""
    text = " ".join(question.split())
    return text if len(text) <= TITLE_CHARS else text[: TITLE_CHARS - 1].rstrip() + "…"


async def create(session: AsyncSession, session_id: str, title: str | None = None) -> Conversation:
    conversation = Conversation(session_id=session_id, title=title)
    session.add(conversation)
    await session.flush()
    return conversation


async def owned(
    session: AsyncSession, conversation_id: uuid.UUID, session_id: str
) -> Conversation | None:
    """The conversation, but only if this session owns it."""
    return (
        await session.execute(
            select(Conversation).where(
                Conversation.id == conversation_id, Conversation.session_id == session_id
            )
        )
    ).scalar_one_or_none()


async def rename(
    session: AsyncSession, conversation_id: uuid.UUID, session_id: str, title: str
) -> bool:
    conversation = await owned(session, conversation_id, session_id)
    if conversation is None:
        return False
    conversation.title = title_from(title)
    await session.flush()
    return True


async def delete_conversation(
    session: AsyncSession, conversation_id: uuid.UUID, session_id: str
) -> bool:
    conversation = await owned(session, conversation_id, session_id)
    if conversation is None:
        return False
    await session.delete(conversation)
    await session.flush()
    return True


async def list_for(
    session: AsyncSession, session_id: str, limit: int = 50
) -> list[dict[str, Any]]:
    """Newest first, with the question count — the shape the history list renders."""
    counts = (
        select(Message.conversation_id, func.count().label("messages"))
        .where(Message.role == "user")
        .group_by(Message.conversation_id)
        .subquery()
    )
    rows = (
        await session.execute(
            select(Conversation, func.coalesce(counts.c.messages, 0))
            .outerjoin(counts, counts.c.conversation_id == Conversation.id)
            .where(Conversation.session_id == session_id)
            .order_by(Conversation.updated_at.desc())
            .limit(limit)
        )
    ).all()
    return [
        {
            "id": str(conversation.id),
            "title": conversation.title,
            "created_at": conversation.created_at.isoformat(),
            "updated_at": conversation.updated_at.isoformat(),
            "questions": int(count),
        }
        for conversation, count in rows
    ]


async def detail(
    session: AsyncSession, conversation_id: uuid.UUID, session_id: str
) -> dict[str, Any] | None:
    conversation = await owned(session, conversation_id, session_id)
    if conversation is None:
        return None
    messages = (
        (
            await session.execute(
                select(Message)
                .where(Message.conversation_id == conversation_id)
                .order_by(Message.created_at)
            )
        )
        .scalars()
        .all()
    )
    citations = (
        (
            await session.execute(
                select(Citation).where(Citation.message_id.in_([m.id for m in messages]))
            )
        )
        .scalars()
        .all()
        if messages
        else []
    )
    by_message: dict[uuid.UUID, list[Citation]] = {}
    for citation in citations:
        by_message.setdefault(citation.message_id, []).append(citation)

    feedback = (
        (
            await session.execute(
                select(Feedback).where(Feedback.message_id.in_([m.id for m in messages]))
            )
        )
        .scalars()
        .all()
        if messages
        else []
    )
    verdicts = {f.message_id: f.verdict for f in feedback}

    return {
        "id": str(conversation.id),
        "title": conversation.title,
        "created_at": conversation.created_at.isoformat(),
        "messages": [
            {
                "id": str(message.id),
                "role": message.role,
                "content": message.content,
                "refused": message.refused,
                "citation_valid": message.citation_valid,
                "provider": message.provider,
                "model": message.model,
                "feedback": verdicts.get(message.id),
                "citations": [
                    {
                        "marker": c.marker,
                        "doc_id": c.doc_id,
                        "section": c.section,
                        "page": c.page,
                        "rerank_score": c.rerank_score,
                    }
                    for c in sorted(by_message.get(message.id, []), key=lambda c: c.marker)
                ],
            }
            for message in messages
        ],
    }


async def record_turn(
    session: AsyncSession,
    *,
    conversation_id: uuid.UUID,
    question: str,
    answer_text: str,
    sources: Sequence[Source],
    scores: dict[int, float] | None = None,
    refused: bool,
    citation_valid: bool | None,
    provider: str | None,
    model: str | None,
    latency_ms: int | None,
    cost_inr: float | None,
) -> uuid.UUID:
    """Write the question, the answer and its citations. Returns the answer id."""
    session.add(
        Message(conversation_id=conversation_id, role="user", content=question)
    )
    answer_message = Message(
        conversation_id=conversation_id,
        role="assistant",
        content=answer_text,
        provider=provider,
        model=model,
        citation_valid=citation_valid,
        refused=refused,
        latency_ms=latency_ms,
        cost_inr=cost_inr,
    )
    session.add(answer_message)
    await session.flush()

    for source in sources:
        session.add(
            Citation(
                message_id=answer_message.id,
                marker=source.marker,
                chunk_id=source.chunk_id,
                doc_id=source.doc_id,
                section=source.section,
                page=source.page,
                rerank_score=(scores or {}).get(source.marker),
            )
        )
    await session.flush()
    return answer_message.id


async def add_feedback(
    session: AsyncSession,
    message_id: uuid.UUID,
    session_id: str,
    verdict: str,
    note: str | None = None,
) -> bool:
    """Record a verdict, but only on a message this session can see."""
    visible = (
        await session.execute(
            select(Message.id)
            .join(Conversation, Conversation.id == Message.conversation_id)
            .where(Message.id == message_id, Conversation.session_id == session_id)
        )
    ).scalar_one_or_none()
    if visible is None or verdict not in VERDICTS:
        return False
    session.add(Feedback(message_id=message_id, verdict=verdict, note=note))
    await session.flush()
    return True
