import { AlertTriangle } from "lucide-react";

const API = process.env.NEXT_PUBLIC_API_URL ?? "http://localhost:8000/api/v1";

export const metadata = { title: "Corpus — AskDocs" };

type Doc = {
  doc_id: string;
  title: string;
  doc_type: string;
  publisher: string | null;
  vintage: string | null;
  applies_to_ay: string | null;
  pages: number | null;
  chunks: number;
  sections: number;
  sections_unparsed: number | null;
  sha256: string;
};

type Stats = {
  documents: Doc[];
  chunks: number;
  sections: number;
  chars: number;
  corpus_hash: string | null;
  extractor: string | null;
};

/**
 * Numbers come from the database, never from this file. A fixture table was
 * fine while the shell had no API; now the page's whole job is to state what is
 * actually indexed, and a hardcoded copy would drift from the corpus the
 * answers are drawn from.
 */
async function getStats(): Promise<Stats | null> {
  try {
    const response = await fetch(`${API}/corpus/stats`, { cache: "no-store" });
    if (!response.ok) return null;
    return (await response.json()) as Stats;
  } catch {
    return null;
  }
}

export default async function CorpusPage() {
  const stats = await getStats();

  if (!stats) {
    return (
      <div className="flex flex-col gap-6">
        <h1 className="font-heading text-3xl font-semibold text-primary">What is covered</h1>
        <div
          className="rounded-card border-l-[3px] border-accent bg-muted p-6"
          role="status"
        >
          <p className="flex items-center gap-2 text-sm font-semibold text-foreground">
            <AlertTriangle aria-hidden="true" size={16} strokeWidth={1.5} />
            The corpus index is not reachable
          </p>
          <p className="mt-2 max-w-prose text-sm text-secondary">
            This page reads <code className="font-mono text-xs">GET /corpus/stats</code> from{" "}
            <code className="font-mono text-xs">{API}</code>. Start the stack with{" "}
            <code className="font-mono text-xs">make up &amp;&amp; make api</code> — the page shows
            nothing rather than a stale copy of the numbers.
          </p>
        </div>
      </div>
    );
  }

  const gaps = stats.documents.filter((doc) => (doc.sections_unparsed ?? 0) > 0);

  return (
    <div className="flex flex-col gap-6">
      <header>
        <h1 className="font-heading text-3xl font-semibold text-primary">What is covered</h1>
        <p className="mt-3 max-w-prose text-secondary">
          {stats.documents.length} government documents, {stats.sections.toLocaleString("en-IN")}{" "}
          sections and {stats.chunks.toLocaleString("en-IN")} passages. Gaps are stated, not implied
          away.
        </p>
        <p className="mt-2 font-mono text-xs text-muted-foreground">
          index <span className="text-foreground">{stats.chunks.toLocaleString("en-IN")}</span>{" "}
          passages · {stats.chars.toLocaleString("en-IN")} chars
          {stats.corpus_hash ? ` · corpus ${stats.corpus_hash}` : ""}
          {stats.extractor ? ` · pdftotext ${stats.extractor}` : ""}
        </p>
      </header>

      <div className="overflow-x-auto rounded-card border border-border bg-card">
        <table className="w-full min-w-[52rem] border-collapse text-left text-sm">
          <caption className="sr-only">
            Documents in the corpus, with vintage, applicable tax years, pages, sections and chunks
          </caption>
          <thead>
            <tr className="border-b border-border text-xs uppercase tracking-wide text-muted-foreground">
              <th scope="col" className="px-4 py-3 font-semibold">Document</th>
              <th scope="col" className="px-4 py-3 font-semibold">Vintage</th>
              <th scope="col" className="px-4 py-3 font-semibold">Applies to</th>
              <th scope="col" className="px-4 py-3 text-right font-semibold">Pages</th>
              <th scope="col" className="px-4 py-3 text-right font-semibold">Sections</th>
              <th scope="col" className="px-4 py-3 text-right font-semibold">Chunks</th>
            </tr>
          </thead>
          <tbody>
            {stats.documents.map((doc, index) => (
              <tr
                key={doc.doc_id}
                className={
                  index % 2 === 1 ? "border-t border-border bg-muted/40" : "border-t border-border"
                }
              >
                <th scope="row" className="px-4 py-3 font-normal">
                  <span className="block font-semibold text-foreground">{doc.title}</span>
                  <span className="font-mono text-xs text-muted-foreground">
                    {doc.doc_id} · {doc.doc_type}
                  </span>
                </th>
                <td className="px-4 py-3 text-secondary">{doc.vintage ?? "—"}</td>
                <td className="px-4 py-3 font-mono text-xs text-secondary">
                  {doc.applies_to_ay ?? "—"}
                </td>
                <td className="px-4 py-3 text-right font-mono tabular-nums text-secondary">
                  {doc.pages ?? "—"}
                </td>
                <td className="px-4 py-3 text-right font-mono tabular-nums text-foreground">
                  {doc.sections.toLocaleString("en-IN")}
                </td>
                <td className="px-4 py-3 text-right font-mono tabular-nums text-foreground">
                  {doc.chunks.toLocaleString("en-IN")}
                </td>
              </tr>
            ))}
          </tbody>
          <tfoot>
            <tr className="border-t border-border text-sm">
              <th scope="row" className="px-4 py-3 text-left font-semibold text-foreground">
                Total
              </th>
              <td className="px-4 py-3" colSpan={3} />
              <td className="px-4 py-3 text-right font-mono tabular-nums font-semibold text-foreground">
                {stats.sections.toLocaleString("en-IN")}
              </td>
              <td className="px-4 py-3 text-right font-mono tabular-nums font-semibold text-foreground">
                {stats.chunks.toLocaleString("en-IN")}
              </td>
            </tr>
          </tfoot>
        </table>
      </div>

      <section className="rounded-card border border-border bg-card p-6" aria-labelledby="gaps-heading">
        <h2 id="gaps-heading" className="font-heading text-xl font-semibold text-foreground">
          Known gaps
        </h2>
        <ul className="mt-3 space-y-2 text-sm text-secondary">
          {gaps.map((doc) => (
            <li key={doc.doc_id}>
              <span className="font-mono text-xs">{doc.sections_unparsed}</span> sections of{" "}
              {doc.title} are not individually anchored; they are reported as{" "}
              <code className="font-mono text-xs">sections_unparsed</code> and excluded from the
              golden set rather than guessed at.
            </li>
          ))}
          <li>CBDT circulars are not in the corpus — “why” questions are answered from statute only.</li>
          <li>
            The 1961 Act copy is consolidated to Finance Act 2021, so later amendments are not
            reflected. That is why every answer states its vintage.
          </li>
        </ul>
      </section>
    </div>
  );
}
