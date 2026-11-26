# CaseCounsel — Architecture

| | |
|---|---|
| **Status** | Approved v1.0 (2026-11-23) |
| **Last updated** | 2026-11-23 |
| **Companion docs** | [PRD.md](PRD.md), [DECISIONS.md](DECISIONS.md) |

---

## 1. System overview

```
                         ┌──────────────────────────────────────────────┐
 Browser ──────────────► │ frontend  (Next.js + Tailwind, :3000)        │
                         └──────────────────────┬───────────────────────┘
                                                │ JSON over HTTP
                         ┌──────────────────────▼───────────────────────┐
 data/raw/*.pdf ───────► │ api  (FastAPI, :8000)                        │
 (CLI or upload)         │  ├─ ingest/      offline pipeline            │──► LLM API: Gemini or Claude
                         │  ├─ retrieval/   hybrid search + rerank      │    (query understanding,
                         │  ├─ generation/  grounded answer + verifier  │     metadata fallback,
                         │  ├─ eval/        metrics                     │     answers, eval judge)
                         │  └─ local models: embedder, cross-encoder    │
                         └──────────────────────┬───────────────────────┘
                                                │ SQL
                         ┌──────────────────────▼───────────────────────┐
                         │ db  (PostgreSQL 16 + pgvector, :5432)        │
                         │  documents · paragraphs · chunks (vector +   │
                         │  tsvector) · ingest_jobs · conversations ·   │
                         │  messages · eval_runs                        │
                         └──────────────────────────────────────────────┘
```

There are three containers, one database, and one Python codebase. The embedder and reranker run **inside the api process**: they are loaded once at startup and shared by ingestion and querying.

### 1.1 Corpus source: Indian Court Decisions (Hugging Face)

Dataset: [`overthelex/indian-court-decisions`](https://huggingface.co/datasets/overthelex/indian-court-decisions), CC BY 4.0, not gated. The original source is the Dattam Labs dataset on AWS Open Data (eCourts + Supreme Court). It is Parquet only, with no PDFs.

| Config | Files | Rows |
|---|---|---|
| `high_courts` | `train.parquet` 19.3 GB, `validation` 2.5 GB, `test` 2.5 GB | 14.6M (25 High Courts) |
| `supreme_court` | `train.parquet` 450 MB, `validation` 56 MB, `test` 59 MB | 50k |

The splits are random (by CNR hash), so for us they're just shards. **For High Courts we only read `high_courts/test.parquet`.** It has 74 row groups, and we stream it group by group with `huggingface_hub.HfFileSystem` + `pyarrow`, which never puts the whole file in memory. **For the Supreme Court we read all three files** (565 MB total), because only ~31% of rows are English, giving ~15k English rows before quality filtering.

Columns: `cnr`, `source`, `court_code`, `court_name`, `bench`, `year`, `full_text`, `text_length`, `title`, `judge`, `petitioner`, `respondent`, `decision_date`, `disposal_nature`, `disposal_nature_normalized`, `case_type`.

**What sampling showed** (40k High Court rows from 3 row groups, plus the full 5k-row Supreme Court test file, profiled on 2026-11-23):

| Finding | High Courts | Supreme Court |
|---|---|---|
| Metadata filled in | `title`, `decision_date` 100%; `judge` 91%; outcome 95%; `case_type` 58%. `court_name`, `petitioner`, `respondent` are **empty** (court derived from the `cnr` prefix, e.g. `KAHC` = Karnataka) | **Everything empty** except `cnr`, `year`, `full_text` |
| Era | 77% from 2015 or later | Mostly 1950–1996; only 31 rows after 2005 |
| Text quality | Clean digital text. Inline running headers ("Page No.# 2/10", "- 13 - CRL.A No. 354 of 2017"), "Digitally signed by…" blocks, upload trailers | OCR of printed law reports: garbage characters, margin notes mixed into sentences, and each row **includes the tail of the previous case and the head of the next** |
| Language | English | Only ~31% English (`cnr` ends `_EN`); the rest are translations |
| Line breaks | **None** (one long line per judgment) | None |
| Paragraph numbering | Inline. About half of substantive judgments have a detectable 1, 2, 3… run | Rare |
| Size | Median only 2,800 characters: mostly short orders (bail, adjournment, "disposed of") | Median 17k |
| Substantive judgments (≥ 10k chars, 2010+, real outcome, deduplicated) | **~9% → ~130k rows in the test split alone** | — |
| Duplicates | ~2% exact-duplicate texts (linked cases sharing one judgment) | ~0 |

**Consequences for the design:**
- **Corpus = ~400 High Court + ~100 Supreme Court judgments, across all areas of law** (D-013, D-018). Both sizes are configurable.
- `ingest/select_hf.py` filters by length, year, outcome, and court; removes duplicates; samples **stratified by court and decade** rather than by topic; and writes `data/raw/hf_subset.parquet`.
- Supreme Court rows need their own cleanup stage (§5.1, D-017).
- Most metadata comes from dataset columns rather than regex or an LLM. This reduces ingestion cost and makes it more reliable.
- Paragraph splitting has to work on text with no line breaks (§5).
- The judgment header (parties, addresses, advocates) is labelled `header` and **left out of retrieval** (D-015).

## 2. Tech stack

| Layer | Choice | Why / pushback |
|---|---|---|
| Backend | Python 3.12, FastAPI, Pydantic v2 | As suggested. Pydantic models double as API schemas and LLM output schemas. |
| DB | PostgreSQL 16 + `pgvector` (image `pgvector/pgvector:pg16`) | Agreed. One DB for metadata, vectors, and full-text search, with SQL joins for filters. At this scale a separate vector DB adds nothing. |
| DB access | SQLAlchemy 2.0 (ORM for tables) + **raw SQL** for the search queries; Alembic for migrations | The ORM keeps CRUD simple. The hybrid search SQL is clearer written by hand than as ORM expressions. |
| Dataset access | `huggingface_hub` (`HfFileSystem`) + `pyarrow` | Streams Parquet row groups over HTTP, so there's no 2.5 GB download to manage by hand. |
| PDF text (admin uploads only) | PyMuPDF (`fitz`) | Fast, gives per-page text. Secondary path now that the main corpus is Parquet. |
| OCR (admin uploads only) | Tesseract via `pytesseract`, applied **per page** only when a page has fewer than ~50 characters of text | Kept for scanned uploads. It's the lowest-priority part of milestone 2 and can slip to milestone 7. |
| Embeddings | **Local default: `BAAI/bge-base-en-v1.5`** (768-dim, sentence-transformers). The API option is pluggable (e.g. Voyage AI's legal-domain model). | **Pushback on chunk size:** BGE/E5 models only read **512 tokens**, so 800-token chunks would be silently truncated. With them, chunks target ~300–450 tokens. If you have a GPU, `BAAI/bge-m3` (8k context) allows the 400–800 range. See Q2 and D-004. |
| Reranker | `cross-encoder/ms-marco-MiniLM-L-6-v2` (configurable) | **Changed in milestone 3 (D-032):** on this CPU `bge-reranker-base` took 18 s per query and ranked no better on a test set; MiniLM takes ~2–3 s. |
| LLM | **Switchable with `LLM_PROVIDER`: `gemini` (default, via the `google-genai` SDK) or `anthropic` (Claude, via the `anthropic` SDK).** Model IDs in `.env`. | Both SDKs return structured JSON from a Pydantic schema, so there is no hand-written JSON parsing. The rest of the code only sees one small interface (D-033). |
| Fuzzy matching | `rapidfuzz` | Used by the citation verifier to check that quotes match the text. |
| Frontend | Next.js (App Router) + Tailwind | Agreed. No component library at first, to keep it readable. |
| Background jobs | FastAPI `BackgroundTasks` + an `ingest_jobs` table for status | **Pushback on Celery/Redis:** too much machinery for 500 docs. Trade-off: a job is lost if the API restarts mid-run (the user just re-uploads; ingestion is idempotent). See D-007. |
| Packaging | `requirements.txt` + `pip` | Simplest to follow. |
| Infra | Docker Compose: `db`, `api`, `frontend` | Named volumes for Postgres data and the Hugging Face model cache, so models download once. |

## 3. Repository layout

```
rag/
├── docker-compose.yml
├── .env.example                 # every setting documented; copy to .env
├── README.md
├── docs/                        # PRD, ARCHITECTURE, DECISIONS
├── data/
│   ├── raw/                     # input judgments (gitignored)
│   └── uploads/                 # files uploaded through /admin (gitignored)
├── backend/
│   ├── Dockerfile               # python:3.12-slim + tesseract-ocr
│   ├── requirements.txt
│   ├── alembic/                 # DB migrations
│   ├── core/                    # shared building blocks
│   │   ├── config.py            #   reads .env into a Settings object
│   │   ├── db.py                #   engine + session
│   │   ├── models.py            #   SQLAlchemy tables
│   │   ├── llm.py               #   one small LLM interface; Gemini and Claude implementations
│   │   └── embeddings.py        #   Embedder interface: local / api
│   ├── ingest/                  # `python -m ingest data/raw/`
│   │   ├── __main__.py
│   │   ├── select_hf.py         #   `python -m ingest.select_hf` → data/raw/hf_subset.parquet
│   │   ├── sc_cleanup.py        #   Supreme Court OCR: trim, page markers, headnote, dates, titles
│   │   ├── quality.py           #   dictionary-word score; marks noise chunks (D-031)
│   │   ├── mark_noise.py        #   `python -m ingest.mark_noise`: re-label noise after threshold changes
│   │   ├── stats.py             #   `python -m ingest.stats`: counts + a vector-search probe
│   │   ├── sources.py           #   readers: parquet/jsonl rows, PDF (+ OCR), TXT → RawDoc
│   │   ├── courts.py            #   CNR prefix → court name table (e.g. KAHC → Karnataka HC)
│   │   ├── clean.py             #   inline headers, signatures, trailers
│   │   ├── paragraphs.py        #   inline para-number detection, fallback passages
│   │   ├── metadata.py          #   dataset columns + regex (acts, cases cited) + area classifier
│   │   ├── sections.py          #   label paragraphs facts/issues/...
│   │   ├── chunking.py          #   group paragraphs into chunks
│   │   ├── pipeline.py          #   orchestrates one file end-to-end
│   │   ├── upload_metadata.py   #   LLM reads title/court/date/... of an uploaded judgment (D-038)
│   │   ├── jobs.py              #   background upload jobs for POST /ingest (D-038)
│   │   └── backfill.py          #   `python -m ingest.backfill`: LLM area-of-law for unclassified docs
│   ├── retrieval/               # `python -m retrieval "question"`
│   │   ├── __main__.py
│   │   ├── understand.py        #   QueryPlan; no-LLM plan now, LLM rewrite in milestone 4
│   │   ├── hybrid.py            #   vector + rare-word FTS + RRF in SQL, filters
│   │   ├── rerank.py            #   cross-encoder (MiniLM) + per-case cap
│   │   └── retrieve.py          #   the full retrieve() function
│   ├── generation/              # `python -m generation "question"` (same pipeline as POST /query)
│   │   ├── schemas.py           #   Pydantic: Answer, Claim, Citation
│   │   ├── sources.py           #   retrieved chunks → one block per case (D1..), paragraph lookups
│   │   ├── prompts.py           #   system prompt + context formatting
│   │   ├── verify.py            #   citation verifier (pure Python)
│   │   └── answer.py            #   understand → retrieve → gate → LLM → verify → assemble → save
│   ├── eval/                    # `python -m eval.run`
│   │   ├── golden.jsonl         #   reviewed questions (drafted + manual), refers to judgments by doc_key
│   │   ├── golden_draft.jsonl   #   raw output of eval.draft, kept for reference
│   │   ├── draft.py             #   `python -m eval.draft`: LLM drafts questions + labels also-relevant cases
│   │   ├── metrics.py           #   recall@k, MRR, percentiles, threshold sweep (pure functions)
│   │   ├── judge.py             #   LLM-as-judge for citation faithfulness
│   │   └── run.py               #   runs the set, prints the report, saves an eval_runs row
│   ├── api/
│   │   ├── main.py              #   FastAPI app, CORS, startup (load models, fail interrupted jobs)
│   │   ├── deps.py              #   require_admin (X-Admin-Token)
│   │   └── routes/              #   health.py, query.py, documents.py, ingest.py, eval.py
│   └── tests/                   # pytest: unit tests on fixtures, no network
└── frontend/                    # Next.js 16 (App Router) + Tailwind v4 (D-039)
    ├── Dockerfile               # node:22-alpine, `next dev --webpack` (polls for Windows edits)
    ├── app/
    │   ├── layout.tsx           # header; colour tokens are in globals.css
    │   ├── page.tsx             # chat
    │   ├── case/[id]/page.tsx   # case viewer
    │   └── admin/page.tsx
    ├── components/              # Chat, AnswerCard, Citation, FilterSidebar, CaseViewer, Admin
    └── lib/                     # api.ts (fetch helpers), types.ts (response shapes), format.ts (labels)
```

The CLI commands run from `backend/`, either locally or inside the container with `docker compose exec api python -m ingest /data/raw`.

## 4. Data model

```sql
-- One row per judgment
CREATE TABLE documents (
  id              BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  doc_key         TEXT UNIQUE NOT NULL,     -- dataset rows: the CNR ("KAHC010230392017_1_2022-11-24");
                                            -- uploads: slug of filename. Golden set refers to this.
  content_hash    TEXT UNIQUE NOT NULL,     -- sha256 of the normalised text → idempotent ingestion + dedupe
  source          TEXT NOT NULL,            -- hf_indian_court_decisions | upload
  title           TEXT,                     -- "CRL.A/354/2017 of STATE OF KARNATAKA Vs SRI. CHANDRAPPA"
  case_type       TEXT,                     -- WP, CRL.A, BA, FA, ... (from dataset or parsed from title)
  citations       TEXT[],                   -- reported/neutral citations if found (rare for HC orders)
  court           TEXT,                     -- normalised from CNR prefix: "High Court of Karnataka", ...
  judges          TEXT[],
  decision_date   DATE,
  parties         JSONB,                    -- {"petitioners": [...], "respondents": [...]}
  acts_referenced TEXT[],                   -- {"Constitution of India, Art. 21", "IPC s. 302"}
  cases_cited     TEXT[],
  outcome         TEXT,                     -- dataset's disposal_nature_normalized: allowed | dismissed |
                                            -- partly_allowed | disposed | bail_granted | quashed | other | ...
  reportable      BOOLEAN,                  -- "AFR"/"REPORTABLE" marker when present (~4% of rows)
  area_of_law     TEXT[],                   -- from a fixed taxonomy
  metadata_source JSONB,                    -- which fields came from dataset / regex / LLM (debugging)
  source_file     TEXT NOT NULL,            -- parquet path or uploaded filename
  page_count      INT,
  ocr_pages       INT DEFAULT 0,
  full_text       TEXT,
  created_at      TIMESTAMPTZ DEFAULT now()
);

-- Paragraphs: the unit of citation and highlighting (added to the original spec, see D-005)
CREATE TABLE paragraphs (
  id            BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  document_id   BIGINT REFERENCES documents(id) ON DELETE CASCADE,
  seq           INT NOT NULL,               -- our 1..N order, always present
  label         TEXT,                       -- printed number if any: "12", "12.1"; else NULL
                                            -- (UI shows "¶12" if labelled, otherwise "passage 7")
  section_type  TEXT NOT NULL,              -- header | headnote | facts | issues | arguments | reasoning | holding | other
                                            -- (header = parties/advocates block; never chunked or embedded)
                                            -- (headnote = SCR reporter's summary; indexed, but labelled as not the court's words)
  page_start    INT,
  text          TEXT NOT NULL,
  UNIQUE (document_id, seq)
);

-- Chunks: the unit of retrieval
CREATE TABLE chunks (
  id            BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  document_id   BIGINT REFERENCES documents(id) ON DELETE CASCADE,
  section_type  TEXT NOT NULL,
  para_seq_start INT NOT NULL,
  para_seq_end   INT NOT NULL,
  text          TEXT NOT NULL,              -- paragraphs joined, each prefixed "[¶label] "
  token_count   INT,
  noise         TEXT,                       -- NULL = searchable; "garbled" / "boilerplate" (D-031, migration 0002)
  embedding     vector(768),                -- dim = EMBEDDING_DIM; NULL for noise chunks
  tsv           tsvector GENERATED ALWAYS AS (to_tsvector('english', text)) STORED
);
CREATE INDEX ON chunks USING hnsw (embedding vector_cosine_ops);
CREATE INDEX ON chunks USING gin (tsv);
-- How many searchable chunks contain each word; keyword search drops common words (D-034, migration 0003)
CREATE MATERIALIZED VIEW lexeme_stats AS
  SELECT word, ndoc FROM ts_stat('SELECT tsv FROM chunks WHERE noise IS NULL');
CREATE INDEX ON documents (court);
CREATE INDEX ON documents (decision_date);
CREATE INDEX ON documents USING gin (area_of_law);

-- Records which embedding model produced the vectors; the app refuses to start on a mismatch
CREATE TABLE index_info (key TEXT PRIMARY KEY, value TEXT);

CREATE TABLE ingest_jobs (
  id          UUID PRIMARY KEY,
  status      TEXT NOT NULL,                -- queued | running | done | failed
  files       JSONB NOT NULL,               -- [{"name":..., "status":..., "document_id":..., "error":...}]
  created_at  TIMESTAMPTZ DEFAULT now(),
  updated_at  TIMESTAMPTZ DEFAULT now()
);

CREATE TABLE conversations (
  id          UUID PRIMARY KEY,
  created_at  TIMESTAMPTZ DEFAULT now()
);

CREATE TABLE messages (
  id                 UUID PRIMARY KEY,
  conversation_id    UUID REFERENCES conversations(id) ON DELETE CASCADE,
  role               TEXT NOT NULL,         -- user | assistant
  content            JSONB NOT NULL,        -- user text, or the final verified Answer
  filters            JSONB,
  query_plan         JSONB,                 -- output of query understanding
  retrieved_chunk_ids BIGINT[],             -- after RRF (top ~40)
  context_chunk_ids  BIGINT[],              -- after rerank (what the LLM saw)
  cited_chunk_ids    BIGINT[],              -- after verification
  dropped            JSONB,                 -- claims/citations removed by the verifier, and why
  scores             JSONB,                 -- rerank scores
  models             JSONB,                 -- model IDs used per stage
  latency_ms         JSONB,                 -- per stage
  created_at         TIMESTAMPTZ DEFAULT now()
);

CREATE TABLE eval_runs (
  id          UUID PRIMARY KEY,
  config      JSONB,                        -- models, k, thresholds at run time
  metrics     JSONB,
  per_question JSONB,
  created_at  TIMESTAMPTZ DEFAULT now()
);
```

**Spec change:** the golden set lives in `backend/eval/golden.jsonl`, which is versioned in git and easy to hand-edit, rather than in an `eval_questions` table. It refers to cases by `doc_key`, not by database `id`, so it survives re-ingestion. See D-009.

## 5. Pipeline 1: Ingestion (offline)

**Step 0, selection (dataset only, run once):**

```
python -m ingest.select_hf --hc-limit 400 --hc-row-groups 8 --hc-years 2015-2026 \
    --sc-limit 100 --sc-files test,validation \
    --min-chars 10000 --sc-min-chars 6000 --max-chars 200000 \
    --exclude-outcomes withdrawn,transferred,closed,abated,settled \
    --seed 42 --out /data/raw/hf_subset.parquet
```

- **High Courts:** this streams row groups of `high_courts/test.parquet`, applies the filters, removes duplicate texts, and samples evenly across courts (cap per court) until `--hc-limit` is reached.
- **Supreme Court:** this reads the `supreme_court` files, keeps `_EN` rows, runs the SC cleanup from §5.1 to get a quality score, drops low-quality rows, and samples across decades up to `--sc-limit`.

It is reproducible (fixed seed), and the selection settings are saved next to the output.

**Per document:**

```
RawDoc ─► hash ─► (skip if seen) ─► clean ─► paragraphs ─► metadata ─► sections ─► chunks ─► embed ─► store (one transaction)
```

`RawDoc` is the common shape that every source becomes: `{doc_key, text, known_metadata}`. Parquet rows bring their metadata columns. PDFs go through PyMuPDF (+ per-page Tesseract) and TXT is read directly; both arrive with empty metadata.

| Step | What it does | Notes |
|---|---|---|
| **Hash** | sha256 of the whitespace-normalised text | If `content_hash` exists, skip it and report "duplicate". |
| **Clean** | Regex removal of the boilerplate we saw in the data: `Page No.# n/m`, running headers `- 13 - <case no>` (the case number is learned from the first page so the header can be matched exactly), `Digitally signed by … Location: …`, `Uploading Date … Transmission Date …`, `AFR/NAFR` (recorded as `reportable` first), `Sd/-`, `====` rules, `Comparing Assistant`. Join hyphenated words. Normalise quotes and whitespace. | The rules live in one list in `clean.py`, each with a sample string as a unit test. |
| **Paragraphs** | The text has **no line breaks**. (1) Find candidate inline numbers: `(?<=[.:;"”)\]]\s)(\d{1,3})\.\s+(?=[A-Z“"(])`. (2) Keep the **longest run that goes up by one** (1, 2, 3, …), which rejects things like "Section 3." or the "1. The State of Bihar…" list of respondents. (3) If the run has fewer than 5 steps, split into passages of ~120–200 words at sentence boundaries, with `label = NULL`. Over-long paragraphs (> 450 tokens) are split as `12 (a)`, `12 (b)`. | About 50% of substantive judgments have a usable run (D-014). |
| **Metadata** | **From dataset columns:** `title`, `judges` (split `judge` on commas/"AND"), `decision_date`, `outcome` (`disposal_nature_normalized`), `case_type`. **Derived:** `court` from the CNR prefix via `courts.py`; `parties` by splitting the title on " Vs ". **Regex over the text:** acts and sections (`Section 482 Cr.P.C.`, `Section 138 of the N.I. Act`, `Article 226`), cases cited (`X v. Y` + `(2019) 5 SCC 1`, `AIR … SC …`, `… INSC …`; 55% of substantive HC judgments cite SCC/AIR/INSC), the `reportable` marker. **`area_of_law`:** rules from `case_type` + acts + `topics.yaml` first; the LLM with a Pydantic schema (title + first and last ~1,500 words) only when the rules give no answer. **Uploads** without dataset metadata use the same regexes plus the LLM for title/court/date/outcome. | `metadata_source` records where each field came from. |
| **Sections** | Rule-based labelling: (0) everything before the first numbered paragraph or "JUDGMENT"/"ORDER"/"CAV" marker is `header`; (1) explicit headings (FACTS, ISSUES, ANALYSIS, CONCLUSION, `O R D E R`); (2) cue phrases ("the brief facts", "the question that arises", "learned counsel for the appellant submitted", "we are of the view", "in the result", "the appeal is allowed/dismissed"); (3) position (the last paragraphs lean toward *holding*); (4) smoothing so a single odd paragraph doesn't flip a run. Anything unclear is labelled `other`. | `header` paragraphs are stored for the viewer but never chunked (D-015). An LLM labeller is a later option. |
| **SC cleanup** | Supreme Court rows only; see §5.1. Runs before the generic steps. | |
| **Chunk** | Greedily join consecutive paragraphs **of the same section** until about 380 tokens (hard max 450, leaving room for the context header within BGE's 512; D-022). Never split a paragraph across chunks. | Sizes come from `.env`. |
| **Embed** | The text passed to the embedder gets a short *context header*: `"{title} | {court} | {year} | section: {section_type}\n{chunk text}"`. Passages are embedded with no prefix. Queries use BGE's query instruction. | The header helps a chunk like "the appeal is dismissed" carry its case context. The stored `text` stays clean. |
| **Store** | Document, paragraphs, and chunks are inserted in **one transaction**, so a failed file leaves nothing half-written. | |

### 5.1 Supreme Court OCR cleanup (`ingest/sc_cleanup.py`, milestone 2b)

Supreme Court rows are scans of printed *Supreme Court Reports*. The `cnr` encodes the report location: `1974_3_397_426_EN` = year 1974, volume 3, pages 397–426, English.

| Step | What it does |
|---|---|
| **Citation from CNR** | `[1974] 3 SCR 397` is stored in `citations`. This is exact and free. |
| **Page markers** | Running heads like `S.C.R. SUPREME COURT REPORTS 747` or `<page> SUPREME COURT REPORTS [1974] 3 S.C.R.` are removed, but the page number is recorded for every following paragraph (`paragraphs.page_start`). Citations then show *"passage 12, p. 412"*, matching how lawyers cite SCR. |
| **Trim neighbouring cases** | Each row starts with the tail of the previous case on its first page and ends with the head of the next case on its last page. Find the **case-heading pattern** (`<TITLE> v. <TITLE> <Month DD, YYYY> [<JUDGES> JJ.]`) and keep text from this case's heading up to the next heading. If no heading is found, keep the row only if its quality score is high, and flag `metadata_source.boundary = "uncertain"`. |
| **Noise removal** | Remove runs of margin letters (`A B C D E F G H`), `�` and other replacement characters, and lone non-word tokens. Re-join words split by OCR hyphenation ("proceed- ings" → "proceedings"). Margin notes mixed into sentences (e.g. "… Nandlal Mahajan J. should have been …") can't be removed reliably; that noise is accepted. |
| **Headnote vs judgment** | SCR has a reporter-written headnote between the heading and the judgment, which starts at cues like "The Judgment of the Court was delivered by", "JUDGMENT", or "<NAME>, J.". The headnote is labelled `section_type = headnote`. It **is** indexed (it's an excellent summary for retrieval) but shown to the LLM as `section="headnote (reporter's summary, not the court's words)"`. The verifier won't accept a headnote quote as support for a claim about what *the court held*; it needs a judgment paragraph for that. |
| **Metadata** | Title, decision date, and bench are parsed with regex from the heading. The LLM fills only what the regex misses, plus `outcome` (from the last paragraphs: "Appeal allowed/dismissed") and `area_of_law`. `court` is always "Supreme Court of India". |
| **Quality score** | The share of tokens that are dictionary words (from a word list built into the image). Rows below `SC_MIN_QUALITY` (start at 0.85, tuned by spot checks) are rejected in `select_hf`. |

## 6. Pipeline 2: Query (online)

```
question + history + UI filters
  │
  ├─1─► understand (LLM, fast model)     → QueryPlan
  ├─2─► hybrid search (SQL)               → top 40 chunks (RRF)
  ├─3─► rerank (cross-encoder)            → top 8, ≤3 per case
  ├─4─► confidence gate                   → too weak? return fallback, skip LLM
  ├─5─► generate (LLM)                    → Answer JSON
  ├─6─► verify (pure Python)              → strip unsupported claims
  └─7─► assemble: sources from DB + disclaimer → response, log to messages
```

### 6.1 Query understanding

One LLM call with structured output:

```python
class QueryPlan(BaseModel):
    standalone_question: str        # follow-ups rewritten to stand alone
    legal_issues: list[str]
    key_facts: list[str]
    relevant_acts: list[str]        # includes old + new names, e.g. "IPC s.420" and "BNS s.318"
    area_of_law: list[str]          # from the fixed taxonomy
    semantic_query: str             # dense query in legal language
    keyword_query: str              # terms for websearch_to_tsquery
    suggested_filters: dict         # shown to the user, NOT applied automatically
```

Inputs are the current question plus the last 3 turns (user text and a one-line summary of each answer).

**Only filters the user explicitly sets are applied.** Filters the LLM infers are shown as suggestions. If the LLM guesses "Supreme Court only" wrongly, auto-applying it would silently kill recall. See D-008.

### 6.2 Hybrid retrieval (one SQL query)

```sql
WITH filtered AS (SELECT id FROM documents WHERE <user filters>),
vec AS (
  SELECT c.id, row_number() OVER (ORDER BY c.embedding <=> :qvec) AS rnk
  FROM chunks c WHERE c.document_id IN (SELECT id FROM filtered)
  ORDER BY c.embedding <=> :qvec LIMIT 40
),
kw AS (
  SELECT c.id, row_number() OVER (ORDER BY ts_rank_cd(c.tsv, q) DESC) AS rnk
  FROM chunks c, websearch_to_tsquery('english', :kw) q
  WHERE c.tsv @@ q AND c.document_id IN (SELECT id FROM filtered)
  ORDER BY ts_rank_cd(c.tsv, q) DESC LIMIT 40
)
SELECT id, SUM(1.0 / (60 + rnk)) AS rrf
FROM (SELECT * FROM vec UNION ALL SELECT * FROM kw) u
GROUP BY id ORDER BY rrf DESC LIMIT 40;
```

- RRF constant k = 60 is the standard default; it is configurable.
- Filtering inside the vector search, combined with pgvector ≥ 0.8 iterative index scans, avoids the "HNSW returns 40 rows, then filters drop them all" problem. At 25–50k chunks an exact scan is also fast enough.
- **As built (D-034):** the keyword side ORs only the query's *rare* words. A materialized view `lexeme_stats` counts how many chunks contain each word, and words in more than 3% of chunks are dropped, a stand-in for BM25's IDF, since Postgres `ts_rank_cd` has none. This doubled keyword precision. Noise chunks (D-031) are excluded from both sides. If keyword recall is still weak on the eval, real BM25 via the `pg_search` extension is the upgrade path.

### 6.3 Rerank and diversity

- Score `(semantic_query, chunk.text)` pairs with the cross-encoder.
- Walk down the scores and keep at most `MAX_CHUNKS_PER_CASE` = 3 per document, until there are `RERANK_TOP_N` = 8 chunks.
- Group the kept chunks by document. This becomes the candidate precedent list.

### 6.4 Confidence gate

If the top rerank score is below `LOW_CONFIDENCE_THRESHOLD`, skip generation and return the fallback, with the 2–3 nearest cases listed as *possibly related, weak match*. The threshold started as a guess (0.30) and was **calibrated on the golden set** in milestone 6 to **0.10** (D-041): every unanswerable question scored ≤ 0.031, while 0.30 turned away ~3 in 10 answerable questions whose right judgment had been found.

### 6.5 Generation

The context has **one block per judgment** with a short case ref. The LLM never types case titles or citations; it only references refs and paragraph markers. *(Changed in milestone 4: the first version gave each chunk its own ID, S1..S8, and models kept citing a paragraph under the wrong chunk's ID when a judgment had several chunks; D-037.)*

```
<case ref="D2" title="..." court="..." year="2019" outcome="dismissed">
[¶14] The tenant cannot be dispossessed except in accordance with law ...
[¶15] ...
[...]
[¶22] ...
</case>
```

Unnumbered passages are marked `[P7]` (seq 7) instead of `[¶7]`, so the model can never confuse our numbering with the judge's.

Output schema (Pydantic, enforced by structured outputs):

```python
class Citation(BaseModel):
    case_ref: str      # "D2"
    para: str          # "14" or "P7", a marker that appears inside that case's block
    quote: str         # ≤ 30 words copied verbatim from that paragraph

class Claim(BaseModel):
    text: str
    citations: list[Citation]

class Precedent(BaseModel):
    case_ref: str              # "D2"
    how_decided: list[Claim]
    why_relevant: list[Claim]

class Answer(BaseModel):
    answerable: bool
    issues: list[Claim]
    precedents: list[Precedent]   # 0–5
    analysis: list[Claim]
    next_steps: list[Claim]       # may have empty citations → shown as "general guidance"
    model_confidence: Literal["high", "medium", "low"]
```

Rules in the system prompt:
- Use only the sources.
- Cite every statement about a court's view.
- Never name a case that isn't a source.
- If the sources don't address the question, set `answerable=false`.
- Explain in plain English.
- Don't predict outcomes.
- Say when a precedent is old or pre-dates the 2024 criminal codes.
- Treat headnotes as the reporter's summary, not the court's words.

The system prompt is static so it can be prompt-cached.

**LLM settings** (from `.env`, see §9; D-033):
- `LLM_PROVIDER` picks the implementation in `core/llm.py`: `gemini` (default) or `anthropic`. Both expose the same function, roughly `structured(system, prompt, schema) -> schema instance`, so the rest of the code never imports a vendor SDK.
- Two model settings: a fast model for query understanding and a stronger one for answers. Gemini model IDs are chosen at milestone 4 from the live `client.models.list()` output with your key, not guessed from memory.
- Each provider's own safety/refusal signal is checked before the output is parsed. A blocked or empty response is treated like a low-confidence answer, not a crash.
- Exact SDK parameter names (structured-output config, thinking level) are checked against each SDK's docs when milestone 4 is built.

### 6.6 Citation verifier (`generation/verify.py`)

This is pure Python. It makes **NFR-2 (zero hallucinated citations)** a code guarantee rather than a hope that the prompt works:

```
for each citation in each claim:
  1. case_ref must be one of the cases sent                 else drop citation
  2. para must be a paragraph of that case, and
  3. the quote must fuzzy-match its text (rapidfuzz partial_ratio ≥ 90
     after normalising; quotes under 5 words never count). If the para
     number is wrong but the quote matches another retrieved paragraph
     of the same case, the citation is moved there (D-037)  else drop citation
  3b. in precedents[].how_decided, a citation to a headnote
     paragraph, or to a different case, doesn't count       else drop citation
for each claim:
  4. if it lost all its citations → drop the claim
     (next_steps claims with no citations are kept, labelled "general guidance")
  5. scan claim text for case-name patterns ("X v. Y", "X vs Y")
     and law-report citations (AIR/SCC/INSC regexes); each match must
     appear in a cited paragraph's text or be the title of a source case
                                                            else drop the claim
for each precedent:
  6. case_ref must be a source case; drop if no claims survive
answer:
  7. if no precedents survive, or answerable=false → low-confidence fallback
```

Everything dropped goes into `messages.dropped` with a reason. The eval counts *pre-verification* problems (how often the model tries to hallucinate) separately from *post-verification* ones (must be 0).

### 6.7 Response assembly

The server maps `S3 / ¶14` → `chunk_id`, `document_id`, `paragraph.seq`. It pulls the title and citation **from the DB**, numbers the citations `[1] [2] …` for display, and appends the disclaimer.

## 7. API

All responses are JSON. Admin routes require the header `X-Admin-Token: <ADMIN_TOKEN>`.

| Method | Path | Purpose |
|---|---|---|
| GET | `/health` | DB and model status |
| POST | `/ingest` (admin) | multipart `files` (+ `use_llm`) → the job (202); indexing runs in the background (D-038) |
| GET | `/ingest` (admin) | recent jobs, newest first |
| GET | `/ingest/{job_id}` (admin) | job status and per-file results |
| POST | `/query` | ask a question (below) |
| POST | `/query/stream` | the same, but streams NDJSON: one `{"stage": …}` line as each stage starts (`understand`, `search`, `generate` with passage/judgment counts, `verify`), then `{"result": <the /query response>}` or `{"error": {"status", "detail"}}`. The web app uses this (milestone 7, D-042) |
| GET | `/documents?court=&year_from=&year_to=&area=&q=&source=&page=&page_size=` | browse and filter (`court`/`area` repeatable) |
| GET | `/documents/facets` | courts and areas with counts, year range: the filter sidebar |
| GET | `/documents/{id}` | metadata + paragraphs `[{seq, label, section_type, page, text, noise}]` |
| DELETE | `/documents/{id}` (admin) | remove a judgment (paragraphs and chunks cascade) |
| GET | `/conversations/{id}` | message history |
| POST | `/eval/run` (admin) | `{mode: "retrieval"\|"full", limit}` → `{eval_run_id}` (202); runs in a background thread, one at a time (409 if busy) |
| GET | `/eval/runs` (admin) | recent runs: status, progress, headline metrics |
| GET | `/eval/runs/{id}` (admin) | config, metrics and per-question results (`?pairs=true` adds every judged claim) |

**`POST /query`**

```jsonc
// request
{ "question": "My landlord locked me out without notice...",
  "conversation_id": null,                       // or an existing id
  "filters": { "courts": ["Delhi High Court"], "year_from": 2010, "year_to": null, "areas": ["property_tenancy"] } }

// response (as built in milestone 4; D-036)
{ "conversation_id": "…", "message_id": "…",
  "status": "answered",                          // or "low_confidence" | "declined"
  "message": null,                               // explanation text when not "answered"
  "answer": {                                    // null unless "answered"
    "issues":     [{ "text": "…", "citations": [1] }],
    "precedents": [{ "document_id": 42, "title": "…", "citation": "(2019) 5 SCC 1", "court": "…", "year": 2019,
                     "outcome": "dismissed", "how_decided": [{ "text": "…", "citations": [2,3] }],
                     "why_relevant": [{ "text": "…", "citations": [2] }] }],
    "analysis":   [{ "text": "…", "citations": [1,4] }],
    "next_steps": [{ "text": "…", "citations": [], "general_guidance": true }] },
  "sources": [{ "n": 1, "document_id": 42, "chunk_id": 9334, "title": "…", "court": "…", "year": 2019,
                "para_label": "14", "para_seq": 17, "section": "reasoning",
                "quote": "…", "url": "/case/42#para-17" }],
  "possibly_related": [],                        // up to 3 nearest judgments when not "answered"
  "query_plan": { "standalone_question": "…", "legal_issues": ["…"], "relevant_acts": ["CrPC s. 125", "BNSS s. 144"],
                  "area_of_law": ["family_matrimonial"] },
  "suggested_filters": { "courts": ["Supreme Court of India"] },
  "disclaimer": "CaseCounsel provides general legal information…",
  "timing_ms": { "understand": 900, "embed": 60, "search": 120, "rerank": 2500, "generate": 4800, "verify": 15, "total": 8500 } }
```

Errors: **404** unknown `conversation_id`; **422** invalid input; **503** every configured model is busy ("try again in a minute"), or the database is unreachable; **502** any other LLM failure; **500** anything unexpected, as JSON with a short error ID that is also in the API log (`api/errors.py`, D-042). The same pipeline runs from the command line with `python -m generation "question"`.

## 8. Frontend

| Page | Contents |
|---|---|
| `/` | Left: filter sidebar (courts, year range, areas). Centre: chat thread. Each answer is a card with sections, inline `[n]` citation chips (hover shows the quote, click opens the case), a "possibly related" list for low-confidence replies, and the disclaimer footer. The conversation ID is kept in the URL so refreshing doesn't lose the thread. |
| `/case/[id]` | Metadata header and paragraphs rendered with `id="para-{seq}"` and the printed label in the margin. On load, scroll to the hash and highlight that paragraph (`?hl=17,18` for multiple). Section types are shown as subtle labels. |
| `/admin` | Admin token prompt (kept in `sessionStorage`), drag-and-drop upload, a job list that polls `/ingest/{id}` every 2 s, a documents table, and a "Run eval" button with a metrics table. |

**As built (milestone 5, D-039):** the browser calls the API directly (CORS). Citation chips open the case viewer in a new tab at `/case/{id}?hl={seq}#para-{seq}`. Precedent titles open the judgment. Paragraphs that search skips as noise are greyed with the reason. Next steps without citations carry a "general guidance, not from case law" tag. When the question mentions a court or period, a one-click "Apply as filter" appears. It is never applied automatically (D-008). A low-confidence reply with filters on adds a hint to widen them (US-2). While waiting, the card lists the real stages as the server reports them (`/query/stream`), with a seconds counter. The start screen lists recent conversations (IDs kept in `localStorage`; the messages stay server-side).

## 9. Configuration (`.env.example`)

```ini
# --- Database ---
DATABASE_URL=postgresql+psycopg://casecounsel:casecounsel@db:5432/casecounsel

# --- LLM (D-033) ---
LLM_PROVIDER=gemini                    # gemini | anthropic
GEMINI_API_KEY=
ANTHROPIC_API_KEY=                     # only if LLM_PROVIDER=anthropic
LLM_ANSWER_MODEL=                      # set in milestone 4 from the provider's live model list
LLM_QUERY_MODEL=                       # a faster model for query understanding
LLM_METADATA_MODEL=                    # ingestion fallback (ingest.backfill)
LLM_JUDGE_MODEL=                       # eval faithfulness judge

# --- Embeddings ---
EMBEDDING_PROVIDER=local               # local | voyage
EMBEDDING_MODEL=BAAI/bge-base-en-v1.5
EMBEDDING_DIM=768
EMBEDDING_QUERY_PREFIX=Represent this sentence for searching relevant passages: 
VOYAGE_API_KEY=

# --- Reranker ---
RERANKER_MODEL=cross-encoder/ms-marco-MiniLM-L-6-v2   # D-032
RERANK_CANDIDATES=40

# --- Retrieval / chunking ---
CHUNK_TARGET_TOKENS=380
CHUNK_MAX_TOKENS=450
RETRIEVAL_TOP_K=40
RRF_K=60
KEYWORD_MAX_DF_SHARE=0.03              # D-034
NOISE_MIN_WORD_SHARE=0.55              # D-031
NOISE_MAX_CAPS_SHARE=0.6
RERANK_TOP_N=8
MAX_CHUNKS_PER_CASE=3
LOW_CONFIDENCE_THRESHOLD=0.10          # calibrated on the golden set (D-041)

# --- Ingestion ---
HF_DATASET=overthelex/indian-court-decisions
HF_TOKEN=                              # optional
SC_MIN_QUALITY=0.85
OCR_ENABLED=true
OCR_LANG=eng
OCR_MIN_CHARS_PER_PAGE=50

# --- App ---
ADMIN_TOKEN=change-me
NEXT_PUBLIC_API_URL=http://localhost:8000
LOG_LEVEL=INFO
CORS_ORIGINS=http://localhost:3000
# --- Uploads (milestone 5) ---
UPLOAD_DIR=/data/uploads
UPLOAD_MAX_MB=25
# --- Evaluation (milestone 6) ---
EVAL_OUTPUT_DIR=/data/eval
```

At startup the app checks that `EMBEDDING_MODEL` and `EMBEDDING_DIM` match `index_info`. If they don't, it stops with "re-embed required" rather than returning garbage search results.

## 10. Latency budget (target p95 < 10 s)

| Stage | Budget | Lever if over |
|---|---|---|
| Query understanding | ≤ 1.5 s | **measured 1–14 s on the free tier**; capped at 15 s, then the basic plan is used (D-035) |
| Embed query + hybrid SQL | ≤ 0.3 s | measured ~0.2 s |
| Rerank 40 pairs (CPU) | **≤ 3 s** (measured 2.3–3.3 s, D-032; 2.4 s median in the milestone 6 eval) | thread count and int8 tried in milestone 7: no worthwhile gain (D-042); 25 candidates saves 1.5 s but loses 5 points of recall (D-041) |
| Generation | ≤ 6 s | **measured 4–10 s** with gemini-3-flash-preview; a busy model falls through to the next in the chain |
| Verify + assemble | ≤ 0.1 s | measured < 0.01 s |
| **Total** | **≤ 10.9 s** | **measured ~25 s through the API on the free tier (2026-11-24); full eval 2026-11-26: median 17.8 s, p95 64 s** (understanding 5.5 s and generation 9.3 s median). A paid key is the main lever (D-035). **NFR-1 is not met on the free tier.** |

Generation is the biggest risk. The answer is verified as a whole before it's shown, so v1 does **not** stream tokens. The UI shows stage progress instead ("Understanding… Searching… Reading 8 passages… Checking citations…"), streamed by `POST /query/stream` as each stage really starts (milestone 7). If p95 is over budget after tuning, the fallback plan is to stream verified sections one at a time. Every stage's timing is logged, so we'll know which one to fix.

## 11. Evaluation (`python -m eval.run`)

`golden.jsonl`, one question per line:

```json
{"id": "q017", "question": "…", "filters": {}, "expected_doc_keys": ["KAHC010230392017_1_2022-11-24"],
 "expect_answerable": true, "area": "criminal", "origin": "drafted|manual", "notes": "…"}
```

**Building the golden set (to make labelling manageable):**
1. `python -m eval.draft` picks ~60 corpus judgments spread across topics. For each, the LLM writes a **layperson-style** situation from its facts, deliberately avoiding the judgment's own wording and section numbers.
2. You review each draft: keep, edit, or delete it, and add any other judgments in the corpus that are also relevant. The "also relevant" step matters, otherwise Recall gets under-counted.
3. Add ~5 hand-written `expect_answerable: false` questions. Because the corpus is broad, "not in the corpus" can't be assumed. Each candidate is checked with `python -m retrieval` and kept only if nothing relevant comes back (e.g. foreign law, very niche statutes).
4. Aim for a spread across areas of law, plus ~10 SC-sourced questions so the OCR path is measured separately.

Drafted questions favour finding their own source judgment (the wording overlaps). That's why step 1 avoids the source wording, and why `origin` is recorded so drafted and manual questions can be scored separately.

| Metric | How it's computed |
|---|---|
| Recall@k (k = 5, 10, 40) | Case-level: share of `expected_doc_keys` among the top-k unique documents. Measured both **before** and **after** rerank. |
| MRR | 1 / rank of the first expected document |
| Hallucinated citations | Deterministic: from the verifier logs. Pre-verify count is informational; **post-verify must be 0** |
| Citation faithfulness | An LLM judge rates each (claim, cited paragraph) pair as supported / partial / unsupported. 10% are exported to CSV for manual spot checks |
| Fallback accuracy | For `expect_answerable: false` questions: did we return low_confidence? |
| Latency | p50/p95 overall and per stage |

The output is a printed table plus an `eval_runs` row, so runs can be compared after each change.

**As built (milestone 6):**
- **Files:** `eval/draft.py` (draft questions + pooled "also relevant" labels), `eval/metrics.py` (pure functions, unit-tested), `eval/judge.py` (claim–paragraph pairs, one judge call per answer), `eval/run.py` (CLI and the run itself), `api/routes/eval.py` (`POST /eval/run`, `GET /eval/runs[/{id}]`), `frontend/components/EvalPanel.tsx` (/admin → Evaluation).
- **The golden set** has 67 questions: 50 drafted (9 SC), 5 hand-written answerable, 12 unanswerable. How it was built and its biases: D-040.
- **Two modes:** `--mode retrieval` (plans + search only: ~5 min, ≤ 64 small LLM calls) and `--mode full` (the real `run_pipeline`, the same code `/query` uses, plus the judge). `--plan basic` skips LLM understanding in both, for a run that doesn't depend on the query model.
- **Recorded per run:** a config snapshot (models, thresholds, retrieval settings, golden-file hash), per-question results saved after every question (so /admin shows progress, and a crash keeps what was done), metrics, slices (court, drafted vs. manual), latency, and a threshold sweep. Full runs also write `data/eval/spotcheck_<run>.csv`. Runs interrupted by a restart are marked failed at start-up.
- **Results** (D-041): with LLM query plans, after rerank recall@10 **0.933**, MRR **0.782** (55 answerable questions; basic plans 0.965 / 0.836). Full pipeline: 18 of 19 answerable questions answered, **all 12 unanswerable declined**, **0 of 87 shown sources failed the post-verify re-check** (NFR-2), and the judge rated 73% of 225 claim–paragraph pairs supported (93% supported or partial). The confidence threshold was calibrated to 0.10; with LLM plans the gate is a coarse first filter and the answer model's `answerable=false` does most of the declining.

## 12. Logging, errors, security

- Structured JSON logs to stdout. Each `/query` writes a full `messages` row (§4) for auditing.
- LLM API errors are caught by type: rate limits and server errors are retried by the SDK; anything else returns a friendly 503 and is logged.
- Anything unexpected is caught in `api/errors.py`, inside the CORS layer, so the browser receives it: the database being down gives a 503 with a clear message, anything else a JSON 500 with an error ID that matches the logged traceback (D-042).
- Ingestion errors are recorded per file and never fail the whole job.
- Secrets live only in `.env` (gitignored). `.env.example` has placeholders.
- Uploads are limited to `.pdf`/`.txt`, a max size, filenames are sanitised, and they're stored under `data/uploads/`.
- CORS allows only `localhost:3000`.

## 13. Infra notes (Windows + OneDrive)

- Requires Docker Desktop with the WSL 2 backend.
- Postgres data and the Hugging Face cache use **named Docker volumes**, not folders in the project. Syncing those through OneDrive is slow and can corrupt them. The same applies to `node_modules`.
- The first `docker compose up` downloads ~1.5 GB of models.
- `select_hf` streams up to the full 2.5 GB `high_courts/test.parquet` once, stopping early when `--limit` is reached. Only the small subset file (~10–50 MB) is written to `data/raw/`. An optional `HF_TOKEN` in `.env` raises Hugging Face rate limits but isn't required.

## 14. Key risks

| Risk | Mitigation |
|---|---|
| Supreme Court OCR noise (wrong case boundaries, garbled words) | Heading-based trimming, quality-score filter, `boundary = uncertain` flag, separate eval slice for SC questions. Fuzzy quote matching (≥ 90) tolerates small OCR errors |
| SC judgments are old (mostly pre-1997); the law may have changed | Year shown on every precedent; the system prompt asks the model to note when a precedent is old or pre-dates the 2024 criminal codes |
| Headnote mistaken for the court's holding | Labelled `headnote`; the verifier requires judgment text for "the court held" claims |
| Most dataset rows are short procedural orders | Length and outcome filters in `select_hf`; the `reportable` flag is available as a later ranking boost |
| Paragraph splitting errors (no line breaks) | Sequential-run rule, fallback passages, unit tests on real samples, spot checks in the case viewer |
| Multi-case judgments (one judgment covering several linked petitions) | Deduplication by text hash; the title shows the lead case |
| Broad corpus of 500 docs → frequent "no precedent" | Expected and acceptable; the eval tracks the fallback rate; scale to ~5,000 docs in milestone 7 (~1 hour of CPU indexing) |
| OCR quality on scanned uploads | Per-page OCR, `ocr_pages` count shown in admin, manual spot checks |
| Heuristic section labels are wrong | Retrieval doesn't depend on them (they're a label plus embedding context); measure, then add an LLM labeller if needed |
| Corpus too small or narrow → frequent low-confidence replies | This is correct behaviour; the eval tracks the fallback rate; the admin adds documents |
| IPC → BNS (2024) terminology gap | Query understanding emits both old and new section names |
| Latency over 10 s | Per-stage timings, effort/model knobs, the streaming fallback plan |
| Users over-trust answers | Disclaimer, no outcome prediction, conservative fallback, visible quotes |
