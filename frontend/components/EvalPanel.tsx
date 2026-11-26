"use client";

import { useEffect, useState } from "react";

import { getEvalRun, listEvalRuns, startEval } from "@/lib/api";
import type { EvalMetrics, EvalRunDetail, EvalRunSummary } from "@/lib/types";

const POLL_MS = 3000;
const pct = (v: number | null | undefined) => (v == null ? "–" : `${Math.round(v * 100)}%`);
const num = (v: number | null | undefined, digits = 2) => (v == null ? "–" : v.toFixed(digits));
const secs = (ms: number | null | undefined) => (ms == null ? "–" : `${(ms / 1000).toFixed(1)} s`);

// "Run eval" on /admin: start a run, watch progress, read the metrics (ARCHITECTURE §11).
export function EvalPanel({ token, onError }: { token: string; onError: (e: unknown) => void }) {
  const [runs, setRuns] = useState<EvalRunSummary[]>([]);
  const [mode, setMode] = useState<"retrieval" | "full">("retrieval");
  const [limit, setLimit] = useState("");
  const [selected, setSelected] = useState<string | null>(null);
  const [detail, setDetail] = useState<EvalRunDetail | null>(null);
  const [starting, setStarting] = useState(false);
  const running = runs.some((r) => r.status === "running");

  useEffect(() => {
    const load = () => listEvalRuns(token).then(setRuns).catch(onError);
    load();
    if (!running) return;
    const timer = setInterval(load, POLL_MS);
    return () => clearInterval(timer);
  }, [token, running, onError]);

  // Show the newest finished run unless the admin picked one.
  const shown = selected ?? runs.find((r) => r.status === "done")?.id ?? null;
  const shownStatus = runs.find((r) => r.id === shown)?.status;
  useEffect(() => {
    if (!shown) return setDetail(null);
    getEvalRun(token, shown).then(setDetail).catch(onError);
  }, [shown, shownStatus, token, onError]);

  const start = async () => {
    setStarting(true);
    try {
      const res = await startEval(token, mode, limit ? Number(limit) : null);
      setSelected(res.eval_run_id);
      setRuns(await listEvalRuns(token));
    } catch (e) {
      onError(e);
    } finally {
      setStarting(false);
    }
  };

  return (
    <section className="space-y-4 rounded-xl border border-line bg-surface p-5">
      <div className="flex flex-wrap items-end gap-3">
        <div className="mr-auto">
          <h2 className="font-semibold">Evaluation</h2>
          <p className="text-sm text-muted">Runs the golden question set (eval/golden.jsonl) through the real pipeline.</p>
        </div>
        <select
          value={mode}
          onChange={(e) => setMode(e.target.value as "retrieval" | "full")}
          className="rounded-md border border-line bg-page px-2 py-1.5 text-sm"
          aria-label="Evaluation mode"
        >
          <option value="retrieval">Retrieval only (~5 min, few AI calls)</option>
          <option value="full">Full: answers + citation judge (~30 min, ~200 AI calls)</option>
        </select>
        <input
          value={limit}
          onChange={(e) => setLimit(e.target.value.replace(/\D/g, ""))}
          placeholder="all questions"
          className="w-32 rounded-md border border-line bg-page px-2 py-1.5 text-sm"
          aria-label="Only the first N questions"
        />
        <button
          onClick={start}
          disabled={running || starting}
          className="rounded-md bg-accent px-3 py-1.5 text-sm font-medium text-accent-ink disabled:opacity-40"
        >
          {running ? "Running…" : "Run eval"}
        </button>
      </div>

      {runs.length > 0 && (
        <div className="overflow-x-auto">
          <table className="w-full min-w-[46rem] text-left text-sm">
            <thead className="text-xs uppercase tracking-wider text-muted">
              <tr className="border-b border-line">
                {["Started", "Mode", "Status", "Recall@10", "MRR", "Answered", "Fallback", "Supported", "Halluc.", "p95"].map((h) => (
                  <th key={h} className="py-2 pr-3 font-medium">
                    {h}
                  </th>
                ))}
              </tr>
            </thead>
            <tbody>
              {runs.map((r) => (
                <tr
                  key={r.id}
                  onClick={() => setSelected(r.id)}
                  className={`cursor-pointer border-b border-line/60 last:border-0 hover:bg-subtle ${r.id === shown ? "bg-accent-soft" : ""}`}
                >
                  <td className="py-2 pr-3 text-muted">{new Date(r.created_at).toLocaleString()}</td>
                  <td className="py-2 pr-3">
                    {r.mode}
                    {r.plan === "basic" && <span className="text-muted"> · no LLM plan</span>}
                  </td>
                  <td className="py-2 pr-3">
                    {r.status === "running" ? `running ${r.done}/${r.questions ?? "?"}` : r.status}
                  </td>
                  <td className="py-2 pr-3 tabular-nums">{pct(r.headline["recall@10"])}</td>
                  <td className="py-2 pr-3 tabular-nums">{num(r.headline.mrr)}</td>
                  <td className="py-2 pr-3 tabular-nums">{pct(r.headline.answer_rate)}</td>
                  <td className="py-2 pr-3 tabular-nums">{pct(r.headline.fallback_accuracy)}</td>
                  <td className="py-2 pr-3 tabular-nums">{pct(r.headline.supported_rate)}</td>
                  <td className="py-2 pr-3 tabular-nums">{r.headline.hallucinated ?? "–"}</td>
                  <td className="py-2 pr-3 tabular-nums">{secs(r.headline.p95_ms)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}

      {detail?.error && <p className="rounded-lg bg-bad-soft px-3 py-2 text-sm text-bad-ink">{detail.error}</p>}
      {detail?.metrics && <MetricsView metrics={detail.metrics} detail={detail} />}
    </section>
  );
}

function MetricsView({ metrics, detail }: { metrics: EvalMetrics; detail: EvalRunDetail }) {
  const r = metrics.retrieval;
  const keys = ["recall@5", "recall@10", "recall@40", "mrr", "hit@10"];
  const threshold = detail.config?.low_confidence_threshold as number | undefined;
  return (
    <div className="grid gap-4 lg:grid-cols-2">
      <Card title={`Retrieval (${r.n} answerable questions, case level)`}>
        <table className="w-full text-sm tabular-nums">
          <thead className="text-xs text-muted">
            <tr>
              <th />
              {keys.map((k) => (
                <th key={k} className="px-1 text-right font-medium">
                  {k}
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            {(["before_rerank", "after_rerank"] as const).map((stage) => (
              <tr key={stage}>
                <td className="pr-2 text-muted">{stage.replace("_", " ")}</td>
                {keys.map((k) => (
                  <td key={k} className="px-1 text-right">
                    {num(r[stage][k])}
                  </td>
                ))}
              </tr>
            ))}
            {Object.entries(metrics.slices)
              .filter(([, b]) => b.n)
              .map(([name, b]) => (
                <tr key={name} className="text-muted">
                  <td className="pr-2">
                    {name} ({b.n})
                  </td>
                  {keys.map((k) => (
                    <td key={k} className="px-1 text-right">
                      {num(b.after_rerank[k])}
                    </td>
                  ))}
                </tr>
              ))}
          </tbody>
        </table>
      </Card>

      <Card title={`Confidence gate (threshold ${threshold ?? "?"})`}>
        <p className="text-sm">
          Answerable questions answered: <b>{pct(metrics.gate.answer_rate_answerable)}</b>
          <br />
          Unanswerable questions correctly declined: <b>{pct(metrics.gate.fallback_accuracy)}</b>{" "}
          <span className="text-muted">({metrics.gate.unanswerable_questions} questions)</span>
        </p>
        <p className="mt-2 text-xs text-muted">Threshold sweep (best rerank score): kept answerable / caught unanswerable</p>
        <div className="mt-1 flex flex-wrap gap-1.5 text-xs tabular-nums">
          {metrics.threshold_sweep.map((row) => (
            <span
              key={row.threshold}
              className={`rounded px-1.5 py-0.5 ${row.threshold === threshold ? "bg-accent text-accent-ink" : "bg-subtle"}`}
            >
              {row.threshold.toFixed(2)}: {pct(row.kept)} / {pct(row.caught)}
            </span>
          ))}
        </div>
      </Card>

      {metrics.citations && metrics.faithfulness && (
        <Card title="Citations">
          <p className="text-sm">
            Shown sources whose quote isn’t in the paragraph: <b>{metrics.citations.post_verify_hallucinated}</b> of{" "}
            {metrics.citations.sources_shown}
            <br />
            Removed by the verifier before display: {metrics.citations.pre_verify_removed} of{" "}
            {metrics.citations.pre_verify_total}
            <br />
            Judge, {metrics.faithfulness.pairs} claim–paragraph pairs: supported <b>{pct(metrics.faithfulness.supported_rate)}</b>,
            supported or partial {pct(metrics.faithfulness.supported_or_partial_rate)}
          </p>
          {metrics.spotcheck_csv && <p className="mt-2 text-xs text-muted">Spot-check sample: {metrics.spotcheck_csv}</p>}
        </Card>
      )}

      <Card title="Latency">
        <table className="text-sm tabular-nums">
          <tbody>
            {Object.entries(metrics.latency_ms).map(([stage, v]) => (
              <tr key={stage}>
                <td className="pr-4 text-muted">{stage}</td>
                <td className="pr-4 text-right">p50 {secs(v.p50)}</td>
                <td className="text-right">p95 {secs(v.p95)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </Card>

      <details className="lg:col-span-2">
        <summary className="cursor-pointer text-sm text-muted hover:text-ink">
          Per question ({detail.per_question.length})
        </summary>
        <div className="mt-2 max-h-96 overflow-y-auto">
          <table className="w-full text-left text-xs">
            <tbody>
              {detail.per_question.map((q) => (
                <tr key={q.id} className="border-b border-line/60 align-top">
                  <td className="py-1 pr-2 font-medium">{q.id}</td>
                  <td className="py-1 pr-2">{q.question}</td>
                  <td className="py-1 pr-2 whitespace-nowrap">
                    {q.error ? <span className="text-bad-ink">error</span> : q.status}
                    {q.expect_answerable === false && <span className="text-muted"> (unanswerable)</span>}
                  </td>
                  <td className="py-1 pr-2 tabular-nums">best {num(q.best_score)}</td>
                  <td className="py-1 tabular-nums">{q.after_rerank ? `MRR ${num(q.after_rerank.mrr)}` : ""}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </details>
    </div>
  );
}

function Card({ title, children }: { title: string; children: React.ReactNode }) {
  return (
    <div className="rounded-lg border border-line p-4">
      <h3 className="mb-2 text-xs font-semibold uppercase tracking-wider text-muted">{title}</h3>
      {children}
    </div>
  );
}
