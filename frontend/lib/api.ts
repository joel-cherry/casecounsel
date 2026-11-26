// Small fetch helpers for the FastAPI backend. Every function throws ApiError on a non-2xx reply.

import type {
  ConversationMessage,
  DocumentDetail,
  DocumentList,
  EvalRunDetail,
  EvalRunSummary,
  Facets,
  Filters,
  Job,
  QueryResponse,
} from "./types";

export const API_URL = process.env.NEXT_PUBLIC_API_URL ?? "http://localhost:8000";

export class ApiError extends Error {
  constructor(
    public status: number,
    message: string,
  ) {
    super(message);
  }
}

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  return (await send(path, init)).json() as Promise<T>;
}

// fetch, turning "can't connect" and non-2xx replies into ApiError with a readable message.
async function send(path: string, init?: RequestInit): Promise<Response> {
  let response: Response;
  try {
    response = await fetch(`${API_URL}${path}`, init);
  } catch {
    throw new ApiError(0, `Can't reach the CaseCounsel API at ${API_URL}. Is it running (docker compose up)?`);
  }
  if (!response.ok) {
    let detail = response.statusText;
    try {
      const body = await response.json();
      // FastAPI puts the reason in "detail": a string, or a list of validation errors.
      detail = typeof body.detail === "string" ? body.detail : body.detail?.[0]?.msg ?? detail;
    } catch {
      /* not JSON: keep the status text */
    }
    throw new ApiError(response.status, detail);
  }
  return response;
}

// ---------------------------------------------------------------- chat

// Progress reported by POST /query/stream as each pipeline stage starts.
export type Stage = {
  stage: "understand" | "search" | "generate" | "verify";
  searching_for?: string;
  passages?: number;
  judgments?: number;
};

// Ask a question. The server streams one JSON object per line: stages, then {result} or {error}.
export async function askQuestion(
  question: string,
  conversationId: string | null,
  filters: Filters,
  onStage?: (stage: Stage) => void,
): Promise<QueryResponse> {
  const response = await send("/query/stream", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ question, conversation_id: conversationId, filters }),
  });
  const reader = response.body!.pipeThrough(new TextDecoderStream()).getReader();
  let buffer = "";
  try {
    for (;;) {
      const { value, done } = await reader.read();
      if (done) break;
      buffer += value;
      const lines = buffer.split("\n");
      buffer = lines.pop() ?? ""; // a line may arrive in pieces: keep the unfinished end for next time
      for (const line of lines.filter((l) => l.trim())) {
        const event = JSON.parse(line);
        if (event.result) return event.result as QueryResponse;
        if (event.error) throw new ApiError(event.error.status, event.error.detail);
        onStage?.(event as Stage);
      }
    }
  } catch (e) {
    if (e instanceof ApiError) throw e;
    throw new ApiError(0, "The connection to the API was lost before the answer arrived. Please try again.");
  }
  throw new ApiError(0, "The API stopped before sending an answer. Please try again.");
}

export function getConversation(id: string) {
  return request<{ id: string; messages: ConversationMessage[] }>(`/conversations/${id}`);
}

// ---------------------------------------------------------------- judgments

export function getFacets() {
  return request<Facets>("/documents/facets");
}

export function getDocument(id: string | number) {
  return request<DocumentDetail>(`/documents/${id}`);
}

export function listDocuments(params: { q?: string; source?: string; page?: number; page_size?: number }) {
  const query = new URLSearchParams();
  for (const [key, value] of Object.entries(params)) {
    if (value !== undefined && value !== "") query.set(key, String(value));
  }
  return request<DocumentList>(`/documents?${query}`);
}

// ---------------------------------------------------------------- admin (need the admin token)

const adminHeaders = (token: string) => ({ "X-Admin-Token": token });

export function listJobs(token: string) {
  return request<Job[]>("/ingest", { headers: adminHeaders(token) });
}

export function getJob(token: string, id: string) {
  return request<Job>(`/ingest/${id}`, { headers: adminHeaders(token) });
}

export function uploadFiles(token: string, files: File[], useLlm: boolean) {
  const form = new FormData();
  files.forEach((file) => form.append("files", file));
  form.append("use_llm", String(useLlm));
  // No Content-Type header: the browser sets the multipart boundary itself.
  return request<Job>("/ingest", { method: "POST", headers: adminHeaders(token), body: form });
}

export function deleteDocument(token: string, id: number) {
  return request<{ deleted: number; title: string | null }>(`/documents/${id}`, {
    method: "DELETE",
    headers: adminHeaders(token),
  });
}

export function startEval(token: string, mode: "retrieval" | "full", limit: number | null) {
  return request<{ eval_run_id: string; status: string; questions: number }>("/eval/run", {
    method: "POST",
    headers: { ...adminHeaders(token), "Content-Type": "application/json" },
    body: JSON.stringify({ mode, limit }),
  });
}

export function listEvalRuns(token: string) {
  return request<EvalRunSummary[]>("/eval/runs", { headers: adminHeaders(token) });
}

export function getEvalRun(token: string, id: string) {
  return request<EvalRunDetail>(`/eval/runs/${id}`, { headers: adminHeaders(token) });
}
