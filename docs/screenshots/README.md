# Screenshots

Screenshots of the **running app**, not mock-ups. They exist so the project can be shown — in the README, in a portfolio card, in an interview — without asking anyone to run it first.

## Captured (2026-11-30, this machine, `corpus_hash 4cf9c18a8e3e`)

| File | Surface | What it proves |
|---|---|---|
| `ask.png` (1440×900) | `/` — ask surface, empty state | scope banner, composer, disclaimer, "sources appear here" copy |
| `corpus.png` (1440×1100) | `/corpus` | **live** `GET /corpus/stats`: 9,752 indexed chunks, 1,968 sections, per-document vintages, `sections_unparsed`, `corpus_hash`, extractor version |
| `mobile-corpus.png` (375×812) | `/corpus` at 375 px | the table reflows without a horizontal scrollbar |
| `history-empty.png` (1440×900) | `/history`, no session | the empty state a stranger sees first |

Still planned from the original protocol: `ask-refused.png`, `evidence-panel.png`, `mobile-sheet.png`, `history.png` with a saved conversation.

## Not capturable yet, and why

| Surface | Blocked on |
|---|---|
| An **answered** question with inline `[n]` chips | no local generator on this machine — the Ollama install was abandoned mid-download (~700 MB) and the hosted adapters need a key. The `echo` generator yields plumbing output, not an answer, and a screenshot of it would be a lie. |
| A **populated** history list and the transcript | the API correctly answers 404 without the session cookie, and headless Chrome starts with none. Fix: a Playwright capture that sets the cookie (`context.addCookies`), or the read-only share link from `MASTER.md`, whichever lands first. |

`transcript-refusal.png` was captured, checked, and **deleted** — it was the 404 page, not the transcript.

**Recording:** [`brag.mp4`](../brag.mp4) — 22 s, ask → open citation → land on the section. Committed 2026-11-28, re-shot after the Week 3 surfaces. Linked from the README; do not rename it without updating that link.

## Rules

1. Captured from the deployed or locally running app at the viewport named in the caption (1440 for desktop, 375 for mobile). A design preview from fixture data must be labelled `(design preview)` in the caption — the refusal panel especially, since it is the product's central behaviour and easy to fake convincingly.
2. Refreshed in Week 4 after the accessibility pass, so the images match what ships.
3. The recording lives at `docs/brag.mp4` and is linked from the README; its frames must come from the same run as these screenshots. A re-shoot replaces the file and updates the caption in the README, not the link.

## Commands

Headless Chrome needs no install, which is why it was used here:

```bash
CHROME="/c/Program Files/Google/Chrome/Application/chrome.exe"
"$CHROME" --headless=new --disable-gpu --hide-scrollbars \
  --window-size=1440,1100 --virtual-time-budget=6000 \
  --screenshot=docs/screenshots/corpus.png http://localhost:3000/corpus
```

Playwright is the better tool the moment a capture needs a session cookie or a typed question:

```bash
npx playwright screenshot --viewport-size=1440,900 http://localhost:3000/ docs/screenshots/ask.png
npx playwright screenshot --viewport-size=375,812 http://localhost:3000/ docs/screenshots/mobile-sheet.png
```

Client-rendered surfaces (`/history`) need the `--virtual-time-budget` delay; a bare headless capture catches the loading state instead.
