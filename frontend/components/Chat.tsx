"use client";

import { useRouter, useSearchParams } from "next/navigation";
import { useCallback, useEffect, useRef, useState } from "react";

import { AnswerCard } from "@/components/AnswerCard";
import { countActive, FilterSidebar } from "@/components/FilterSidebar";
import { ApiError, askQuestion, getConversation, getFacets, type Stage } from "@/lib/api";
import { clearRecent, forgetConversation, loadRecent, rememberConversation, type RecentConversation } from "@/lib/recent";
import { EMPTY_FILTERS, type Facets, type Filters, type QueryResponse } from "@/lib/types";

type Turn = {
  key: string;
  question: string;
  filtersWereOn: boolean;
  response?: QueryResponse; // set when answered
  error?: string; // set when the request failed
  pending?: boolean;
  stage?: Stage; // the pipeline stage now running, while pending
};

const EXAMPLES = [
  "My landlord changed the locks and threw my things out while I was away. I had been paying rent. What can I do?",
  "My cheque bounced and the payee has filed a criminal case against me.",
  "I was dismissed from government service without any departmental inquiry.",
  "My employer terminated me without notice pay or retrenchment compensation.",
];
const FILTERS_KEY = "casecounsel.filters";

export function Chat() {
  const router = useRouter();
  const params = useSearchParams();
  const conversationId = params.get("c"); // kept in the URL so a refresh doesn't lose the thread

  const [turns, setTurns] = useState<Turn[]>([]);
  const [draft, setDraft] = useState("");
  const [filters, setFilters] = useState<Filters>(EMPTY_FILTERS);
  const [facets, setFacets] = useState<Facets | null>(null);
  const [showFilters, setShowFilters] = useState(false); // small screens only
  const [loadError, setLoadError] = useState<string | null>(null);
  const loadedConversation = useRef<string | null>(null);

  const busy = turns.some((t) => t.pending);

  // Filter options, and the filters chosen last time (remembered in this browser only).
  useEffect(() => {
    getFacets().then(setFacets).catch((e: ApiError) => setLoadError(e.message));
    try {
      const saved = localStorage.getItem(FILTERS_KEY);
      if (saved) setFilters({ ...EMPTY_FILTERS, ...JSON.parse(saved) });
    } catch {
      /* storage unavailable: start with no filters */
    }
  }, []);

  const changeFilters = (next: Filters) => {
    setFilters(next);
    try {
      localStorage.setItem(FILTERS_KEY, JSON.stringify(next));
    } catch {
      /* not essential */
    }
  };

  // Opening a link with ?c=<id> (or refreshing) loads that conversation from the server.
  useEffect(() => {
    if (!conversationId || loadedConversation.current === conversationId) return;
    loadedConversation.current = conversationId;
    getConversation(conversationId)
      .then((conv) => {
        const rebuilt: Turn[] = [];
        for (const m of conv.messages) {
          if (m.role === "user") rebuilt.push({ key: m.id, question: m.content.text ?? "", filtersWereOn: false });
          else if (rebuilt.length) rebuilt[rebuilt.length - 1].response = m.content as QueryResponse;
        }
        setTurns(rebuilt);
      })
      .catch((e: ApiError) => {
        if (e.status === 404) forgetConversation(conversationId);
        setLoadError(e.status === 404 ? "That conversation no longer exists. Starting a new one." : e.message);
        router.replace("/");
      });
  }, [conversationId, router]);

  // When a question is added (or a saved thread loads), scroll to the start of the newest question,
  // so a long answer is read from the top.
  const lastKey = turns.at(-1)?.key;
  useEffect(() => {
    if (lastKey) document.getElementById(`turn-${lastKey}`)?.scrollIntoView({ behavior: "smooth", block: "start" });
  }, [lastKey]);

  const ask = useCallback(
    async (question: string) => {
      const q = question.trim();
      if (q.length < 3 || busy) return;
      const key = crypto.randomUUID();
      const filtersWereOn = countActive(filters) > 0;
      setTurns((ts) => [...ts, { key, question: q, filtersWereOn, pending: true }]);
      setDraft("");
      setLoadError(null);
      try {
        const onStage = (stage: Stage) => setTurns((ts) => ts.map((t) => (t.key === key ? { ...t, stage } : t)));
        const response = await askQuestion(q, conversationId, filters, onStage);
        setTurns((ts) => ts.map((t) => (t.key === key ? { ...t, pending: false, response } : t)));
        if (response.conversation_id) rememberConversation(response.conversation_id, q);
        if (response.conversation_id && response.conversation_id !== conversationId) {
          loadedConversation.current = response.conversation_id; // already on screen; don't reload it
          router.replace(`/?c=${response.conversation_id}`, { scroll: false });
        }
      } catch (e) {
        const message = e instanceof ApiError ? e.message : "Something went wrong.";
        setTurns((ts) => ts.map((t) => (t.key === key ? { ...t, pending: false, error: message } : t)));
      }
    },
    [busy, conversationId, filters, router],
  );

  const retry = (turn: Turn) => {
    setTurns((ts) => ts.filter((t) => t.key !== turn.key));
    void ask(turn.question);
  };

  const newConversation = () => {
    loadedConversation.current = null;
    setTurns([]);
    setLoadError(null);
    router.replace("/");
  };

  const applySuggested = (s: Partial<Filters>) =>
    changeFilters({
      ...filters,
      courts: s.courts?.length ? s.courts : filters.courts,
      year_from: s.year_from ?? filters.year_from,
      year_to: s.year_to ?? filters.year_to,
    });

  const active = countActive(filters);

  return (
    <div className="mx-auto grid max-w-7xl gap-6 px-4 lg:grid-cols-[17rem_1fr]">
      {/* Filters: a sidebar on wide screens (a toggled panel on small ones, below). */}
      <aside className="hidden pt-4 lg:block">
        <div className="sticky top-20 max-h-[calc(100vh-6rem)] overflow-y-auto rounded-xl border border-line bg-surface p-4">
          <FilterSidebar facets={facets} filters={filters} onChange={changeFilters} />
        </div>
      </aside>

      <main className="flex min-h-[calc(100vh-3.5rem)] min-w-0 flex-col">
        <div className="flex items-center gap-2 pt-4">
          <button
            onClick={() => setShowFilters((v) => !v)}
            aria-expanded={showFilters}
            className="rounded-md border border-line bg-surface px-3 py-1.5 text-sm lg:hidden"
          >
            {showFilters ? "Hide filters" : "Filters"}
            {active > 0 && ` (${active})`}
          </button>
          {turns.length > 0 && (
            <button
              onClick={newConversation}
              disabled={busy}
              className="ml-auto rounded-md border border-line bg-surface px-3 py-1.5 text-sm hover:bg-subtle disabled:opacity-50"
            >
              New conversation
            </button>
          )}
        </div>

        {showFilters && (
          <div className="mt-3 rounded-xl border border-line bg-surface p-4 lg:hidden">
            <FilterSidebar facets={facets} filters={filters} onChange={changeFilters} />
            <button
              onClick={() => setShowFilters(false)}
              className="mt-4 w-full rounded-md bg-accent px-3 py-2 text-sm font-medium text-accent-ink"
            >
              Done
            </button>
          </div>
        )}

        <div className="mx-auto w-full max-w-3xl flex-1 space-y-6 py-6">
          {loadError && <p className="rounded-lg bg-bad-soft px-4 py-3 text-sm text-bad-ink">{loadError}</p>}

          {turns.length === 0 && !conversationId && (
            <Welcome onPick={(q) => void ask(q)} onOpen={(id) => router.push(`/?c=${id}`)} />
          )}

          {turns.map((turn) => (
            <div key={turn.key} id={`turn-${turn.key}`} className="scroll-mt-20 space-y-3">
              <div className="ml-auto w-fit max-w-[85%] whitespace-pre-wrap rounded-2xl rounded-br-sm bg-accent px-4 py-2.5 text-accent-ink">
                {turn.question}
              </div>
              {turn.pending && <Waiting stage={turn.stage} />}
              {turn.error && (
                <div className="flex flex-wrap items-center gap-3 rounded-xl border border-line bg-bad-soft px-4 py-3 text-sm text-bad-ink">
                  <span className="flex-1">{turn.error}</span>
                  <button
                    onClick={() => retry(turn)}
                    disabled={busy}
                    className="rounded-md bg-surface px-3 py-1 font-medium text-ink disabled:opacity-50"
                  >
                    Try again
                  </button>
                </div>
              )}
              {turn.response && (
                <AnswerCard response={turn.response} filtersWereOn={turn.filtersWereOn} onApplyFilters={applySuggested} />
              )}
            </div>
          ))}
        </div>

        <Composer
          value={draft}
          onChange={setDraft}
          onSend={() => void ask(draft)}
          busy={busy}
          followUp={turns.length > 0}
          activeFilters={active}
        />
      </main>
    </div>
  );
}

function Welcome({ onPick, onOpen }: { onPick: (q: string) => void; onOpen: (id: string) => void }) {
  const [recent, setRecent] = useState<RecentConversation[]>([]);
  useEffect(() => setRecent(loadRecent()), []); // localStorage exists only in the browser, after the first render
  return (
    <div className="space-y-6 pt-6 sm:pt-12">
      <div className="space-y-2">
        <h1 className="text-2xl font-semibold tracking-tight sm:text-3xl">Describe your situation in plain words.</h1>
        <p className="max-w-2xl leading-relaxed text-muted">
          CaseCounsel finds Indian court judgments that dealt with something similar and explains how they were
          decided. Every statement about a case links to the exact paragraph it comes from.
        </p>
      </div>
      <div className="grid gap-2 sm:grid-cols-2">
        {EXAMPLES.map((q) => (
          <button
            key={q}
            onClick={() => onPick(q)}
            className="rounded-xl border border-line bg-surface p-3 text-left text-sm leading-snug hover:border-accent"
          >
            {q}
          </button>
        ))}
      </div>
      {recent.length > 0 && (
        <div className="space-y-2">
          <div className="flex items-baseline justify-between">
            <h2 className="text-xs font-semibold uppercase tracking-wider text-muted">Recent conversations</h2>
            <button
              onClick={() => {
                clearRecent();
                setRecent([]);
              }}
              className="text-xs text-muted hover:text-ink"
            >
              Clear list
            </button>
          </div>
          <ul className="divide-y divide-line rounded-xl border border-line bg-surface">
            {recent.map((c) => (
              <li key={c.id}>
                <button
                  onClick={() => onOpen(c.id)}
                  className="flex w-full items-baseline gap-3 px-3 py-2 text-left text-sm hover:bg-subtle"
                >
                  <span className="min-w-0 flex-1 truncate">{c.title}</span>
                  <span className="shrink-0 text-xs text-muted">{new Date(c.at).toLocaleDateString()}</span>
                </button>
              </li>
            ))}
          </ul>
          <p className="text-xs text-muted">Kept in this browser only. Clearing the list doesn’t delete the conversations.</p>
        </div>
      )}
    </div>
  );
}

// No token streaming: the answer is checked as a whole before it's shown (ARCHITECTURE §10).
// Instead, the server reports each stage as it starts, and this lists them.
const STEPS: { stage: Stage["stage"]; label: (s?: Stage) => string }[] = [
  { stage: "understand", label: () => "Understanding your question" },
  { stage: "search", label: () => "Searching the judgments" },
  {
    stage: "generate",
    label: (s) =>
      s?.passages ? `Reading ${s.passages} passages from ${s.judgments} judgments and writing an answer` : "Writing an answer",
  },
  { stage: "verify", label: () => "Checking every citation against the judgment text" },
];

function Waiting({ stage }: { stage?: Stage }) {
  const [seconds, setSeconds] = useState(0);
  const [generateInfo, setGenerateInfo] = useState<Stage | undefined>();
  useEffect(() => {
    const timer = setInterval(() => setSeconds((s) => s + 1), 1000);
    return () => clearInterval(timer);
  }, []);
  useEffect(() => {
    if (stage?.stage === "generate") setGenerateInfo(stage); // keep the counts once later stages start
  }, [stage]);
  const current = STEPS.findIndex((s) => s.stage === (stage?.stage ?? "understand"));
  return (
    <div className="rounded-xl border border-line bg-surface px-4 py-3 text-sm" aria-live="polite">
      <ol className="space-y-1.5">
        {STEPS.map((step, i) => (
          <li key={step.stage} className={`flex items-center gap-2.5 ${i > current ? "text-muted/60" : i < current ? "text-muted" : ""}`}>
            {i < current ? (
              <span className="w-4 text-center text-accent" aria-label="done">✓</span>
            ) : i === current ? (
              <span className="h-4 w-4 shrink-0 animate-spin rounded-full border-2 border-line border-t-accent" />
            ) : (
              <span className="w-4 text-center">·</span>
            )}
            <span className="flex-1">{step.label(step.stage === "generate" ? generateInfo : stage)}</span>
            {i === current && <span className="tabular-nums text-muted">{seconds} s</span>}
          </li>
        ))}
      </ol>
      <p className="mt-2 text-xs text-muted">Usually 20–30 seconds; longer when the free AI tier is busy.</p>
    </div>
  );
}

function Composer(props: {
  value: string;
  onChange: (v: string) => void;
  onSend: () => void;
  busy: boolean;
  followUp: boolean;
  activeFilters: number;
}) {
  return (
    <div className="sticky bottom-0 bg-gradient-to-t from-page via-page to-page/0 pb-4 pt-2">
      <form
        onSubmit={(e) => {
          e.preventDefault();
          props.onSend();
        }}
        className="mx-auto flex max-w-3xl items-end gap-2 rounded-2xl border border-line bg-surface p-2 shadow-sm focus-within:border-accent"
      >
        <textarea
          value={props.value}
          onChange={(e) => props.onChange(e.target.value)}
          onKeyDown={(e) => {
            if (e.key === "Enter" && !e.shiftKey) {
              e.preventDefault();
              props.onSend();
            }
          }}
          rows={2}
          maxLength={4000}
          placeholder={props.followUp ? "Ask a follow-up question…" : "What happened? Include where and when, if you can."}
          className="max-h-48 flex-1 resize-none bg-transparent px-2 py-1.5 leading-relaxed placeholder:text-muted/70 focus:outline-none"
        />
        <button
          type="submit"
          disabled={props.busy || props.value.trim().length < 3}
          className="rounded-xl bg-accent px-4 py-2 text-sm font-medium text-accent-ink hover:opacity-90 disabled:opacity-40"
        >
          {props.busy ? "Working…" : "Ask"}
        </button>
      </form>
      <p className="mx-auto mt-1.5 max-w-3xl px-2 text-xs text-muted">
        Enter to send, Shift+Enter for a new line.
        {props.activeFilters > 0 && ` ${props.activeFilters} filter${props.activeFilters > 1 ? "s" : ""} on.`}
      </p>
    </div>
  );
}
