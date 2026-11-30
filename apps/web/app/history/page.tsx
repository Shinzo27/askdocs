"use client";

import { MessageSquare, Trash2 } from "lucide-react";
import Link from "next/link";
import { useCallback, useEffect, useState } from "react";

const API = process.env.NEXT_PUBLIC_API_URL ?? "http://localhost:8000/api/v1";

type Conversation = {
  id: string;
  title: string | null;
  created_at: string;
  updated_at: string;
  questions: number;
};

type State =
  | { kind: "loading" }
  | { kind: "ready"; items: Conversation[] }
  | { kind: "error"; message: string };

function when(iso: string): string {
  return new Date(iso).toLocaleString("en-IN", {
    day: "2-digit",
    month: "short",
    hour: "2-digit",
    minute: "2-digit",
  });
}

export default function HistoryPage() {
  const [state, setState] = useState<State>({ kind: "loading" });
  const [busy, setBusy] = useState<string | null>(null);

  const load = useCallback(async () => {
    try {
      const response = await fetch(`${API}/conversations`, { credentials: "include" });
      if (!response.ok) throw new Error(`HTTP ${response.status}`);
      const body = (await response.json()) as { data: Conversation[] };
      setState({ kind: "ready", items: body.data });
    } catch (error) {
      setState({ kind: "error", message: (error as Error).message });
    }
  }, []);

  useEffect(() => {
    void load();
  }, [load]);

  const rename = useCallback(
    async (conversation: Conversation) => {
      const next = window.prompt("Rename this conversation", conversation.title ?? "");
      if (!next) return;
      setBusy(conversation.id);
      await fetch(`${API}/conversations/${conversation.id}`, {
        method: "PATCH",
        credentials: "include",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ title: next }),
      });
      setBusy(null);
      void load();
    },
    [load],
  );

  const remove = useCallback(
    async (conversation: Conversation) => {
      if (!window.confirm("Delete this conversation? The transcript is not recoverable.")) return;
      setBusy(conversation.id);
      await fetch(`${API}/conversations/${conversation.id}`, {
        method: "DELETE",
        credentials: "include",
      });
      setBusy(null);
      void load();
    },
    [load],
  );

  return (
    <div className="flex flex-col gap-6">
      <header>
        <h1 className="font-heading text-3xl font-semibold text-primary">History</h1>
        <p className="mt-3 max-w-prose text-secondary">
          Conversations are tied to an anonymous session cookie — no account, no email. Nothing is
          shared between sessions, and a transcript link is read-only.
        </p>
      </header>

      {state.kind === "loading" ? (
        <p className="text-sm text-muted-foreground" aria-live="polite">
          Loading conversations…
        </p>
      ) : null}

      {state.kind === "error" ? (
        <div className="rounded-card border-l-[3px] border-accent bg-muted p-6" role="status">
          <p className="text-sm font-semibold text-foreground">History is not reachable</p>
          <p className="mt-2 max-w-prose text-sm text-secondary">
            This page reads <code className="font-mono text-xs">{API}/conversations</code> (
            {state.message}). Start the stack with{" "}
            <code className="font-mono text-xs">make up &amp;&amp; make api</code>.
          </p>
        </div>
      ) : null}

      {state.kind === "ready" && state.items.length === 0 ? (
        <div className="flex flex-col items-start gap-4 rounded-card border border-dashed border-border bg-card p-8">
          <span className="flex h-12 w-12 items-center justify-center rounded-full bg-muted text-primary">
            <MessageSquare aria-hidden="true" size={20} strokeWidth={1.5} />
          </span>
          <div>
            <h2 className="font-heading text-xl font-semibold text-foreground">
              No conversations yet
            </h2>
            <p className="mt-2 max-w-prose text-sm text-secondary">
              Ask a question and it is saved here with its citations, so you can return to the
              evidence instead of re-asking the same question.
            </p>
          </div>
          <Link
            href="/"
            className="inline-flex min-h-11 items-center rounded-control bg-primary px-4 text-sm font-semibold text-on-primary transition-colors duration-150 hover:bg-secondary"
          >
            Ask the first question
          </Link>
        </div>
      ) : null}

      {state.kind === "ready" && state.items.length > 0 ? (
        <ul className="flex flex-col divide-y divide-border rounded-card border border-border bg-card">
          {state.items.map((conversation) => (
            <li
              key={conversation.id}
              className="flex flex-wrap items-center justify-between gap-3 px-4 py-3"
            >
              <div className="min-w-0">
                <Link
                  href={`/history/${conversation.id}`}
                  className="block truncate font-semibold text-foreground underline-offset-4 hover:underline"
                >
                  {conversation.title ?? "Untitled conversation"}
                </Link>
                <p className="mt-1 font-mono text-xs text-muted-foreground">
                  {conversation.questions} question{conversation.questions === 1 ? "" : "s"} ·{" "}
                  {when(conversation.updated_at)}
                </p>
              </div>
              <div className="flex items-center gap-2">
                <button
                  type="button"
                  onClick={() => void rename(conversation)}
                  disabled={busy === conversation.id}
                  className="inline-flex min-h-11 min-w-11 cursor-pointer items-center justify-center rounded-control px-3 text-sm text-secondary transition-colors duration-150 hover:bg-muted hover:text-foreground disabled:opacity-50"
                >
                  Rename
                </button>
                <button
                  type="button"
                  onClick={() => void remove(conversation)}
                  disabled={busy === conversation.id}
                  aria-label={`Delete ${conversation.title ?? "this conversation"}`}
                  className="inline-flex min-h-11 min-w-11 cursor-pointer items-center justify-center rounded-control text-muted-foreground transition-colors duration-150 hover:bg-muted hover:text-destructive disabled:opacity-50"
                >
                  <Trash2 aria-hidden="true" size={16} strokeWidth={1.5} />
                </button>
              </div>
            </li>
          ))}
        </ul>
      ) : null}
    </div>
  );
}
