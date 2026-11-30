## Retrieval run 2026-11-30 17:22 UTC

- questions: **25** (Week 1 subset)
- corpus_hash: `4cf9c18a8e3e` · extractor 26.09.0
- generation: none (retrieval only, zero LLM cost)

| Configuration | recall@10 | MRR@10 | section hit@1 | prompt cover | p50 ms | p95 ms |
|---|---|---|---|---|---|---|
| dense | 0.84 | 0.62 | 0.52 | 0.88 | 23 | 32 |
| lexical | 0.60 | 0.38 | 0.28 | 0.76 | 10 | 29 |
| hybrid | 0.80 | 0.59 | 0.52 | 0.92 | 31 | 55 |
| hybrid+rerank | 0.96 | 0.82 | 0.76 | 1.00 | 1380 | 1644 |

**Misses (hybrid+rerank):** q018
