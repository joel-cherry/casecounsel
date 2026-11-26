# Decisions Log

Non-obvious technical choices and why they were made. Newest entries at the bottom.
Status values: **Proposed** (awaiting your approval), **Accepted**, **Superseded by D-xxx**.

---

### D-001: Single Postgres for metadata, vectors, and keyword search
- **Status:** Accepted (2026-11-23)
- **Decision:** PostgreSQL 16 + pgvector + built-in full-text search. No separate vector DB.
- **Why:** Filters are plain SQL joins, there's one backup and one container, and hybrid search fits in a single query. At 25–50k chunks, pgvector is fast.
- **Revisit if:** the corpus grows past ~1M chunks, or `ts_rank_cd` keyword recall is weak. In that case, try BM25 via `pg_search` first.

### D-002: The LLM cites by source ID, never by case name
- **Status:** Accepted (2026-11-23)
- **Decision:** Retrieved passages are labelled `S1..S8` (and cases `D1..Dn`). The model's JSON references those IDs plus a paragraph label and a short verbatim quote. Titles and citations shown to the user come from the database.
- **Why:** The model can't misspell or invent a case title it never has to write. This is the main defence behind the "0 hallucinated citations" requirement.

### D-003: Deterministic citation verifier with quote matching
- **Status:** Accepted (2026-11-23)
- **Decision:** After generation, Python code checks every citation: the source ID exists, the paragraph is in that source, and the quote fuzzy-matches (≥ 90). It also scans claim text for case names or law-report citations that aren't in the retrieved text. Claims left with no support are dropped.
- **Why:** A prompt alone can't guarantee zero hallucinations; code can. Quote matching also catches "right case, wrong paragraph".
- **Trade-off:** Some legitimate claims will be dropped when the quote is slightly paraphrased. We'll tune the threshold on the eval set.

### D-004: Chunk size follows the embedding model's context limit
- **Status:** Accepted (2026-11-23: CPU laptop, 16 GB RAM → `bge-base-en-v1.5` + `bge-reranker-base`, ~400-token chunks)
- **Decision:** With the default `bge-base-en-v1.5` (512-token limit), chunks target ~400 tokens with a hard max of 500. The spec's 400–800 range applies only with a long-context embedder such as `bge-m3`.
- **Why:** Embedding models silently truncate. A 800-token chunk embedded by BGE-base would be represented only by its first ~512 tokens, and the reasoning at the end would be invisible to search.

### D-005: Add a `paragraphs` table
- **Status:** Accepted (2026-11-23)
- **Decision:** Store every paragraph with its printed label (e.g. "12.1") and our own sequence number, separately from chunks.
- **Why:** Paragraphs are the unit of citation and highlighting, while chunks are the unit of retrieval. Keeping them separate makes the case viewer, the verifier's paragraph check, and "¶N" display simple and exact.

### D-006: Contextual header on embedded text
- **Status:** Accepted (2026-11-23)
- **Decision:** Embed `"{title} | {court} | {year} | section: {type}\n{text}"`, but store and display only `{text}`.
- **Why:** Short chunks like "the appeal is dismissed with costs" mean nothing without their case context. This is a cheap, well-known retrieval boost.

### D-007: FastAPI BackgroundTasks + a jobs table instead of Celery/Redis
- **Status:** Accepted (2026-11-23)
- **Decision:** Uploads start a background task inside the API process. Job status is stored in `ingest_jobs`.
- **Why:** It's far simpler for a beginner codebase and fine at 500 documents. Ingestion is idempotent, so a lost job (API restart) is fixed by re-uploading.
- **Revisit if:** ingestion gets slow enough to hurt query latency, in which case move it to a separate worker container.

### D-008: LLM-inferred filters are suggestions, not applied automatically
- **Status:** Accepted (2026-11-23)
- **Decision:** Only filters the user sets in the UI restrict retrieval. Filters the model infers are returned as `suggested_filters`.
- **Why:** A wrong guess (e.g. "Supreme Court only") would silently remove the best precedent. Recall matters more than precision at the retrieval stage.

### D-009: Golden set in a JSONL file keyed by `doc_key`
- **Status:** Accepted (2026-11-23) (changes the spec's `eval_questions` table)
- **Decision:** Store eval questions in `backend/eval/golden.jsonl` under git. Refer to cases by a stable `doc_key` slug, not by database ID. Results go in an `eval_runs` table.
- **Why:** It's easier to hand-label and review in diffs, and it survives dropping and re-ingesting the database.

### D-010: No token streaming in v1; show stage progress instead
- **Status:** Accepted (2026-11-23)
- **Decision:** The answer is generated as structured JSON, verified, then returned whole. The UI shows progress stages.
- **Why:** Streaming unverified text would show the user claims that the verifier might later remove.
- **Revisit if:** p95 latency exceeds 10 s. The plan then is to stream verified sections one at a time.

### D-011: Claude settings
- **Status:** Superseded by D-033 (2026-11-24: you switched to a Gemini key). The per-stage model settings idea carries over.
- **Decision:** Default model `claude-opus-5-5` for every LLM stage, with each stage's model ID and effort set separately in `.env`. Set effort explicitly: `low` for query understanding, `medium` for answers. Use structured outputs through `messages.parse()` with Pydantic models. Server-side refusal fallback (`fallbacks: "default"`) is on by default and configurable.
- **Why:** Separate settings per stage let us trade cost and latency per stage without touching code. Structured outputs remove JSON-parsing bugs.

### D-012: Corpus = filtered subset of the `overthelex/indian-court-decisions` dataset
- **Status:** Accepted (your choice, 2026-11-23)
- **Decision:** Stream `high_courts/test.parquet` from Hugging Face. Filter for English, substantive (≥ 10k characters), 2015+ (configurable), real outcomes; deduplicate; and save a 500-row subset to `data/raw/hf_subset.parquet` with `python -m ingest.select_hf`. Admin PDF/TXT upload stays as a second path.
- **Why:** The dataset is large, CC BY 4.0, and already has text plus most metadata, so it saves us the OCR and metadata-extraction work. Only ~9% of High Court rows are substantive judgments (median row = 2,800 characters), so filtering is essential. The test split alone (1.46M rows) has ~130k substantive judgments, more than enough, so we never touch the 19 GB train file.
- **Obligation:** CC BY 4.0 attribution in the README and UI footer (PRD NFR-8).

### D-013: Supreme Court coverage
- **Status:** Accepted (your choice, 2026-11-23: include cleaned English SC rows)
- **Finding:** The dataset's `supreme_court` part is OCR of printed law reports. All metadata columns are empty. It's mostly 1950–1996 (31 of 5,019 sampled rows are after 2005), only ~31% English, and each row includes fragments of the neighbouring cases.
- **Decision:** Include ~100 SC judgments (configurable) after the dedicated cleanup in D-017. Build it as milestone 2b, after the HC path works end to end, so OCR problems can't block the rest of the pipeline.
- **Known limits:** the SC precedents are old law, and some OCR noise will remain. Both are made visible to the user rather than hidden.

### D-014: Paragraph detection on text without line breaks
- **Status:** Accepted (2026-11-23)
- **Decision:** Detect inline paragraph numbers and keep only the longest run that goes up by one (1, 2, 3 …). If that run has fewer than 5 steps, fall back to sentence-boundary passages labelled by position (`P7`), shown as "passage 7", never "¶7".
- **Why:** The dataset has no newlines at all, and numbers like "Section 3." and numbered respondent lists would create false paragraphs. Requiring a sequential run filters those out. Labelling our own passages differently keeps citations honest about what the judge numbered.

### D-015: Judgment header not indexed
- **Status:** Accepted (2026-11-23)
- **Decision:** Everything before the first numbered paragraph or the JUDGMENT/ORDER marker is labelled `header`. It's stored and shown in the case viewer, but not chunked or embedded.
- **Why:** Headers are long lists of party names, addresses, and advocates. They add noise to retrieval (names match random queries), and keeping personal details out of the search index is the safer default.

### D-016: Court name from the CNR prefix
- **Status:** Accepted (2026-11-23)
- **Decision:** `court` comes from a lookup table on the first 4 characters of the CNR (`KAHC` → High Court of Karnataka, `BRHC` → Patna High Court, `HCBM` → Bombay High Court, …). The table is built in milestone 2 from the prefixes that actually appear.
- **Why:** The dataset's `court_name` column is empty in our sample, and `bench` holds internal database names (`newos`, `patnahcucisdb94`). The CNR prefix is the eCourts standard and is always present.

### D-017: Supreme Court OCR cleanup design
- **Status:** Accepted (2026-11-23)
- **Decision:**
  - Derive the SCR citation and page range from the `cnr`.
  - Trim the neighbouring-case fragments using the case-heading pattern.
  - Strip running heads but keep page numbers per paragraph.
  - Label the reporter's headnote as `headnote`.
  - Filter rows by a dictionary-word quality score.
- **Why:**
  - Page-pinpoint citations ("[1974] 3 SCR 397, p. 412") are how lawyers actually cite SCR, and they come for free.
  - Without trimming, a retrieved chunk could belong to a *different* case than the one it's attributed to. That would be a wrong citation even though every individual check passes.
  - Headnotes are written by the reporter, not the court. They help retrieval, but must not be presented as the holding (the verifier enforces this for `how_decided`).

### D-018: Broad corpus, stratified sampling, fixed area-of-law taxonomy
- **Status:** Accepted (your choice, 2026-11-23: broad, all areas)
- **Decision:** Sample High Court judgments evenly across courts (capped per court) and Supreme Court judgments across decades. Don't filter by topic. `area_of_law` uses this taxonomy (multi-label): `constitutional_writ, criminal, bail, civil_procedure, property_land, tenancy_rent, contract_commercial, banking_cheque, family_matrimonial, motor_accident, service_employment, labour_industrial, tax, consumer, company_insolvency, arbitration, environment, education, intellectual_property, election, other`.
- **Why:** Even sampling keeps one big court (Madras, Patna) from dominating. A fixed list keeps the UI filter and eval breakdowns stable.
- **Trade-off:** More low-confidence replies at 500 documents. Scaling to ~5k documents is the remedy (milestone 7).

### D-019: Full schema created in milestone 1, as a hand-written SQL migration
- **Status:** Accepted (2026-11-23)
- **Decision:** Migration `0001` creates the pgvector extension and every table from ARCHITECTURE §4 using plain SQL. `core/models.py` defines the same tables as ORM classes. `alembic check` (run in milestone 1) confirms the two match.
- **Why:** The SQL reads exactly like the architecture doc, which makes it easier to learn from than auto-generated Alembic operations. `alembic check` catches it if the two ever drift apart. Creating the full schema now lets milestone 2 focus purely on ingestion.
- **Note:** The `vector(768)` size is fixed when the migration runs (`EMBEDDING_DIM`). Switching to an embedding model with a different size means a new migration plus a full re-embed.

### D-020: Everything runs inside containers; DB host port 5434
- **Status:** Accepted (2026-11-23)
- **Decision:** All Python (API, CLIs, tests, migrations) runs inside the `api` container (Python 3.12) via `docker compose exec api …`. Postgres is published on `127.0.0.1:5434`, configurable with `DB_HOST_PORT`, and only for DB tools.
- **Why:** The host has Python 3.14. The container gives one pinned Python version for everyone, whatever the host has installed. Ports 5432 and 5433 are already used by two local Postgres installs on this machine. Binding to 127.0.0.1 keeps the DB off the network.

### D-021: Frontend container added in milestone 5, not milestone 1
- **Status:** Accepted (2026-11-23)
- **Decision:** `docker-compose.yml` has only `db` and `api` for now.
- **Why:** An empty Next.js app would add a slow `npm install` to every rebuild with nothing to show for it.

### D-022: Chunk target 380 / max 450 tokens (not 400 / 500)
- **Status:** Accepted (2026-11-23, milestone 2)
- **Decision:** `CHUNK_TARGET_TOKENS=380` and `CHUNK_MAX_TOKENS=450`, counted with the embedding model's own tokenizer.
- **Why:** Each chunk is embedded together with a context header ("title | court | year | section"), which takes about 30–40 tokens. bge-base reads at most 512 tokens, so 450 + header still fits and nothing gets silently cut off.

### D-023: How Supreme Court rows are accepted
- **Status:** Accepted (2026-11-23, milestone 2)
- **Decision:** A Supreme Court row is used only if (1) its own case heading is found in the first half of the text, (2) the start of the judgment ("The Judgment of the Court was delivered by…", "SARKAR, J.-…") is found, and (3) OCR quality is ≥ 0.85.
  - Headings are found **bench-first**: the "[JUDGES JJ.]" bracket is the anchor, and we look backwards for the date and title.
  - Margin running titles ("X v. Y (Mathew, J.) 61") are turned into page markers.
- **Why:** Measured on all 1,433 English rows of the SC test file:
  - Earlier regex versions left 46–51% of rows with unknown boundaries.
  - One version hung, because a lazy title pattern followed by a lazy bench pattern backtracked catastrophically.
  - Running titles were being mistaken for the next case, which cut judgments short.
  - With the final rules, **55% of rows are usable** (~1,600 across test + validation), covering every decade 1950s–1990s. Spot checks show judgments starting at the right sentence and ending at "Appeal allowed/dismissed".
- **Rule (2) is the safety rule:** without a judgment start we can't tell the reporter's headnote from the court's words. We'd rather skip the row than risk presenting a headnote as a holding.

### D-024: LLM metadata fallback postponed until an API key exists
- **Status:** Accepted (2026-11-23, milestone 2)
- **Decision:** Milestone 2 runs without `ANTHROPIC_API_KEY`. `area_of_law` comes from rules only, and anything the rules can't place is stored as `["unclassified"]`. Uploads get only regex metadata. A `python -m ingest.backfill` command that asks Claude to fill these gaps will be written in milestone 4, when it can actually be tested against the API.
- **Why:** You asked to proceed without a key. Writing LLM code that can't be run would mean shipping untested code.

### D-025: High Court selection reads 8 random row groups, not the whole file
- **Status:** Accepted (2026-11-23, milestone 2)
- **Decision:** `select_hf` reads `--hc-row-groups 8` (seeded) of the 74 row groups in `high_courts/test.parquet`. That's about 160k rows and roughly 280 MB downloaded, instead of 2.5 GB.
- **Why:** Sampling showed that courts are mixed across row groups: 2 row groups already contained 23 of the 24 court prefixes. A handful of row groups gives thousands of substantive candidates from nearly every court. Raise `--hc-row-groups` if a court is missing.

### D-026: CPU-only PyTorch in the image
- **Status:** Accepted (2026-11-23, milestone 2)
- **Decision:** The Dockerfile installs `torch` from the PyTorch CPU wheel index before `requirements.txt`.
- **Why:** The default PyTorch wheel bundles ~2 GB of CUDA libraries that a laptop without an NVIDIA GPU can't use.

### D-027: `/ingest` upload endpoints built with the admin UI (milestone 5)
- **Status:** Accepted (2026-11-23, milestone 2)
- **Decision:** Milestone 2 delivers the pipeline and the CLI. The `POST /ingest` and `GET /ingest/{job_id}` endpoints are added in milestone 5, together with the `/admin` page that uses them.
- **Why:** The CLI covers the dataset, which is the main corpus. Building the endpoints next to their only user avoids guessing the API shape twice.

### D-028: Plausibility checks on numbered paragraphs; never drop text
- **Status:** Accepted (2026-11-23, milestone 2). Refines D-014.
- **Decision:**
  - Paragraph numbers may be written "12." or "12)" (Gauhati style).
  - A numbered run is accepted only if (a) its median paragraph has ≥ 12 words and (b) the header before paragraph 1 is at most half the text. Otherwise that run is discarded and the next best is tried (up to 5 times), then we fall back to passages.
  - Over-long paragraphs are split into sub-parts (a)…(z), (aa)… with no limit.
  - A paragraph still over the chunk limit is cut at sentence boundaries, then by words as a last resort.
- **Why:** Inspecting real output (not just the tests) found three silent failures:
  - An Orissa judgment's table of 999 connected cases won "longest run", which put the whole judgment inside "paragraph 999".
  - A Gauhati judgment numbered "1)…19)", so a 6-item relief list became the run and the **entire judgment was labelled header**, which is excluded from search.
  - The old (a)–(z) limit dropped text beyond 26 sub-parts.
  - After the fix: 500/500 documents parse, 0 chunks exceed 450 tokens, and 186/500 documents have printed paragraph numbers. The rest use passage numbers ("passage 7").

### D-029: Embedding speed on this laptop; keep bge-base for now
- **Status:** Accepted (2026-11-23, milestone 2)
- **Finding:** Embedding runs at only **~2–3 chunks/s** on this machine (Intel Core Ultra 5 125H inside Docker/WSL 2), so the 500-document corpus (~9,500 chunks) takes about an hour to index. Measured on 64 real chunks (avg 283 tokens):

  | Setup | chunks/s |
  |---|---|
  | PyTorch, 9 threads (default), batch 32 | 2.1 |
  | PyTorch, 18 threads | 1.9 |
  | **PyTorch, 6 threads, batch 16** | **2.7** |
  | ONNX Runtime fp32 | 2.7 |

  This CPU has 4 performance cores and many efficiency cores. Spreading work onto the slow cores makes the whole batch wait, so fewer threads is faster.
- **Decision:** Keep `bge-base-en-v1.5` (the approved model and the best retrieval quality), with `EMBEDDING_THREADS=6` and `EMBEDDING_BATCH_SIZE=16`. Indexing is a one-time cost, and a query embeds one short sentence (well under a second).
- **Revisit at milestone 7 (scaling to ~5,000 docs ≈ 10 hours at this speed).** Options, in order:
  1. An int8-quantized ONNX model (typically ~2× on CPU; needs `optimum`, and passages and queries must use the same backend).
  2. `bge-small-en-v1.5` (~3× faster, slightly lower retrieval quality, 384-dim vectors → new migration + full re-embed).
  3. Run the one-off indexing on a machine with a GPU.

### D-030: Supreme Court decision dates; fallback search with a report-year window
- **Status:** Accepted (2026-11-23, milestone 2)
- **Context:** After the first full ingest, 48 of 100 SC judgments had no decision date. Either OCR left a stray margin letter between the heading date and the bench (`OCTOBER 27, 1988 B [G.L. OZA ...`), or the report is from the 1950s–60s and prints the date just before the judgment (`1959. April 21. The Judgment of the Court was delivered by ...`).
- **Decision:** If the heading gives no date, search the text before the judgment start for `Month D, YYYY`, then `YYYY. Month D.`, and accept the first date whose year is the SCR volume year or the year before (cases are reported in the year of decision or the next one). This rejects dates from the facts, such as "On May 9, 1952". It recovered 43 of the 48 dates; 5 SC judgments stay undated rather than get a guessed date.
- **Note:** The year is in each chunk's embedding header, so the 48 documents were deleted and re-ingested, not just updated.

### D-031: Mark noise chunks as not searchable (keep them for the case viewer)
- **Status:** Accepted (2026-11-24, milestone 3)
- **Finding:** Scoring every chunk showed ~13% of the index was noise that would pollute both vector and keyword search:
  - **Garbled:** control characters from PDFs with broken font encodings (mostly Karnataka and Punjab & Haryana), Hindi typed in a legacy font that comes out as Latin gibberish ("x;k gS \ 4- D;k oknh"), OCR soup.
  - **Boilerplate:** ALL-CAPS party name/address lists ("NARASIMHAPPA S/O LATE KADIRAPPA AGED ABOUT 65 YEARS…"), exhibit appendices at the end of Kerala judgments, cause titles. These aren't legal reasoning, and they're personal data the PRD says shouldn't be indexed.
- **Decision:** `ingest/quality.py::chunk_noise` labels a chunk `garbled` if >1% of its characters are control characters, or <55% of its words are dictionary words (`NOISE_MIN_WORD_SHARE`). It labels it `boilerplate` if >60% of its words are ALL CAPS (`NOISE_MAX_CAPS_SHARE`). The label goes in a new `chunks.noise` column (migration 0002). Retrieval only searches `noise IS NULL`; ingestion skips embedding noise chunks (~13% faster). The text stays, so the case viewer still shows the whole judgment. `python -m ingest.mark_noise` re-labels existing chunks after a threshold change.
- **Thresholds** were picked by reading samples either side of them. The caps limit is 60%, not 55%, because a real reasoning chunk full of case numbers ("All counsel agree that the issues stand squarely covered… W.P.(C) No.11335 of 2018") scored 0.56. Result: 847 garbled + 419 boilerplate of 9,547 chunks.
- **Why not delete them:** citations point at paragraphs, and the case viewer must show the judgment as the court wrote it.

### D-032: Reranker = `cross-encoder/ms-marco-MiniLM-L-6-v2`, not `bge-reranker-base`
- **Status:** Accepted (2026-11-24, milestone 3). Revisit with the golden set in milestone 6.
- **Measured** on 10 test questions with "silver" labels (a chunk counts as on-topic if it matches a topic regex, e.g. *cheque* + *Section 138*; crude, but it treats every model the same). Each model reranked the same 40 hybrid candidates:

  | Reranker | Precision@8 | MRR | CPU time / query |
  |---|---|---|---|
  | none (RRF order) | 0.51 | 0.70 | n/a |
  | **ms-marco-MiniLM-L-6-v2** | **0.59** | 0.85 | **2.3 s** |
  | mxbai-rerank-xsmall-v1 | 0.59 | 0.85 | 72 s |
  | gte-reranker-modernbert-base | 0.57 | 0.90 | 25 s |
  | bge-reranker-base (original plan, D-004) | 0.53 | 0.70 | 18 s |
  | ceiling: a perfect reranker on the same pool | 0.72 | 0.90 | n/a |
- **Decision:** MiniLM-L-6 ties for best and is 8–30× faster. Scores go through a sigmoid so they're 0–1 for any model (`LOW_CONFIDENCE_THRESHOLD` keeps its meaning if you swap models in `.env`).
- **Keep 40 candidates:** ~15% of the final top-8 came from below RRF rank 25, so trimming the pool to save time loses good results.
- **Lesson:** the ceiling (0.72) shows that the *candidate pool* limits quality more than the reranker. That's why D-034 and the milestone 4 query rewrite matter more than a bigger reranker.
- **Known weakness:** it's trained on web search, not Indian legal text. It gave 0.000 to a clearly relevant maintenance passage. The golden set in milestone 6 will tell us how often that happens.

### D-033: LLM provider is switchable; Gemini is the default
- **Status:** Accepted (2026-11-24; supersedes D-011)
- **Context:** You plan to use a Gemini API key rather than Claude. The spec already requires every model/provider to be configurable via `.env`.
- **Decision:** `LLM_PROVIDER=gemini|anthropic`. `core/llm.py` (milestone 4) defines one small interface, "give me an instance of this Pydantic schema", with one class per provider (`google-genai` SDK / `anthropic` SDK). Retrieval, generation and eval never import a vendor SDK directly. Gemini model IDs are chosen in milestone 4 from the live `client.models.list()` output, because model names change often and guessing from memory is how you get 404s.
- **Things to know about Gemini:**
  - On Google's **free tier, prompts and responses may be used to improve Google's products**. Users type their own legal situations into this app, so for anything beyond personal testing use a paid (billing-enabled) key. Worth a line in the README.
  - Free-tier rate limits are low. Evaluation (milestone 6) runs ~60 questions × 3 calls, so it will need throttling/retries.
- **Unchanged:** the citation verifier (D-009) is pure Python, so the zero-hallucinated-citations guarantee doesn't depend on which LLM is used.

### D-034: Keyword search ORs only the *rare* query words (IDF stand-in)
- **Status:** Accepted (2026-11-24, milestone 3). Re-tune `KEYWORD_MAX_DF_SHARE` on the golden set in milestone 6.
- **Problem:** Postgres `ts_rank_cd` has no IDF (unlike BM25): a chunk that says "section" ten times outranks one that says "maintenance" once. And `websearch_to_tsquery` ANDs every word, which a plain-English question rarely satisfies. Keyword search was mostly adding noise (its top 10 were only 23% on-topic).
- **Decision:** A materialized view `lexeme_stats` (migration 0003; refreshed by `ingest` and `ingest.mark_noise`) counts how many searchable chunks contain each stemmed word. Before searching, query words found in more than 3% of chunks (`KEYWORD_MAX_DF_SHARE`) are dropped, the rarest 12 are kept, and they're ORed together. If every word is common, the two rarest are kept anyway.
- **Measured** on the silver set:

  | Keyword query | Keyword P@10 | On-topic chunks in the 40-candidate pool | Final P@8 (reranked) |
  |---|---|---|---|
  | OR of all words (before) | 0.23 | 11.0 | 0.59 |
  | rare words, ≤ 25% | 0.26 | 11.7 | 0.61 |
  | rare words, ≤ 10% | 0.29 | 12.4 | 0.62 |
  | **rare words, ≤ 3%** | **0.47** | **14.3** | **0.64** |
  | rare words, ≤ 1% | 0.37 | 13.4 | 0.66 |
- **Trade-off:** a common word that matters can be dropped ("acquired my **land**" keeps only "acquir" and "littl"). The milestone 4 query rewrite supplies legal keywords, which fixes most of these. The upgrade path if that isn't enough is real BM25 via the `pg_search` extension (ARCHITECTURE §6.2).

### D-035: Gemini models, model chains, and living with the free tier
- **Status:** Accepted (2026-11-24, milestone 4). Re-check model IDs whenever Google announces changes; preview models can be retired at short notice.
- **How the models were chosen:** from the live `client.models.list()` for your key (not from memory), then by measuring.
  - Availability (free tier, 2026-11-24): `gemini-2.5-flash` is retired for new users (404). `gemini-3.1-pro-preview` has no free quota (429). `gemini-3.8-flash` was overloaded (503) on every try. Others alternated between working, 503 "high demand" and 504 "deadline expired" from one minute to the next.
  - Answer quality: the same retrieved cases for 4 questions, given to each model (after the D-037 fix):

    | Answer model | Calls OK | Avg time | Answered | Citations verified |
    |---|---|---|---|---|
    | **gemini-3-flash-preview** | 4/4 | 6.8 s | 3 | 50/51 |
    | gemini-3.5-flash-lite | 4/4 | 3.0 s | 2 | 12/12 (shorter answers) |
    | gemini-3.5-flash | 3/4 | 28.6 s | 0 (overly cautious) | 3/3 |
    | gemini-3.1-flash-lite | 1/4 | n/a | 0 | n/a |
- **Decision:**
  - Every model setting is a **comma-separated chain, best first**. A busy (429/503) or too-slow (504/timeout) model falls through to the next one. A safety block or a broken request does not, because retrying elsewhere wouldn't fix it.
  - Answers: `gemini-3-flash-preview,gemini-3.5-flash-lite,gemini-3.5-flash`.
  - Query understanding: `gemini-3.5-flash-lite,gemini-3.1-flash-lite`, thinking `minimal`, with a **15 s timeout**. If it fails, search runs on the basic plan (milestone 3 behaviour) instead of failing.
  - The SDK retries each model once for 429/503, but never for 504 (it would only double the wait).
  - If a model rejects the requested thinking level (400), the request is resent at that model's default.
- **Measured end to end** through the running API: ~25 s (understanding 13.6 s, rerank 3.2 s, generation 7.4 s). That's well over the 10 s target (NFR-1), almost all of it in free-tier queueing. Options, for milestone 7: a billing-enabled key (also fixes the free-tier data-use issue in D-033), skipping LLM understanding for questions that already use legal terms, or streaming stage progress so the wait is visible.
- **The LLM plan is worth its cost:** "My husband deserted me. Can I claim maintenance?" scored 0.021 with the basic plan (low confidence) and 0.769 with the LLM plan (CrPC s. 125 / BNSS s. 144, HAMA s. 18 ...).

### D-036: Citation verifier details, and what "verified" does and doesn't mean
- **Status:** Accepted (2026-11-24, milestone 4)
- **Decisions** (on top of the rules in ARCHITECTURE §6.6):
  - **Quotes:** `rapidfuzz.partial_ratio ≥ 90` after normalising case, quotes, dashes, punctuation and our `[¶n]` markers, so harmless differences (a dropped comma, curly quotes) pass and invented wording doesn't. Quotes under **5 words** never count: "changing the locks" matches too many paragraphs to prove anything.
  - **A precedent's `how_decided` must cite that same case** (and never its headnote). Without this, the model could describe case D1's holding while quoting case D2.
  - **Case names in prose:** the model writes `[D2]`, and the server swaps in the real title. Any "X v. Y" or AIR/SCC/SCR/INSC citation the model types itself must fuzzy-match a source title or citation (≥ 80), or appear in a cited paragraph. Otherwise the whole claim is dropped.
  - **`next_steps`:** a step written with no citations is kept and labelled *general guidance*. A step that *tried* to cite and failed is dropped, because it claimed support it doesn't have.
  - The same paragraph cited several times becomes one numbered source `[n]`.
- **What "verified" means:** every citation points to a paragraph that was really retrieved, and the quoted words really are in it. **It does not prove that the claim's wording follows from the quote.** A claim can paraphrase a real paragraph badly. That's what the milestone 6 faithfulness judge measures, and why answers show the quote next to each source.
- **API statuses:** `answered`; `low_confidence` (weak retrieval, `answerable=false`, or nothing survived verification), which returns the 3 closest judgments as `possibly_related`; and `declined` (the provider's safety filter refused). If every configured model is busy, the API returns **HTTP 503** with a "try again in a minute" message rather than an unverified answer.

### D-037: One context block per judgment (cite case + paragraph), and a safe paragraph-number correction
- **Status:** Accepted (2026-11-24, milestone 4; changes ARCHITECTURE §6.5 / §6.6)
- **Finding:** with one ID per retrieved chunk (S1..S8, the original design), only 3–32% of citations survived verification. Almost every drop was "paragraph P4 is not in S4": the quote was real and the paragraph was real, but the model filed it under a sibling chunk of the same judgment (judgment D1 had arrived as S1, S2 and S5).
- **Decision:**
  1. The prompt has one `<case ref="D1">` block per judgment, its retrieved paragraphs in reading order (with `[...]` for gaps). A citation is `case_ref` + `para` + `quote`. Paragraph markers are unique within a judgment, so nothing is lost.
  2. If the paragraph number is wrong but the quote is found word-for-word in another retrieved paragraph *of the same case*, the verifier moves the citation there and counts it (`paras_corrected`). The guarantee is unchanged: every displayed citation points at a real retrieved paragraph that contains the quoted words.
- **Effect:** gemini-3-flash-preview went from 22/68 to 50/51 citations verified. 17 of the 50 needed the correction, so models are good at quoting and sloppy at numbering.

### D-038: Uploaded judgments get their metadata from the LLM, and are indexed by an in-process job
- **Status:** Accepted (2026-11-24, milestone 5)
- **Problem:** an uploaded PDF/TXT has no metadata columns, and the rules in `metadata.py` can't reliably find the title, court or date in free text. Before this, an upload's title was its file name, with no court, date or outcome, so filters and precedent cards were useless for it.
- **Decision:** `ingest/upload_metadata.py` shows the metadata model chain the first ~1,500 and last ~600 words of the judgment (cause title, bench and date are at the start; the result is at the end). It asks for title, court, date, case number, report citation, judges, outcome and 1–3 areas, in a fixed schema. The prompt lists the court names already in the corpus so the court filter stays consistent, and says to leave anything not printed empty. A date is kept only if it is a real date between 1947 and today. Each LLM-filled field is recorded in `metadata_source` as `llm:<model>`, and the case viewer then says "read by an AI model and may contain mistakes". The area policy is the same as `ingest.backfill`: rules first, LLM only when the rules find nothing.
- **If the LLM fails,** the file is still indexed under its file name, and the job shows a warning. The admin can also turn the LLM off per upload.
- **Duplicates are checked before the LLM call** (hash of the cleaned text), so re-uploading costs nothing. The same file name with different text gets a `_<hash>` suffix on its `doc_key` rather than being refused.
- **Jobs (D-007 as built):** `ingest/jobs.py` runs one job at a time (a lock, because embedding is CPU-bound and shares the CPU with /query). It updates the job's per-file `files` list after every file, so /admin can show progress. At API start-up, jobs left `queued`/`running` by a restart are marked failed with "upload it again".
- **Tested on 2 judgments not in the corpus** (a Gujarat HC appeal rendered as an 8-page PDF, a Bombay HC appeal as TXT): title, court, date (matching the eCourts record), bench, case number and outcome all correct. The uploaded Bombay case was the top search result for its topic immediately after indexing.

### D-039: Frontend choices (milestone 5)
- **Status:** Accepted (2026-11-24, milestone 5)
- **The browser calls the API directly** at `NEXT_PUBLIC_API_URL` (CORS allows `CORS_ORIGINS`, default `http://localhost:3000`). Every page is a client component. There is no Next.js server-side data fetching or proxy, so there's only one place to look when a request fails. The trade-off: no server-rendered SEO, which a local tool doesn't need.
- **No fake progress.** Answers aren't streamed (they're verified as a whole, ARCHITECTURE §10), and the server doesn't report its stages. So the waiting card shows a live seconds counter and one honest sentence ("usually 20–30 seconds"), not stage names guessed from elapsed time. Real stage progress (SSE) is a milestone 7 option if latency stays high.
- **Citations:** `[n]` chips show the case, paragraph and exact quote on hover or keyboard focus. Clicking opens `/case/{id}?hl={seq}#para-{seq}` in a **new tab**, so the chat stays where it was. Paragraphs are anchored by our `seq` (always present). The printed number, where there is one, is shown in the margin and in the label (¶ 14 vs passage 7).
- **State:** the conversation ID is in the URL (`/?c=…`), so a refresh or a shared link rebuilds the thread from `GET /conversations/{id}`. Saved replies now include `query_plan`, so "How I read your question" survives a refresh. Filters are remembered in `localStorage` (this browser only). The admin token is kept in `sessionStorage`, so it's forgotten when the tab closes.
- **Docker dev server uses webpack, not Turbopack** (`npm run dev:docker`). Next 16 defaults to Turbopack, which never saw file edits made on Windows through the bind mount. webpack honours `WATCHPACK_POLLING`. Running `npm run dev` outside Docker still uses Turbopack. `node_modules` and `.next` live in anonymous Docker volumes, out of OneDrive.
- **Versions pinned exactly:** next 16.4.6, react 19.3.1, tailwindcss 4.3.5. TypeScript is **6.0.3**, not 7.x: TypeScript 7 is the new Go compiler, and Next's build-time type check relies on the JavaScript compiler API.
- **Styling:** Tailwind v4 with colour tokens as CSS variables (light and dark follow the OS setting), a serif face for judgment text, no component library (per ARCHITECTURE §2).

### D-040: How the golden set is built and scored, and what it can't tell us
- **Status:** Accepted (2026-11-25, milestone 6)
- **The set** (`backend/eval/golden.jsonl`, 67 questions):

  | Kind | Count | How it was made |
  |---|---|---|
  | Drafted from a judgment | 50 (9 Supreme Court, 41 High Court, 17 areas of law) | `python -m eval.draft` picks judgments round-robin by area (~17% SC, seed 7). From the facts and the ending, the LLM writes the situation as the affected person would type it: no names, Acts, section numbers, dates or hint of the result. 59 drafted, 6 marked unusable by the LLM (purely procedural), 3 dropped in review. |
  | Hand-written, answerable | 5 | Everyday questions (cheque bounce, dismissal without inquiry, retrenchment, maintenance, a wrong name on a school certificate), labelled the same pooled way as below. A sixth (a landlord lockout) is left out: no judgment in the corpus was labelled relevant, and a question with no labelled judgment would only count as a miss. |
  | Hand-written, unanswerable | 12 | Foreign law, things no Indian court decides (tax-slab arithmetic, visa rules), and very niche statutes. Each was run through retrieval and kept only if nothing relevant came back. |

- **"Also relevant" labels are pooled:** each drafted question is run through our own retrieval, and the LLM marks which of the other top-10 judgments decide the *same central issue* (told to be strict; an empty list is fine). Without this, finding a different but equally good precedent would count as a miss. 14 of the 50 drafted questions gained a second or third expected judgment; two labels were removed in review (similar facts, different issue).
- **Leak check:** any 5-word phrase copied from the judgment, or any digit, is flagged for review (`copied_phrase`).
- **Scoring is case level:** Recall@k is the share of expected judgments among the first k *unique judgments* (not chunks), before and after rerank. MRR uses the first expected judgment. `hit@10` asks only "is the source judgment in the top 10?". Results are split by court and by drafted vs. hand-written.
- **Each run is saved** as an `eval_runs` row with the full config snapshot (models, thresholds, retrieval settings, golden-file hash), so two runs can be compared and the difference explained.
- **Known biases, so the numbers aren't over-read:**
  1. **Drafted questions favour their source judgment.** The LLM saw that judgment's facts, so the topic words overlap even without copied phrases. Recall on drafted questions is an upper bound; the hand-written slice is the honest one, and it's still small.
  2. **Pooled labels are biased toward our retriever.** A relevant judgment our search never ranks in the top 10 can't be labelled, so recall@40 can't go above what the pool saw. Recall measures "did we find what we know is relevant", not "did we find everything relevant".
  3. **The judge may share a model family with the answerer** (both Gemini here), and LLM judges are lenient with their own style. Hence the CSV spot check (10% of judged pairs) to read by hand.
  4. **The unanswerable set is easy:** clearly foreign or non-legal questions. A harder test is a near miss (an Indian legal question on a point the corpus happens not to cover); see D-041.
  5. **64 questions is small:** one question is 2% of recall. Differences under ~3 points are noise.

### D-041: Confidence threshold lowered to 0.10; retrieval settings left as they were
- **Status:** Accepted (2026-11-25, milestone 6; changes `LOW_CONFIDENCE_THRESHOLD` 0.30 → 0.10)
- **Baseline** (run `bfd71003`, retrieval mode, 52 answerable + 12 unanswerable questions, basic plan), case level:

  | | recall@5 | recall@10 | recall@40 | MRR | hit@10 |
  |---|---|---|---|---|---|
  | before rerank (RRF order) | 0.705 | 0.840 | 0.965 | 0.620 | 0.820 |
  | after rerank | **0.881** | **0.965** | 0.965 | **0.836** | 0.940 |

  The reranker earns its 3.6 s: +0.21 MRR, and it lifts recall@10 to the recall@40 ceiling. Supreme Court questions (OCR text) scored recall@10 1.0 / MRR 0.93, High Court 0.96 / 0.83, so the OCR cleanup (milestone 2b) holds up.
- **Threshold sweep** (best rerank score; share of answerable questions answered, with the share of unanswerable ones declined in brackets):

  | threshold | 0.05 | **0.10** | 0.15 | 0.20 | 0.30 (old) | 0.40 | 0.50 |
  |---|---|---|---|---|---|---|---|
  | basic plans | 85% (100%) | **77% (100%)** | 75% | 73% | 69% (100%) | 64% | 54% |
  | 10 LLM + 54 basic plans | 87% (100%) | **81% (100%)** | 79% | 77% | 73% (100%) | 67% | 58% |

  Every unanswerable question scored **≤ 0.031**, so every threshold in the table declines all 12. At 0.30 the gate turned away about 3 in 10 answerable questions, and in almost all of them the right judgment *was* retrieved. 12 answerable questions scored under 0.10 (basic plans); in 10 of them every expected judgment was still in the top 10.
- **Why 0.10 and not lower:** the scores of answerable and unanswerable questions overlap at the bottom (an unanswerable 0.031, answerable ones at 0.031 and 0.035), and the unanswerable set is easy (D-040). 0.10 is ~3× the worst unanswerable score, keeps most of the gain, and leaves the second safety net in place: when the passages don't support an answer, the LLM says `answerable=false`, and the verifier drops anything it can't ground (D-036). Being too quick to decline is the cheaper mistake for a legal tool, but 0.30 declined far too often.
- **What the score is not:** MiniLM (trained on web search) scores a layperson's question against judgment prose low even when the match is right; a question at 0.000 had its source judgment ranked first. So the score is only a coarse "is anything close at all" check, not a measure of answer quality. A better reranker (milestone 7) would make the gate sharper.
- **Retrieval settings sweep** (same 64 questions, same cached plans; after rerank):

  | change | recall@10 | MRR | time for 64 |
  |---|---|---|---|
  | current (df share 0.03, 12 terms, RRF k 60, 40 candidates) | **0.946** | 0.814 | 257 s |
  | `KEYWORD_MAX_DF_SHARE` 0.01 / 0.05 / 0.10 | 0.869 / 0.936 / 0.917 | 0.788 / 0.825 / 0.799 | ~275 s |
  | `KEYWORD_MAX_TERMS` 6 / 20 | 0.859 / 0.926 | 0.797 / 0.804 | ~263 s |
  | `RRF_K` 20 | 0.946 | 0.814 | 266 s |
  | `RERANK_CANDIDATES` 25 / 60 | 0.897 / 0.933 | 0.785 / 0.827 | 158 s / 355 s |

  Nothing beats the current settings by more than the ~3-point noise of a 64-question set (D-040), so they stay. Cutting the rerank candidates to 25 would save 1.5 s a query but loses 5 points of recall: not worth it.
- **Not yet measured properly:** the LLM-plan configuration. The free tier's daily limit was hit, so only 10 of 64 questions got an LLM plan. Re-run `python -m eval.run --mode retrieval` once quota is back (or with a paid key) before reading anything into plan-vs-basic differences.
- **Update, 2026-11-26: measured with the LLM query plans** (the real configuration; quota was back). Retrieval run `149a2073` (67 questions) and full runs `13b6d7fa` + one for the remaining unanswerable questions:
  - **Retrieval:** recall@10 **0.933**, MRR **0.782** after rerank (basic plans: 0.965 / 0.836). The LLM plan helps the first stage (recall@10 before rerank 0.930 vs 0.840) but ranks a little worse after it. Part of the basic plan's lead is bias 1 of D-040: a drafted question shares topic words with its source judgment, which the basic plan searches with verbatim. The 5 hand-written questions: recall@10 1.00, MRR 0.69.
  - **The gate alone is weak with LLM plans.** The plan's legal-style rewrite ("freezing of a bank account, recovery of funds") is what the reranker scores, and it matches *some* judgment well even for a crypto-exchange question (best score 0.87 against an unrelated bank service case). At 0.10 the gate alone stops 8 of 12 unanswerable questions; no threshold that keeps most answerable ones stops more than 9.
  - **End to end it holds: all 12 unanswerable questions were declined** in full mode. The ones that passed the gate reached the LLM, which set `answerable=false` because the passages didn't address the situation (D-036 rule 7). So the gate is a cheap first filter (it saves the answer call for clearly empty searches), and the answer model's own check is the real second net. Threshold stays at **0.10**: raising it to 0.25 would stop one more unanswerable question at the gate but turn away ~4% of answerable ones that the LLM would have answered.
  - **Answers (full mode, 19 answerable questions):** 18 answered (the one miss, q029, is a retrieval failure: its judgment ranked 12th and the best match scored 0.02, so the gate stopped it). **0 of 87 shown sources failed the post-verify re-check** (NFR-2). The verifier removed 17 of 275 citations before display and corrected 29 paragraph numbers (D-037). The judge rated 225 claim–paragraph pairs: **73% supported, 93% supported or partial**, 7% unsupported. The 10% sample is in `data/eval/spotcheck_13b6d7fa.csv` for a human check. "Unsupported" here means the claim's wording goes beyond the quoted paragraph even though the quote is real, which is the gap D-036 warned about.

### D-042: Milestone 7 polish: real stage progress, errors the browser can read, follow-ups without the LLM, recent conversations; the reranker left alone
- **Status:** Accepted (2026-11-26, milestone 7)
- **Stage progress, streamed (`POST /query/stream`):** an answer takes ~18 s on the free tier (median, full eval), and over 80% of that is waiting for the LLM provider, which no code change here can remove. So instead of a spinner, the pipeline calls `on_stage(name, info)` as each stage *really* starts (understand, search, generate with "8 passages from 4 judgments", verify), and the endpoint sends one JSON object per line (NDJSON), ending with the same result object `/query` returns, or an `{"error": …}` line. Why NDJSON and not Server-Sent Events: the request is a POST with a JSON body, which the browser's `EventSource` can't send, and NDJSON is parsed by splitting on newlines. The pipeline runs in a thread and hands events over a `queue.Queue`, so the existing synchronous code is unchanged. `POST /query` stays for curl, scripts and tests. If the browser disconnects mid-answer, the answer is still saved and appears on refresh.
- **Errors the browser can read (`api/errors.py`):** before this, an unexpected exception became a bare 500 sent from *outside* the CORS layer, so the browser hid it and the web app could only say "can't reach the API", the wrong diagnosis. A small middleware registered *inside* CORS now returns a 503 "the database isn't reachable" when Postgres is down, and otherwise a JSON 500 with a short error ID that is also logged with the traceback. Planned errors (404, 422, the 503 "model busy") are unchanged.
- **Follow-ups when the LLM is unavailable:** history only reached query understanding through the LLM, so on the basic fallback "What if he remarried?" was searched on its own and found nothing useful. `basic_plan` now searches a short message (< 20 words) together with the previous question in the conversation. Longer messages are treated as new questions.
- **Recent conversations** are listed on the start screen from `localStorage` (ID, first question, date; at most 10). Not a server-side list: there are no user accounts, so listing "all conversations" would show everyone's on a shared deployment. A conversation that no longer exists is dropped from the list when opened.
- **Reranker speed: no change.** Measured on the 67 golden questions with identical candidates: 6 threads (current) 2.91 s median, 8 threads 2.77 s, 4 threads 3.06 s, identical rankings. int8 dynamic quantization needs PyTorch's deprecated `torch.ao.quantization` API (or the new `torchao` dependency), and the rerank stage is ~2.4 s of an ~18 s answer, so even a 2× speed-up saves ~1 s. Not worth a deprecated API or a new dependency in a beginner-friendly codebase. The real latency levers are a paid LLM tier and the progress display above.
- **Not done (left for later):** scaling the corpus to ~5,000 judgments (~10 hours of CPU embedding, D-029), and a sharper confidence gate (D-041 shows the answer model's own check does the real work with LLM plans).
