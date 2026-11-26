# CaseCounsel — Product Requirements Document

| | |
|---|---|
| **Status** | Approved v1.0 (2026-11-23) |
| **Last updated** | 2026-11-23 |
| **Companion docs** | [ARCHITECTURE.md](ARCHITECTURE.md), [DECISIONS.md](DECISIONS.md) |

---

## 1. Problem

Finding relevant precedent in Indian case law is hard:

- **Keyword search misses cases with similar facts but different wording.** A tenant who searches "landlord cut off my water" won't find a judgment that talks about "withholding of essential amenities under Section 6 of the Rent Control Act".
- **Judgments are long** (often 20–100+ pages). Even when the right case turns up, finding the paragraph that matters takes time.
- **Laypeople don't know the legal vocabulary.** Without it they can't search well.

## 2. Goal

A user describes their situation in plain English. CaseCounsel:

1. identifies the likely legal issues,
2. finds the most relevant past judgments in its corpus,
3. explains how and why courts ruled in those cases,
4. suggests practical next steps,
5. backs **every case-law claim** with a clickable citation to a specific case and paragraph.

The guiding principle is: **a missing answer is acceptable, but a made-up citation never is.**

## 3. Scope (v1)

| In scope | Out of scope (non-goals) |
|---|---|
| Indian case law: High Courts (modern, mostly 2015+) and Supreme Court (reported judgments, mostly 1950–1996, OCR-cleaned) | Other jurisdictions |
| A filtered subset of the [Indian Court Decisions](https://huggingface.co/datasets/overthelex/indian-court-decisions) dataset (CC BY 4.0), across **all areas of law**: 500 judgments to start (~400 HC + ~100 SC), scaling to ~5,000 once the pipeline is proven | Ingesting the full 14.6M-row dataset |
| Admin uploads of extra judgments (PDF, including scanned via OCR, or TXT) | Crawling or scraping court websites |
| English only | Multi-language support (the dataset's non-English rows are filtered out) |
| Research guidance with citations | Drafting petitions or other legal documents |
| Qualitative explanation of how similar cases went | Predicting outcomes as a percentage |
| Runs locally with Docker Compose | Cloud deployment, user accounts, payments |

## 4. Target users

| Persona | Need | What they care about most |
|---|---|---|
| **Law student** | Find precedents for assignments and moots | Accurate citations, ability to read the source paragraph |
| **Junior lawyer** | Quick first-pass research before a deep dive | Speed, relevance, filters (court/year/area) |
| **Layperson** | Understand where they stand | Plain language, practical next steps, clear limits of the tool |
| **Admin** (the developer, for v1) | Add judgments, check indexing, measure quality | Simple upload, visible job status, an eval report |

Because laypeople may rely on the output, the product must be **conservative**. It should say "I couldn't find strong precedent" rather than stretch weak matches, and every answer carries a disclaimer.

## 5. User stories and acceptance criteria

### US-1: Ask about my situation
> As a user, I describe my situation and get the likely legal issues, the 3–5 most relevant precedents, how and why they were decided, practical next steps, and clickable citations.

- [ ] The answer has these sections: **Issues**, **Relevant precedents** (3–5 when available), **Analysis**, **Next steps**, **Sources**.
- [ ] Every sentence about what a court held or said has at least one citation in the form *Case Title, ¶N*.
- [ ] Clicking a citation opens the case viewer, scrolled to that paragraph with it highlighted.
- [ ] Next steps that are general advice (e.g. "keep copies of your rent receipts") are visibly labelled *general guidance, not from case law*.
- [ ] Every answer ends with the disclaimer (see §8).

### US-2: Filter results
> As a user, I can filter by court, year range, and area of law.

- [ ] Filters in the sidebar: court (multi-select), year from/to, area of law (multi-select).
- [ ] Results only come from documents that match the filters.
- [ ] If the filters exclude everything relevant, the user gets the low-confidence message with a hint to widen the filters.

### US-3: Read the source
> As a user, I can open any cited case and see the exact highlighted paragraph.

- [ ] `/case/{id}` shows metadata (title, citation, court, bench, date, outcome, acts referenced) and the full judgment split into numbered paragraphs.
- [ ] Paragraph numbers match the judgment's printed numbers where it has them.
- [ ] The URL `/case/{id}#para-{n}` scrolls to and highlights paragraph *n*.

### US-4: Ask follow-up questions
> As a user, I can ask follow-up questions in the same conversation.

- [ ] Follow-ups like "what if I had a written agreement?" are understood in the context of earlier turns.
- [ ] Each follow-up runs fresh retrieval, and its citations follow the same rules as the first answer.
- [ ] Conversation history survives a page refresh (stored server-side).

### US-5: Admin uploads judgments
> As an admin, I can upload new judgments and they get indexed automatically.

- [ ] `/admin` accepts one or more PDF/TXT files.
- [ ] Each upload creates an ingestion job with visible status: queued → running → done/failed, with per-file errors.
- [ ] Uploading the same file twice does not create duplicates.
- [ ] Newly indexed documents are searchable as soon as their job finishes.
- [ ] The CLI `python -m ingest data/raw/` does the same thing for a folder (PDF, TXT, or a Parquet/JSONL subset exported from the dataset).
- [ ] The CLI `python -m ingest.select_hf …` builds a filtered subset of the Hugging Face dataset (by court, year, minimum length, outcome, and topic keywords) and saves it to `data/raw/`.

### US-6: Admin measures quality
> As an admin, I can run the evaluation set and see metrics.

- [ ] `/admin` has a "Run eval" button, and `python -m eval.run` prints a metrics table.
- [ ] The report shows Recall@k, MRR, citation faithfulness, hallucinated-citation count, low-confidence rate, and latency p50/p95.

## 6. Functional requirements

### Ingestion
- **FR-0** Import from the Hugging Face dataset. Stream the Parquet files without downloading the whole dataset. Keep only rows that are English, substantive (≥ ~10k characters by default), have a real outcome (not withdrawn/transferred/closed), and match the chosen courts, years, and topics. Remove exact duplicate texts (linked cases often share one judgment).
- **FR-1** Extract text from uploaded text-based PDFs. When a page has no usable text layer, fall back to OCR for that page.
- **FR-2** Ingest plain `.txt` judgments.
- **FR-3** Clean the text: remove inline page headers and footers (e.g. "Page No.# 2/10", "- 13 - CRL.A No. 354 of 2017"), "Digitally signed by … Location: …" blocks, and upload/transmission trailers. Fix hyphenation.
- **FR-3b** Supreme Court OCR rows: keep only English rows (`cnr` ends `_EN`). Trim the fragments of neighbouring cases at the start and end. Remove "S.C.R. SUPREME COURT REPORTS 747" running heads and margin letters, but record page numbers. Separate the reporter's headnote from the judgment. Derive the SCR citation from the `cnr`. Extract title, date, and bench from the case heading (LLM fallback). Drop rows whose OCR quality score is below a threshold.
- **FR-4** Split each judgment into paragraphs. The dataset text has **no line breaks**, so detect inline printed paragraph numbers ("… disposed of. 12. All the writ …") and accept only a sequential run (1, 2, 3, …). Where there's no numbering, split into passages of a few sentences and label them by position.
- **FR-5** Metadata: take title, judges, decision date, outcome, and case type from the dataset columns. Derive the court name from the case's CNR identifier and the parties from the title ("X Vs Y"). Extract acts/sections referenced and cases cited with rules. Classify area of law with rules, plus an LLM fallback for cases the rules can't place.
- **FR-6** Chunk in a structure-aware way: label paragraphs as *facts / issues / arguments / reasoning / holding / other* when detectable, and chunk within those sections without splitting a paragraph across chunks.
- **FR-7** Embed chunks and store everything in PostgreSQL. Ingestion must be idempotent, keyed by file content hash.

### Retrieval
- **FR-8** Understand the query: turn the user's story (plus conversation history) into structured legal issues, key facts, relevant acts, area of law, and search queries.
- **FR-9** Hybrid retrieval: run vector similarity and full-text keyword search, then merge them with Reciprocal Rank Fusion.
- **FR-10** Apply the user's metadata filters during retrieval, not after.
- **FR-11** Rerank with a cross-encoder and limit chunks per case so one judgment doesn't crowd out the others.

### Generation and safety
- **FR-12** Answers are generated **only** from retrieved passages. The model must not use outside knowledge of case law.
- **FR-13** Run citation verification on every answer. Each citation must point to a passage that was actually retrieved, the right paragraph, and a quote that really appears there. Drop any claim that loses all its citations. Drop any mention of a case name or law-report citation that doesn't appear in the retrieved text.
- **FR-14** Low-confidence fallback: if retrieval scores are below a calibrated threshold, or verification leaves no supported precedent, reply *"I couldn't find strong precedent for this in the cases I have"* and give suggestions instead of guessing.
- **FR-15** The server, not the LLM, appends the disclaimer to every answer.
- **FR-16** Log every query: the rewritten query, retrieved and reranked chunk IDs with scores, cited chunk IDs, dropped claims, models used, and per-stage latency.

### Browsing
- **FR-17** List and filter documents by court, year range, and area of law.
- **FR-18** Show a full case with paragraph anchors.

## 7. Non-functional requirements

| ID | Requirement | Target |
|---|---|---|
| NFR-1 | End-to-end answer latency, measured at the API | **p95 < 10 s** |
| NFR-2 | Hallucinated citations on the eval set | **0** (hard requirement, blocks release) |
| NFR-3 | Local deployment | `docker compose up` brings up db, api, frontend |
| NFR-4 | Configuration | Every model and provider set via `.env`; no keys in code or git |
| NFR-5 | Code style | Beginner-friendly: plain functions and modules, type hints, short files, docstrings on every module |
| NFR-6 | Corpus scale | Comfortable at 500 docs (~25–50k chunks); designed to reach ~10k docs without a redesign |
| NFR-7 | Auditability | Any past answer can be traced back to the exact chunks the LLM saw |
| NFR-8 | Data attribution | The README and UI footer credit the dataset as CC BY 4.0 requires: *Indian Court Decisions (Dattam Labs / AWS Open Data, via `overthelex` on Hugging Face), CC BY 4.0* |

## 8. Guardrails and disclaimer

The fixed disclaimer, appended by the server to every answer:

> *CaseCounsel provides general legal information drawn from past judgments. It is not legal advice and is not a substitute for consulting a licensed advocate. Laws change and every case turns on its own facts. Please verify citations and seek professional advice before acting.*

Other guardrails:
- The system prompt forbids citing anything not in the provided passages.
- Case titles and citations shown in the UI come from the **database**, never from LLM text.
- The UI never presents a percentage chance of winning (this is a non-goal).
- When a question is outside the corpus (e.g. foreign law, or an area with no documents), the low-confidence path applies.

## 9. Success metrics

| Metric | Definition | Target |
|---|---|---|
| Retrieval Recall@10 | Share of expected relevant cases found in the top 10 retrieved cases, averaged over the golden set | **≥ 0.80** |
| MRR | Mean reciprocal rank of the first relevant case | Track it (no target for v1) |
| Citation faithfulness | Share of cited claims that an LLM judge rates as supported by the cited paragraph, plus manual spot checks | **≥ 95%** |
| Hallucinated citation rate | Citations in the *final* answer that don't map to a retrieved paragraph, or case names not found in the retrieved text | **0** |
| Usefulness | Informal user rating, 1–5 | **≥ 4.0** |
| Latency | p95 end-to-end | **< 10 s** |

**Golden set:** 30–50 hand-labelled questions, including ~5 "no good precedent in corpus" questions to test the fallback.

## 10. Assumptions

- The corpus is a subset of a CC BY 4.0 dataset built from eCourts and Supreme Court sources. The dataset card doesn't state any extra upstream terms.
- From sampling (details in ARCHITECTURE §1.1): about half of substantive High Court judgments have detectable paragraph numbering. The rest get position-based passage numbers.
- Supreme Court texts are OCR of printed *Supreme Court Reports* (SCR). They will contain some unavoidable noise (stray margin notes, misread words). The SCR citation (e.g. `[1974] 3 SCR 397`) and page numbers can be recovered, so SC citations show the report page. Their reporter's headnote is labelled as such and never presented as the court's words.
- Most SC judgments in the corpus pre-date major amendments and the 2024 criminal codes. Answers show each precedent's year prominently, and the analysis notes when the law may have changed since.
- Judgment headers list parties' names and addresses. These are public records, but the header section isn't indexed for search (it adds noise and personal data to retrieval). It is still shown in the case viewer.
- The system runs on a single developer machine. No authentication beyond a simple admin token is needed in v1.
- Criminal law statutes changed on 1 July 2024 (IPC → BNS, CrPC → BNSS, Evidence Act → BSA). Most precedent cites the old codes. v1 handles this in query understanding (it looks for both old and new section names); a full mapping table is a later improvement.

## 11. Open questions

These are tracked here and resolved in [DECISIONS.md](DECISIONS.md) once answered:

All resolved on 2026-11-23:

| Question | Answer | Decision |
|---|---|---|
| Corpus source | Hugging Face `overthelex/indian-court-decisions` | D-012 |
| Supreme Court coverage | Include the dataset's English SC rows, with dedicated OCR cleanup | D-013, D-017 |
| Topic focus | Broad: all areas of law | D-018 |
| Hardware | Laptop, no GPU, 16 GB RAM → `bge-base-en-v1.5` + `ms-marco-MiniLM-L-6-v2` reranker, ~400-token chunks | D-004, D-032 |
| LLM | Gemini by default (your key, 2026-11-24); Claude still selectable with `LLM_PROVIDER` | D-033 (supersedes D-011) |
| Users/auth | Single-user local app with an admin token *(default; not explicitly answered)* | — |

**Consequence of going broad:** with 500 documents across all of law, expect more "couldn't find strong precedent" replies. That is correct behaviour, not a bug. Scaling the corpus to ~5,000 (milestone 7, ~1 hour of CPU indexing) is the main lever.

## 12. Milestones

| # | Milestone | Done when |
|---|---|---|
| 1 | Setup | `docker compose up` gives a Postgres with pgvector and a FastAPI `/health` that reports a DB connection |
| 2 | Ingestion | `python -m ingest.select_hf` writes a ~400 HC + ~100 SC subset to `data/raw/`; `python -m ingest data/raw/` loads documents, paragraphs, metadata, chunks, and embeddings; re-running it is a no-op. Done in two steps: **2a** High Courts end to end, then **2b** Supreme Court OCR cleanup |
| 3 | Retrieval | `python -m retrieval "<question>"` prints the top reranked chunks with scores |
| 4 | Generation | `POST /query` returns a structured, verified answer with citations and a disclaimer |
| 5 | Frontend | Chat UI, filters, case viewer with highlighting, admin upload |
| 6 | Evaluation | Golden set format, `python -m eval.run`, metrics table, `/eval/run` |
| 7 | Polish | Conversation memory, error handling, README with demo steps, latency tuning |

Each milestone ends with a summary, run/test instructions, and a pause for review.
