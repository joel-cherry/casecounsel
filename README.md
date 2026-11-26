# CaseCounsel

Describe a legal problem in plain English and CaseCounsel finds Indian court judgments that dealt with something similar, explains how the courts decided, and suggests next steps. **Every statement about a case links to the exact paragraph it comes from, and every quote is checked against that paragraph in code before you see it.**

It's a retrieval-augmented generation (RAG) system over ~550 High Court and Supreme Court judgments: Postgres + pgvector, FastAPI, a local embedding model and reranker, Gemini (or Claude) for understanding and writing, and a Next.js web app.

> **Status:** all seven milestones done (setup, ingestion, retrieval, verified answers, web app, evaluation, polish).
> Design docs: [PRD](docs/PRD.md) · [Architecture](docs/ARCHITECTURE.md) · [Decision log](docs/DECISIONS.md)

## How an answer is made

```
your question ─► 1. Understand   LLM rewrites it in legal terms: issues, Acts and sections, search queries
                                 (follow-ups are rewritten to stand alone, using the conversation so far)
              ─► 2. Search       vector search + keyword search, merged with Reciprocal Rank Fusion (one SQL query)
              ─► 3. Rerank       a cross-encoder rescores the top 40 passages; at most 3 per judgment are kept
              ─► 4. Gate         nothing close enough?  →  "I couldn't find strong precedent", not a guess
              ─► 5. Answer       LLM writes from the retrieved passages only, citing case + paragraph + exact quote
              ─► 6. Verify       code checks every citation: real passage, right case, quote really there (≥ 90% match);
                                 anything that fails is removed, and a claim with no citation left is dropped
              ─► 7. Assemble     the server adds case names, numbered sources and the disclaimer
```

## Quick start

You need **Docker Desktop** (WSL 2 backend on Windows) and a **Gemini API key** ([Google AI Studio](https://aistudio.google.com/apikey); the free tier works, see [the limits](#the-free-gemini-tier)).

```bash
cp .env.example .env              # then set GEMINI_API_KEY=... and ADMIN_TOKEN=... in .env
docker compose up --build -d      # Postgres+pgvector, the API (runs DB migrations) and the web app
docker compose ps                 # all three should be "running"; the api takes ~20 s to load its models
```

Open **http://localhost:3000**. If the corpus is empty, build it first ([below](#build-the-corpus)).

To use Claude instead of Gemini: `LLM_PROVIDER=anthropic`, `ANTHROPIC_API_KEY=...`, and Claude model IDs in the `LLM_*_MODEL` settings. After any `.env` change: `docker compose up -d --force-recreate api`.

## Demo (about 10 minutes)

1. **Ask a question.** On http://localhost:3000, click the example *"My cheque bounced and the payee has filed a criminal case against me."* After ~20–30 s you get an answer card:
   - **How I read your question:** the legal issues and sections the system searched for.
   - **Relevant precedents:** each judgment with its court, year and outcome, and how it was decided.
   - **Analysis** and **Next steps**, every sentence with `[n]` citation chips.
2. **Check a citation.** Hover a `[n]` chip to see the exact words quoted from the judgment. Click it: the judgment opens in a new tab, scrolled to that paragraph and highlighted. Paragraphs marked *noise* (garbled PDF text) are greyed out.
3. **Ask a follow-up** in the same box: *"What if I pay the amount before the hearing?"* It's understood in the context of the first question ("How I read your question" shows the rewritten version) and runs a fresh search. If no judgment addresses the new point, you'll get "I couldn't find strong precedent" for it, which is the correct reply.
4. **Refresh the page.** The conversation comes back (it's stored server-side; its ID is in the URL). Click **New conversation**: the old one is listed under *Recent conversations*.
5. **Ask something the judgments can't answer:** *"Is it legal to fly a drone over my neighbour's house in Texas?"* You get *"I couldn't find strong precedent…"* and a few possibly related judgments, instead of an invented answer.
6. **Filter.** In the sidebar, tick *Supreme Court of India*, then ask *"I was dismissed from government service without any departmental inquiry."* Only the 100 Supreme Court judgments are searched. If none fits well, the reply lists the closest Supreme Court cases and says the filters were on; clear them (**Clear all**) and ask again to search every court. If your question names a court or a period, an "Apply as filter" button appears; filters are never applied without your click.
7. **Admin.** Open http://localhost:3000/admin and enter the `ADMIN_TOKEN` from `.env`.
   - **Upload** a judgment PDF or TXT. The LLM reads its title, court, date and outcome (marked "read by an AI model"); you can watch it go queued → running → done, and it's searchable at once. Uploading the same file again is skipped.
   - **Browse or delete** judgments.
   - **Evaluation:** click **Run eval** (retrieval mode takes ~5 min) and read recall, MRR, the confidence gate and latency for the golden question set.

## Build the corpus

```bash
# 1. Pick 400 High Court + 100 Supreme Court judgments from Hugging Face (~3 min, ~400 MB streamed)
docker compose exec api python -m ingest.select_hf

# 2. Ingest: clean, split into paragraphs, extract metadata, chunk, embed, store (~70 min on a laptop CPU, D-029)
docker compose exec api python -m ingest /data/raw/hf_subset.parquet          # add --limit 20 to try a few first
docker compose exec api python -m ingest /data/raw/hf_subset.parquet --dry-run  # stats only, writes nothing

# 3. Let the LLM tag judgments the rules couldn't place in an area of law
docker compose exec api python -m ingest.backfill

# 4. Check the index: counts by court/decade/outcome/area, plus a quick search
docker compose exec api python -m ingest.stats --probe "my landlord evicted me without notice"
```

Re-running ingestion is safe: documents already in the database are skipped (content hash). About 13% of chunks (garbled PDF text, ALL-CAPS party lists, exhibit tables) are marked as noise and never searched (D-031).

## Command-line tools

Everything the web app does can be run from a terminal, which is handy for debugging:

```bash
# Search only (no answer): rerank scores, fusion scores, vector/keyword ranks
docker compose exec api python -m retrieval "My landlord evicted me without notice"
docker compose exec api python -m retrieval "cheque bounce" --court "Supreme Court of India" --year-from 1980 --llm

# The whole pipeline, and what the citation verifier removed
docker compose exec api python -m generation "My landlord changed the locks while I was away. What can I do?" --show-dropped

# Over HTTP (interactive docs at http://localhost:8000/docs)
curl -s -X POST localhost:8000/query -H "Content-Type: application/json" \
     -d '{"question": "My cheque bounced and the payee filed a case against me"}'
curl -s localhost:8000/conversations/<conversation_id>
curl -X POST localhost:8000/ingest -H "X-Admin-Token: <ADMIN_TOKEN>" -F "files=@judgment.pdf"
```

| URL | What |
|---|---|
| http://localhost:3000 | Web app (`/case/<id>` reads a judgment, `/admin` for uploads and evaluation) |
| http://localhost:8000/docs | Interactive API docs |
| http://localhost:8000/health | API, database and schema status |
| `localhost:5434` | Postgres for a DB tool (user / password / database: `casecounsel`) |

## Quality: how it's measured

`backend/eval/golden.jsonl` has 67 questions written the way a non-lawyer would ask them: 50 drafted from corpus judgments and reviewed, 5 hand-written, and 12 that the corpus can't answer (foreign law, non-legal questions). Each answerable question lists the judgments that should be found. How the set was built, and what its numbers can't tell you: D-040.

```bash
docker compose exec api python -m eval.run --mode retrieval    # search quality only, ~5-10 min
docker compose exec api python -m eval.run --limit 20           # + answers and the citation judge
docker compose exec api python -m eval.run --show <run id>      # print a saved run again
```

**Latest results** (2026-11-26; details and caveats in D-040 and D-041):

| What | Result |
|---|---|
| Right judgment in the top 10 (recall@10, 55 answerable questions) | **0.93** (Supreme Court 1.00, High Court 0.91, hand-written questions 1.00) |
| MRR (how high the first right judgment ranks) | 0.78 |
| Answerable questions answered (full pipeline, 19 questions) | 18 of 19 |
| Unanswerable questions declined (full pipeline) | **12 of 12** |
| Shown citations whose quote isn't in the cited paragraph | **0 of 87** (the requirement is 0) |
| Claim–paragraph pairs an LLM judge rated supported / supported or partial | 73% / 93% (225 pairs) |

Each run is saved and compared with the previous one; full runs also write a CSV sample of the judge's verdicts (`data/eval/spotcheck_<run>.csv`) to check by hand. The same runs start from **/admin → Evaluation**. A full run of all 67 questions makes ~200 AI requests, more than the free tier comfortably allows in a day: use `--limit` / `--ids`, or a paid key.

To build a fresh golden set from your own corpus: `python -m eval.draft` writes `eval/golden_draft.jsonl` for you to review.

## Configuration

Everything is set in `.env` (the full list with comments is in `.env.example`). The ones you're most likely to touch:

| Setting | Default | What it does |
|---|---|---|
| `LLM_PROVIDER` | `gemini` | `gemini` or `anthropic` |
| `LLM_QUERY_MODEL`, `LLM_ANSWER_MODEL`, `LLM_JUDGE_MODEL`, `LLM_METADATA_MODEL` | Gemini Flash models | Comma-separated lists, tried in order when a model is busy (D-035) |
| `LOW_CONFIDENCE_THRESHOLD` | `0.10` | Below this best rerank score, no answer is attempted (calibrated in D-041) |
| `RERANK_CANDIDATES`, `RERANK_TOP_N`, `MAX_CHUNKS_PER_CASE` | 40, 8, 3 | How many passages are reranked, and how many the LLM reads |
| `EMBEDDING_THREADS` | `0` (PyTorch default) | Fewer threads is often faster on laptops with efficiency cores (D-029) |
| `ADMIN_TOKEN` | (empty) | Needed for /admin, uploads, deletes and eval runs |

## Troubleshooting

| What you see | What to do |
|---|---|
| "The AI model is busy right now" | Free-tier overload. Wait a minute and click **Try again**. If it keeps happening all day, the daily quota is used up; it resets at midnight Pacific time. |
| "Can't reach the CaseCounsel API" | `docker compose ps`; if the api isn't running, `docker compose logs api` shows why. |
| "The database isn't reachable" | `docker compose up -d db` |
| "Something went wrong on the server (error ab12cd34)" | `docker compose logs api \| grep ab12cd34` shows the traceback. |
| Answers are slow (20–60 s) | Mostly free-tier queueing at the LLM provider; see [latency](#latency). |
| Commands with `/data/...` paths fail in Git Bash | Prefix them with `MSYS_NO_PATHCONV=1`. |
| Frontend doesn't pick up `package.json` changes | `docker compose up -d --build -V frontend` (`-V` refreshes `node_modules`) |

### The free Gemini tier

Models are often overloaded (HTTP 503) and each has a daily request limit (HTTP 429). CaseCounsel tries the next model in each list and falls back to a plain keyword search plan if query understanding is unavailable, so it degrades rather than fails, but answers get slower and weaker. In particular, when the first answer model is out of quota, a lighter one answers. It is more cautious and less consistent: the same question can get a full answer once and "I couldn't find strong precedent" the next time. That is the safe failure, never an unverified answer. On the free tier, Google may use your prompts to improve its products. Use a billing-enabled key for anything beyond personal testing.

### Latency

Measured over the full evaluation (2026-11-26, free Gemini tier, laptop CPU), median per stage:

| Stage | Median | Where the time goes |
|---|---|---|
| Understand the question | 5.5 s | one LLM call (free-tier queueing); capped at 15 s per model, then a plain keyword plan is used |
| Embed + hybrid search | 0.15 s | local model + one SQL query |
| Rerank 40 passages | 2.4 s | local cross-encoder on CPU (thread count and int8 tried; no worthwhile gain, D-042) |
| Write the answer | 9.3 s | one LLM call; the slowest 5% took ~55 s while the free tier was overloaded |
| Verify citations | < 0.01 s | plain code |
| **Total** | **~18 s** (slowest 5%: ~60 s) | target was 10 s (NFR-1): met only with a faster, paid LLM tier |

Over 80% of the wait is the LLM provider, so the web app shows each stage as it happens instead of a blank spinner. A billing-enabled key is the main lever.

## Development

```bash
docker compose exec api pytest -q                  # backend tests
docker compose exec frontend npx tsc --noEmit      # type-check the frontend
docker compose exec api alembic check              # models match migrations
docker compose logs -f api                         # follow API logs
docker compose down                                # stop (keeps data)
docker compose down -v                             # stop and DELETE the database
```

Code lives in `backend/` (`ingest/`, `retrieval/`, `generation/`, `eval/`, `api/`, `core/`) and `frontend/` (Next.js App Router, `components/`, `lib/`). The layout and every table are described in [ARCHITECTURE.md](docs/ARCHITECTURE.md); the reasons behind the less obvious choices are in [DECISIONS.md](docs/DECISIONS.md). Both the API and the web app reload when you edit their files.

## Known limitations

- **Small corpus:** ~550 judgments across all areas of law, so many questions get "no strong precedent". Scaling to ~5,000 needs ~10 hours of CPU embedding (D-029).
- **Verified ≠ correct:** the verifier proves each quote is really in the cited paragraph, not that the sentence around it reads the paragraph correctly. The evaluation's judge and the quote shown next to each source are there for that (D-036).
- **Not legal advice:** past judgments, explained by an AI, can be incomplete or out of date (later appeals, changed law).

## Data attribution

Judgment texts come from the [Indian Court Decisions](https://huggingface.co/datasets/overthelex/indian-court-decisions) dataset (Dattam Labs / AWS Open Data, via `overthelex` on Hugging Face), licensed CC BY 4.0.

## Disclaimer

CaseCounsel provides general legal information drawn from past judgments. It is not legal advice and is not a substitute for consulting a licensed advocate.
