"""FastAPI application: retrieval (`/search`) and streaming answers (`/ask`).

`/ask` streams the SSE contract in `docs/API.md`: retrieval → token* → citation* →
usage → done | error. Retrieval is the surface the eval harness measures; `/ask`
is the surface a stranger uses, and it refuses rather than guesses.
"""

from __future__ import annotations

import time
import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

from fastapi import Depends, FastAPI, HTTPException, Query, Request, Response
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from pydantic import BaseModel, Field
from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import AsyncSession
from sse_starlette.sse import EventSourceResponse

from askdocs_api import corpus_files, db, history, sessions
from askdocs_api.ask import answer
from askdocs_api.config import get_settings
from askdocs_api.models import Chunk, Document
from askdocs_api.retrieval import retrieve
from askdocs_api.schemas import (
    CorpusDocument,
    CorpusStats,
    HealthResponse,
    Passage,
    Scores,
    SearchMeta,
    SearchResponse,
    SectionResponse,
)


@asynccontextmanager
async def lifespan(_: FastAPI) -> AsyncIterator[None]:
    yield
    await db.dispose()


def _passage(candidate: Any) -> Passage:
    return Passage(
        chunk_id=candidate.chunk_id,
        doc_id=candidate.doc_id,
        doc_title=candidate.doc_title,
        doc_type=candidate.doc_type,
        vintage=candidate.vintage,
        applies_to_ay=candidate.applies_to_ay,
        section=candidate.section,
        section_title=candidate.section_title,
        chapter=candidate.chapter,
        page=candidate.page,
        text=candidate.text,
        scores=Scores(**{k: v for k, v in candidate.scores.items()
                         if k in {"dense", "lexical", "rrf", "rerank"}}),
    )


async def _corpus_hash(session: AsyncSession) -> str | None:
    """Stored by the loader; the number every eval report quotes."""
    row = (
        await session.execute(
            text("SELECT value FROM corpus_meta WHERE key = 'corpus_hash'")
        )
    ).first()
    return row[0] if row else None


class AskRequest(BaseModel):
    question: str = Field(min_length=3, max_length=500)
    conversation_id: str | None = None
    doc_scope: list[str] | None = None
    stream: bool = True
    provider: str | None = Field(default=None, description="override for eval runs")
    # Persistence is a product concern, so the web client opts in and the eval
    # harness does not: a scored run never writes rows.
    persist: bool = False


class ConversationCreate(BaseModel):
    title: str | None = Field(default=None, max_length=120)


class ConversationRename(BaseModel):
    title: str = Field(min_length=1, max_length=120)


class FeedbackCreate(BaseModel):
    verdict: str = Field(
        description="helpful | wrong_citation | wrong_fact | refused_wrongly | other"
    )
    note: str | None = Field(default=None, max_length=500)


def create_app() -> FastAPI:
    settings = get_settings()
    app = FastAPI(
        title="AskDocs API",
        version="0.1.0",
        description="Section-anchored hybrid retrieval over Indian tax statute. "
        "Informational only, not legal advice.",
        lifespan=lifespan,
    )
    app.add_middleware(
        CORSMiddleware,
        allow_origins=[settings.web_origin],
        allow_credentials=True,  # the session cookie is httpOnly and cross-origin in dev
        allow_methods=["GET", "POST", "PATCH", "DELETE"],
        allow_headers=["Content-Type", "X-Request-Id"],
        expose_headers=["X-Request-Id"],
    )

    @app.middleware("http")
    async def request_id(request: Request, call_next: Any) -> Any:
        request.state.request_id = (
            request.headers.get("X-Request-Id") or f"r-{uuid.uuid4().hex[:8]}"
        )
        response = await call_next(request)
        response.headers["X-Request-Id"] = request.state.request_id
        return response

    @app.exception_handler(HTTPException)
    async def http_error(request: Request, exc: HTTPException) -> JSONResponse:
        code = exc.detail if isinstance(exc.detail, str) else "error"
        return JSONResponse(
            status_code=exc.status_code,
            content={"error": {"code": code, "message": str(exc.detail),
                               "request_id": getattr(request.state, "request_id", None)}},
        )

    @app.get("/healthz", response_model=HealthResponse)
    async def healthz() -> HealthResponse:
        return HealthResponse(status="ok", checks={"process": "alive"})

    @app.get("/readyz", response_model=HealthResponse)
    async def readyz(session: AsyncSession = Depends(db.get_session)) -> HealthResponse:
        checks: dict[str, str] = {}
        try:
            await session.execute(text("SELECT 1"))
            checks["db"] = "ok"
        except Exception as exc:
            checks["db"] = f"error: {type(exc).__name__}"
        status = "ok" if checks["db"] == "ok" else "degraded"
        return HealthResponse(status=status, checks=checks)

    @app.post("/api/v1/ask")
    async def ask(
        payload: AskRequest,
        request: Request,
        session: AsyncSession = Depends(db.get_session),
    ) -> EventSourceResponse:
        """Stream one grounded answer. Refusal is a 200 with `refused: true`.

        The session cookie is issued here on first use (ADR-008): no login, no
        email, nothing stored server-side beyond the conversation itself.
        """
        if "\x00" in payload.question or not payload.question.strip():
            raise HTTPException(status_code=422, detail="validation_error")

        existing = sessions.verify(request.cookies.get(sessions.COOKIE))
        session_id, cookie = (existing, None) if existing else sessions.issue()

        persist = payload.persist or payload.conversation_id is not None
        conversation_id: uuid.UUID | None = None
        if persist:
            if payload.conversation_id:
                try:
                    conversation_id = uuid.UUID(payload.conversation_id)
                except ValueError:
                    raise HTTPException(status_code=422, detail="validation_error") from None
                if await history.owned(session, conversation_id, session_id) is None:
                    raise HTTPException(status_code=404, detail="not_found")
            else:
                created = await history.create(
                    session, session_id, title=history.title_from(payload.question)
                )
                conversation_id = created.id

        stream = answer(
            session,
            payload.question,
            request_id=getattr(request.state, "request_id", "r-unknown"),
            conversation_id=conversation_id,
            generator_provider=payload.provider,
            persist=persist,
        )

        async def guarded() -> AsyncIterator[dict[str, str]]:
            # Cancel generation when the reader closes the tab: tokens already
            # billed stay billed, so the abort is logged rather than hidden.
            async for event in stream:
                if await request.is_disconnected():
                    return
                yield event

        response = EventSourceResponse(
            guarded(),
            headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
        )
        if cookie:
            response.headers.append("set-cookie", sessions.cookie_header(cookie))
        response.headers["X-Session-Id"] = session_id or ""
        return response

    # --- conversations and feedback (Week 3) -------------------------------
    def _session_id(request: Request) -> str | None:
        return sessions.verify(request.cookies.get(sessions.COOKIE))

    @app.post("/api/v1/conversations", status_code=201)
    async def create_conversation(
        payload: ConversationCreate,
        request: Request,
        response: Response,
        session: AsyncSession = Depends(db.get_session),
    ) -> dict[str, Any]:
        session_id = _session_id(request)
        issued: str | None = None
        if session_id is None:
            session_id, cookie = sessions.issue()
            response.headers.append("set-cookie", sessions.cookie_header(cookie))
            issued = session_id
        conversation = await history.create(session, session_id, title=payload.title)
        return {
            "id": str(conversation.id),
            "title": conversation.title,
            "session_issued": issued is not None,
        }

    @app.get("/api/v1/conversations")
    async def list_conversations(
        request: Request, session: AsyncSession = Depends(db.get_session)
    ) -> dict[str, Any]:
        session_id = _session_id(request)
        if session_id is None:
            return {"data": [], "meta": {"count": 0}}
        rows = await history.list_for(session, session_id)
        return {"data": rows, "meta": {"count": len(rows)}}

    @app.get("/api/v1/conversations/{conversation_id}")
    async def get_conversation(
        conversation_id: str,
        request: Request,
        session: AsyncSession = Depends(db.get_session),
    ) -> dict[str, Any]:
        session_id = _session_id(request)
        try:
            parsed = uuid.UUID(conversation_id)
        except ValueError:
            raise HTTPException(status_code=404, detail="not_found") from None
        detail = (
            await history.detail(session, parsed, session_id) if session_id else None
        )
        if detail is None:
            raise HTTPException(status_code=404, detail="not_found")
        return detail

    @app.patch("/api/v1/conversations/{conversation_id}")
    async def rename_conversation(
        conversation_id: str,
        payload: ConversationRename,
        request: Request,
        session: AsyncSession = Depends(db.get_session),
    ) -> dict[str, Any]:
        session_id = _session_id(request)
        try:
            parsed = uuid.UUID(conversation_id)
        except ValueError:
            raise HTTPException(status_code=404, detail="not_found") from None
        if session_id is None:
            raise HTTPException(status_code=404, detail="not_found")
        ok = await history.rename(session, parsed, session_id, payload.title)
        if not ok:
            raise HTTPException(status_code=404, detail="not_found")
        return {"id": conversation_id, "title": history.title_from(payload.title)}

    @app.delete("/api/v1/conversations/{conversation_id}", status_code=204)
    async def delete_conversation(
        conversation_id: str,
        request: Request,
        session: AsyncSession = Depends(db.get_session),
    ) -> Response:
        session_id = _session_id(request)
        try:
            parsed = uuid.UUID(conversation_id)
        except ValueError:
            raise HTTPException(status_code=404, detail="not_found") from None
        if session_id is None:
            raise HTTPException(status_code=404, detail="not_found")
        ok = await history.delete_conversation(session, parsed, session_id)
        if not ok:
            raise HTTPException(status_code=404, detail="not_found")
        return Response(status_code=204)

    @app.post("/api/v1/messages/{message_id}/feedback", status_code=204)
    async def message_feedback(
        message_id: str,
        payload: FeedbackCreate,
        request: Request,
        session: AsyncSession = Depends(db.get_session),
    ) -> Response:
        """A verdict on one answer. Ownership is checked in SQL, not after the
        fetch, so another session's message id simply does not exist here."""
        session_id = _session_id(request)
        try:
            parsed = uuid.UUID(message_id)
        except ValueError:
            raise HTTPException(status_code=404, detail="not_found") from None
        if payload.verdict not in history.VERDICTS:
            raise HTTPException(status_code=422, detail="validation_error")
        if session_id is None:
            raise HTTPException(status_code=404, detail="not_found")
        ok = await history.add_feedback(
            session, parsed, session_id, payload.verdict, payload.note
        )
        if not ok:
            raise HTTPException(status_code=404, detail="not_found")
        return Response(status_code=204)

    @app.get("/api/v1/search", response_model=SearchResponse)
    async def search(
        q: str = Query(min_length=3, max_length=500),
        limit: int = Query(default=6, ge=1, le=20),
        doc_scope: list[str] | None = Query(default=None),
        debug: int = Query(default=0, ge=0, le=1),
        session: AsyncSession = Depends(db.get_session),
    ) -> SearchResponse:
        started = time.perf_counter()
        result = await retrieve(session, q, doc_scope=doc_scope, top_k=limit)
        took_ms = int((time.perf_counter() - started) * 1000)
        passages = [_passage(c) for c in result.selected]
        if not debug:
            for passage in passages:
                if passage.scores.rerank is None:
                    passage.scores = Scores()
        return SearchResponse(
            data=passages,
            meta=SearchMeta(
                returned=len(passages),
                candidates=result.fused_count,
                took_ms=took_ms,
                degraded=result.degraded,
            ),
        )

    @app.get("/api/v1/sections/{doc_id}/{section}", response_model=SectionResponse)
    async def section(
        doc_id: str,
        section: str,
        session: AsyncSession = Depends(db.get_session),
    ) -> SectionResponse:
        rows = (
            await session.execute(
                select(Chunk)
                .where(Chunk.doc_id == doc_id, Chunk.section == section)
                .order_by(Chunk.chunk_index)
            )
        ).scalars().all()
        if not rows:
            raise HTTPException(status_code=404, detail="not_found")
        document = await session.get(Document, doc_id)
        from askdocs_api.retrieval import Candidate  # local import keeps models independent

        passages = [
            _passage(
                Candidate(
                    chunk_id=row.id,
                    doc_id=row.doc_id,
                    doc_title=document.title if document else row.doc_id,
                    doc_type=document.doc_type if document else "",
                    vintage=document.vintage if document else None,
                    applies_to_ay=document.applies_to_ay if document else None,
                    section=row.section,
                    section_title=row.section_title,
                    chapter=row.chapter,
                    page=row.page,
                    text=row.text,
                    chars=row.chars,
                )
            )
            for row in rows
        ]
        return SectionResponse(
            pdf_available=corpus_files.pdf_path(doc_id) is not None,
            doc_id=doc_id,
            doc_title=document.title if document else doc_id,
            section=section,
            section_title=rows[0].section_title,
            chapter=rows[0].chapter,
            page=rows[0].page,
            vintage=document.vintage if document else None,
            applies_to_ay=document.applies_to_ay if document else None,
            chunks=passages,
            text="\n\n".join(row.text for row in rows),
        )


    @app.get("/api/v1/documents/{doc_id}/file")
    async def document_file(doc_id: str) -> FileResponse:
        """Stream the source PDF so a citation can be verified at its printed page.

        The evidence panel links to `<this>#page=N`. Serving the original file
        (rather than an extracted render) is the point: the reader checks the
        same page the department published.
        """
        path = corpus_files.pdf_path(doc_id)
        if path is None:
            raise HTTPException(status_code=404, detail="pdf_not_available")
        return FileResponse(path, media_type="application/pdf", filename=path.name)

    @app.get("/api/v1/corpus/stats", response_model=CorpusStats)
    async def corpus_stats(session: AsyncSession = Depends(db.get_session)) -> CorpusStats:
        counts = dict(
            (
                await session.execute(
                    select(Chunk.doc_id, func.count()).group_by(Chunk.doc_id)
                )
            ).all()
        )
        sections = dict(
            (
                await session.execute(
                    select(Chunk.doc_id, func.count(func.distinct(Chunk.section)))
                    .where(Chunk.section.is_not(None))
                    .group_by(Chunk.doc_id)
                )
            ).all()
        )
        documents = (
            (await session.execute(select(Document).order_by(Document.doc_id))).scalars().all()
        )
        total_chars = (
            await session.execute(select(func.coalesce(func.sum(Chunk.chars), 0)))
        ).scalar_one()
        total_sections = (
            await session.execute(
                select(func.count(func.distinct(func.concat(Chunk.doc_id, ":", Chunk.section))))
                .where(Chunk.section.is_not(None))
            )
        ).scalar_one()
        unparsed: dict[str, int | None] = dict(
            (
                await session.execute(
                    text("SELECT doc_id, sections_unparsed FROM documents")
                )
            ).all()
        )
        return CorpusStats(
            documents=[
                CorpusDocument(
                    doc_id=d.doc_id,
                    title=d.title,
                    doc_type=d.doc_type,
                    publisher=d.publisher,
                    vintage=d.vintage,
                    applies_to_ay=d.applies_to_ay,
                    pages=d.pages,
                    chunks=int(counts.get(d.doc_id, 0)),
                    sections=int(sections.get(d.doc_id, 0)),
                    sections_unparsed=unparsed.get(d.doc_id),
                    sha256=d.sha256,
                )
                for d in documents
            ],
            chunks=int(sum(counts.values())),
            sections=int(total_sections),
            chars=int(total_chars),
            corpus_hash=await _corpus_hash(session),
            extractor=None,
        )

    return app


app = create_app()
