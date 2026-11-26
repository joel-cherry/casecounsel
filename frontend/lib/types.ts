// Shapes of the JSON the FastAPI backend returns (docs/ARCHITECTURE.md §7).

export type Filters = {
  courts: string[];
  year_from: number | null;
  year_to: number | null;
  areas: string[];
};

export const EMPTY_FILTERS: Filters = { courts: [], year_from: null, year_to: null, areas: [] };

// One sentence of the answer, with the numbers of the sources that support it.
export type Claim = { text: string; citations: number[]; general_guidance?: boolean };

export type Precedent = {
  document_id: number;
  title: string;
  citation: string | null;
  court: string | null;
  year: number | null;
  outcome: string | null;
  how_decided: Claim[];
  why_relevant: Claim[];
  url: string;
};

export type Answer = {
  issues: Claim[];
  precedents: Precedent[];
  analysis: Claim[];
  next_steps: Claim[];
};

export type Source = {
  n: number;
  document_id: number;
  title: string;
  court: string | null;
  year: number | null;
  para_label: string | null; // number printed in the judgment, if any
  para_seq: number; // our paragraph order; the case viewer anchor is #para-{seq}
  section: string;
  quote: string;
  url: string;
};

export type RelatedCase = {
  document_id: number;
  title: string;
  court: string | null;
  year: number | null;
  score: number | null;
  url: string;
};

export type QueryPlan = {
  standalone_question: string;
  legal_issues: string[];
  relevant_acts: string[];
  area_of_law: string[];
};

export type Status = "answered" | "low_confidence" | "declined";

// What POST /query returns. Saved replies (GET /conversations) have the same core fields.
export type QueryResponse = {
  conversation_id?: string;
  message_id?: string;
  status: Status;
  message: string | null;
  answer: Answer | null;
  sources: Source[];
  possibly_related: RelatedCase[];
  query_plan?: QueryPlan;
  suggested_filters?: Partial<Filters>;
  disclaimer: string;
  timing_ms?: Record<string, number>;
};

export type ConversationMessage = {
  id: string;
  role: "user" | "assistant";
  content: { text?: string } & Partial<QueryResponse>;
  created_at: string;
};

export type Facet = { name: string; count: number };
export type Facets = { total: number; courts: Facet[]; areas: Facet[]; year_min: number | null; year_max: number | null };

export type DocumentSummary = {
  id: number;
  doc_key: string;
  title: string | null;
  court: string | null;
  year: number | null;
  decision_date: string | null;
  citation: string | null;
  case_type: string | null;
  outcome: string | null;
  area_of_law: string[];
  source: string;
  ocr_pages: number;
  created_at: string;
};

export type Paragraph = {
  seq: number;
  label: string | null;
  section_type: string;
  page: number | null;
  text: string;
  noise: string | null;
};

export type DocumentDetail = DocumentSummary & {
  citations: string[];
  judges: string[];
  parties: Record<string, unknown> | null;
  acts_referenced: string[];
  cases_cited: string[];
  reportable: boolean | null;
  page_count: number | null;
  source_file: string;
  metadata_source: Record<string, string> | null;
  paragraphs: Paragraph[];
};

export type DocumentList = { total: number; page: number; page_size: number; items: DocumentSummary[] };

export type JobFile = {
  name: string;
  status: "queued" | "running" | "done" | "skipped" | "failed";
  message: string | null;
  document_id?: number;
  title?: string;
  court?: string;
  pages?: number | null;
  ocr_pages?: number;
  paragraphs?: number;
  chunks?: number;
  noise_chunks?: number;
  size_kb?: number;
};

export type Job = {
  id: string;
  status: "queued" | "running" | "done" | "failed";
  files: JobFile[];
  created_at: string;
  updated_at: string;
};

export type EvalHeadline = {
  "recall@10"?: number | null;
  mrr?: number | null;
  answer_rate?: number | null;
  fallback_accuracy?: number | null;
  supported_rate?: number | null;
  hallucinated?: number | null;
  p95_ms?: number | null;
};

export type EvalRunSummary = {
  id: string;
  status: "running" | "done" | "failed";
  mode: "retrieval" | "full" | null;
  plan: "llm" | "basic" | null;
  questions: number | null;
  done: number;
  created_at: string;
  finished_at: string | null;
  error: string | null;
  headline: EvalHeadline;
};

type Scores = Record<string, number | null>;
type RetrievalBlock = { n: number; before_rerank: Scores; after_rerank: Scores };

export type EvalMetrics = {
  questions: number;
  errors: number;
  retrieval: RetrievalBlock;
  slices: Record<string, RetrievalBlock>;
  gate: {
    status_counts: Record<string, number>;
    answer_rate_answerable: number | null;
    fallback_accuracy: number | null;
    unanswerable_questions: number;
  };
  latency_ms: Record<string, { p50: number | null; p95: number | null }>;
  threshold_sweep: { threshold: number; kept: number | null; caught: number | null }[];
  citations?: {
    pre_verify_total: number;
    pre_verify_removed: number;
    paragraph_numbers_corrected: number;
    sources_shown: number;
    post_verify_hallucinated: number;
  };
  faithfulness?: {
    pairs: number;
    supported?: number;
    partial?: number;
    unsupported?: number;
    supported_rate?: number;
    supported_or_partial_rate?: number;
    judge_errors?: number;
  };
  spotcheck_csv?: string | null;
};

export type EvalQuestionResult = {
  id: string;
  question: string;
  status?: string;
  error?: string;
  expect_answerable?: boolean;
  best_score?: number;
  after_rerank?: Scores;
  judged?: number;
};

export type EvalRunDetail = EvalRunSummary & {
  config: Record<string, unknown> | null;
  metrics: EvalMetrics | null;
  per_question: EvalQuestionResult[];
};
