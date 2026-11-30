import { cookies } from "next/headers";
import Link from "next/link";
import { notFound } from "next/navigation";

const API = process.env.NEXT_PUBLIC_API_URL ?? "http://localhost:8000/api/v1";

type Citation = {
  marker: number;
  doc_id: string;
  section: string | null;
  page: number | null;
  rerank_score: number | null;
};

type Message = {
  id: string;
  role: "user" | "assistant";
  content: string;
  refused: boolean;
  citation_valid: boolean | null;
  provider: string | null;
  model: string | null;
  feedback: string | null;
  citations: Citation[];
};

type Detail = { id: string; title: string | null; created_at: string; messages: Message[] };

/**
 * Read-only transcript. The session cookie is forwarded explicitly: this is a
 * server component, and without it the API would (correctly) answer 404 for a
 * conversation this browser does not own.
 */
async function getConversation(id: string): Promise<Detail | null> {
  try {
    const jar = (await cookies()).toString();
    const response = await fetch(`${API}/conversations/${id}`, {
      headers: jar ? { cookie: jar } : {},
      cache: "no-store",
    });
    if (!response.ok) return null;
    return (await response.json()) as Detail;
  } catch {
    return null;
  }
}

export default async function TranscriptPage({ params }: { params: Promise<{ id: string }> }) {
  const { id } = await params;
  const detail = await getConversation(id);
  if (!detail) notFound();

  return (
    <div className="flex flex-col gap-6">
      <header>
        <Link href="/history" className="text-sm text-muted-foreground underline-offset-4 hover:underline">
          ← History
        </Link>
        <h1 className="mt-2 font-heading text-3xl font-semibold text-primary">
          {detail.title ?? "Untitled conversation"}
        </h1>
        <p className="mt-2 font-mono text-xs text-muted-foreground">
          read-only · {detail.messages.length} messages · {detail.id.slice(0, 8)}
        </p>
      </header>

      <ol className="flex flex-col gap-8">
        {detail.messages.map((message) =>
          message.role === "user" ? (
            <li key={message.id}>
              <p className="text-xs font-semibold uppercase tracking-wide text-muted-foreground">
                Question
              </p>
              <p className="mt-1 font-heading text-xl text-foreground">{message.content}</p>
            </li>
          ) : (
            <li key={message.id} className="rounded-card border border-border bg-card p-6">
              {message.refused ? (
                <div className="rounded-r-control border-l-[3px] border-accent bg-muted px-4 py-3">
                  <p className="text-sm font-semibold text-foreground">
                    I can&apos;t verify this from the documents I have.
                  </p>
                  <p className="mt-2 whitespace-pre-line text-sm text-secondary">
                    {message.content}
                  </p>
                </div>
              ) : (
                <div className="statute-measure whitespace-pre-line text-base text-foreground">
                  {message.content}
                </div>
              )}

              {message.citations.length > 0 ? (
                <ul className="mt-5 flex flex-wrap gap-2" aria-label="Sources for this answer">
                  {message.citations.map((citation) => (
                    <li
                      key={citation.marker}
                      className="inline-flex min-h-11 items-center gap-2 rounded-control bg-muted px-3 font-mono text-xs text-primary"
                    >
                      <span className="tabular-nums">[{citation.marker}]</span>
                      <span className="font-body">
                        §{citation.section ?? "—"} · {citation.doc_id.replace("it-act-", "")} p.
                        {citation.page ?? "—"}
                      </span>
                    </li>
                  ))}
                </ul>
              ) : null}

              <p className="mt-4 border-t border-border pt-3 font-mono text-xs text-muted-foreground">
                {message.provider ?? "none"}/{message.model ?? "none"} · citation{" "}
                {message.citation_valid === null ? "unverified" : message.citation_valid ? "valid" : "invalid"}
                {message.feedback ? ` · feedback ${message.feedback}` : ""}
              </p>
            </li>
          ),
        )}
      </ol>
    </div>
  );
}
