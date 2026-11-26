"use client";

import { useCallback, useEffect, useRef, useState } from "react";

import { EvalPanel } from "@/components/EvalPanel";
import { ApiError, deleteDocument, getJob, listDocuments, listJobs, uploadFiles } from "@/lib/api";
import { areaLabel } from "@/lib/format";
import type { DocumentList, Job, JobFile } from "@/lib/types";

const TOKEN_KEY = "casecounsel.adminToken"; // sessionStorage: forgotten when the tab closes
const MAX_MB = 25;
const POLL_MS = 2000;

function readToken() {
  try {
    return sessionStorage.getItem(TOKEN_KEY);
  } catch {
    return null;
  }
}

export function Admin() {
  const [token, setToken] = useState<string | null>(null);
  const [checked, setChecked] = useState(false);

  useEffect(() => {
    setToken(readToken());
    setChecked(true);
  }, []);

  const lock = () => {
    try {
      sessionStorage.removeItem(TOKEN_KEY);
    } catch {
      /* ignore */
    }
    setToken(null);
  };

  if (!checked) return null;
  if (!token) return <TokenForm onUnlock={setToken} />;
  return (
    <div className="mx-auto max-w-6xl space-y-6 px-4 py-6">
      <div className="flex items-center justify-between">
        <h1 className="text-xl font-semibold">Admin</h1>
        <button onClick={lock} className="rounded-md border border-line bg-surface px-3 py-1.5 text-sm hover:bg-subtle">
          Lock
        </button>
      </div>
      <AdminPanels token={token} onUnauthorised={lock} />
    </div>
  );
}

function TokenForm({ onUnlock }: { onUnlock: (token: string) => void }) {
  const [value, setValue] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  const submit = async (e: React.FormEvent) => {
    e.preventDefault();
    setBusy(true);
    setError(null);
    try {
      await listJobs(value); // any admin call tells us whether the token is right
      try {
        sessionStorage.setItem(TOKEN_KEY, value);
      } catch {
        /* works for this page view anyway */
      }
      onUnlock(value);
    } catch (err) {
      setError(err instanceof ApiError && err.status === 401 ? "That token is not right." : String((err as Error).message));
    } finally {
      setBusy(false);
    }
  };

  return (
    <form onSubmit={submit} className="mx-auto mt-16 max-w-sm space-y-3 rounded-xl border border-line bg-surface p-6">
      <h1 className="text-lg font-semibold">Admin</h1>
      <p className="text-sm text-muted">
        Enter the <code className="rounded bg-subtle px-1">ADMIN_TOKEN</code> from your <code className="rounded bg-subtle px-1">.env</code> file.
      </p>
      <input
        type="password"
        value={value}
        onChange={(e) => setValue(e.target.value)}
        autoFocus
        className="w-full rounded-md border border-line bg-page px-3 py-2 focus:border-accent focus:outline-none"
        aria-label="Admin token"
      />
      {error && <p className="text-sm text-bad-ink">{error}</p>}
      <button
        disabled={busy || !value}
        className="w-full rounded-md bg-accent px-3 py-2 text-sm font-medium text-accent-ink disabled:opacity-50"
      >
        {busy ? "Checking…" : "Unlock"}
      </button>
    </form>
  );
}

function AdminPanels({ token, onUnauthorised }: { token: string; onUnauthorised: () => void }) {
  const [jobs, setJobs] = useState<Job[]>([]);
  const [docsVersion, setDocsVersion] = useState(0); // bump to reload the documents table
  const [error, setError] = useState<string | null>(null);

  const handle = useCallback(
    (e: unknown) => {
      if (e instanceof ApiError && e.status === 401) onUnauthorised();
      else setError(e instanceof Error ? e.message : String(e));
    },
    [onUnauthorised],
  );

  useEffect(() => {
    listJobs(token).then(setJobs).catch(handle);
  }, [token, handle]);

  // While any job is queued or running, re-read those jobs every 2 seconds.
  const activeIds = jobs.filter((j) => j.status === "queued" || j.status === "running").map((j) => j.id);
  const activeKey = activeIds.join(",");
  useEffect(() => {
    if (!activeKey) return;
    const timer = setInterval(async () => {
      try {
        const updated = await Promise.all(activeKey.split(",").map((id) => getJob(token, id)));
        setJobs((js) => js.map((j) => updated.find((u) => u.id === j.id) ?? j));
        if (updated.some((u) => u.status === "done" || u.status === "failed")) setDocsVersion((v) => v + 1);
      } catch (e) {
        handle(e);
      }
    }, POLL_MS);
    return () => clearInterval(timer);
  }, [activeKey, token, handle]);

  return (
    <>
      {error && (
        <p className="rounded-lg bg-bad-soft px-4 py-3 text-sm text-bad-ink">
          {error}{" "}
          <button onClick={() => setError(null)} className="underline">
            dismiss
          </button>
        </p>
      )}
      <div className="grid gap-6 lg:grid-cols-[22rem_1fr]">
        <Upload token={token} onUploaded={(job) => setJobs((js) => [job, ...js])} onError={handle} />
        <Jobs jobs={jobs} />
      </div>
      <Documents token={token} version={docsVersion} onError={handle} />
      <EvalPanel token={token} onError={handle} />
    </>
  );
}

// ---------------------------------------------------------------- upload

function Upload(props: { token: string; onUploaded: (job: Job) => void; onError: (e: unknown) => void }) {
  const [files, setFiles] = useState<File[]>([]);
  const [useLlm, setUseLlm] = useState(true);
  const [dragging, setDragging] = useState(false);
  const [busy, setBusy] = useState(false);
  const input = useRef<HTMLInputElement>(null);

  const add = (list: FileList | null) => {
    if (!list) return;
    const picked = Array.from(list).filter((f) => /\.(pdf|txt)$/i.test(f.name));
    setFiles((fs) => [...fs, ...picked.filter((p) => !fs.some((f) => f.name === p.name && f.size === p.size))]);
  };
  const tooBig = files.filter((f) => f.size > MAX_MB * 1024 * 1024);

  const upload = async () => {
    setBusy(true);
    try {
      props.onUploaded(await uploadFiles(props.token, files, useLlm));
      setFiles([]);
    } catch (e) {
      props.onError(e);
    } finally {
      setBusy(false);
    }
  };

  return (
    <section className="space-y-3 rounded-xl border border-line bg-surface p-5">
      <h2 className="font-semibold">Upload judgments</h2>
      <div
        onDragOver={(e) => {
          e.preventDefault();
          setDragging(true);
        }}
        onDragLeave={() => setDragging(false)}
        onDrop={(e) => {
          e.preventDefault();
          setDragging(false);
          add(e.dataTransfer.files);
        }}
        onClick={() => input.current?.click()}
        className={`cursor-pointer rounded-lg border-2 border-dashed p-6 text-center text-sm ${dragging ? "border-accent bg-accent-soft" : "border-line hover:border-accent"}`}
      >
        <p className="font-medium">Drop PDF or TXT files here</p>
        <p className="text-muted">or click to choose · up to {MAX_MB} MB each · scanned PDFs are OCR’d</p>
        <input
          ref={input}
          type="file"
          multiple
          accept=".pdf,.txt"
          className="hidden"
          onChange={(e) => {
            add(e.target.files);
            e.target.value = "";
          }}
        />
      </div>

      {files.length > 0 && (
        <ul className="space-y-1 text-sm">
          {files.map((f) => (
            <li key={f.name + f.size} className="flex items-center gap-2">
              <span className="min-w-0 flex-1 truncate">{f.name}</span>
              <span className={`text-xs tabular-nums ${tooBig.includes(f) ? "text-bad-ink" : "text-muted"}`}>
                {(f.size / 1024 / 1024).toFixed(1)} MB
              </span>
              <button
                onClick={() => setFiles((fs) => fs.filter((x) => x !== f))}
                className="text-muted hover:text-bad-ink"
                aria-label={`Remove ${f.name}`}
              >
                ×
              </button>
            </li>
          ))}
        </ul>
      )}

      <label className="flex items-start gap-2 text-sm">
        <input type="checkbox" checked={useLlm} onChange={(e) => setUseLlm(e.target.checked)} className="mt-0.5 accent-[var(--accent)]" />
        <span>
          Read title, court, date and outcome with the AI model
          <span className="block text-xs text-muted">Off: the file name becomes the title.</span>
        </span>
      </label>

      {tooBig.length > 0 && <p className="text-xs text-bad-ink">Files over {MAX_MB} MB will be rejected.</p>}
      <button
        onClick={upload}
        disabled={busy || files.length === 0}
        className="w-full rounded-md bg-accent px-3 py-2 text-sm font-medium text-accent-ink disabled:opacity-40"
      >
        {busy ? "Uploading…" : `Upload ${files.length || ""} file${files.length === 1 ? "" : "s"}`}
      </button>
    </section>
  );
}

// ---------------------------------------------------------------- jobs

const TONE: Record<string, string> = {
  queued: "bg-subtle text-muted",
  running: "bg-accent-soft text-accent",
  done: "bg-good-soft text-good-ink",
  skipped: "bg-warn-soft text-warn-ink",
  failed: "bg-bad-soft text-bad-ink",
};

function Badge({ status }: { status: string }) {
  return (
    <span className={`inline-flex items-center gap-1 rounded px-1.5 py-0.5 text-xs font-medium ${TONE[status] ?? TONE.queued}`}>
      {status === "running" && <span className="h-2 w-2 animate-pulse rounded-full bg-current" />}
      {status}
    </span>
  );
}

function Jobs({ jobs }: { jobs: Job[] }) {
  return (
    <section className="rounded-xl border border-line bg-surface p-5">
      <h2 className="font-semibold">Upload jobs</h2>
      {jobs.length === 0 ? (
        <p className="mt-2 text-sm text-muted">No uploads yet.</p>
      ) : (
        <div className="mt-3 max-h-[28rem] space-y-3 overflow-y-auto pr-1">
          {jobs.map((job) => (
            <div key={job.id} className="rounded-lg border border-line p-3">
              <div className="flex items-center gap-2 text-sm">
                <Badge status={job.status} />
                <span className="text-muted">{new Date(job.created_at).toLocaleString()}</span>
                <span className="ml-auto text-xs text-muted">{jobSummary(job)}</span>
              </div>
              <ul className="mt-2 space-y-1.5">
                {job.files.map((f, i) => (
                  <JobFileRow key={i} f={f} />
                ))}
              </ul>
            </div>
          ))}
        </div>
      )}
    </section>
  );
}

function jobSummary(job: Job) {
  const count = (status: string) => job.files.filter((f) => f.status === status).length;
  return [
    `${count("done")} new`,
    count("skipped") && `${count("skipped")} already indexed`,
    count("failed") && `${count("failed")} failed`,
  ]
    .filter(Boolean)
    .join(", ");
}

function JobFileRow({ f }: { f: JobFile }) {
  const stats = [
    f.pages ? `${f.pages} pages` : null,
    f.ocr_pages ? `${f.ocr_pages} OCR` : null,
    f.paragraphs ? `${f.paragraphs} paragraphs` : null,
    f.chunks ? `${f.chunks} chunks` : null,
    f.noise_chunks ? `${f.noise_chunks} noise` : null,
  ].filter(Boolean);
  return (
    <li className="text-sm">
      <div className="flex items-center gap-2">
        <Badge status={f.status} />
        <span className="min-w-0 flex-1 truncate">{f.name}</span>
      </div>
      {(f.title || stats.length > 0 || f.message) && (
        <div className="ml-1 mt-0.5 border-l-2 border-line pl-3 text-xs text-muted">
          {f.document_id && f.title && (
            <a href={`/case/${f.document_id}`} target="_blank" rel="noopener" className="text-ink hover:text-accent hover:underline">
              {f.title}
            </a>
          )}
          {f.court && <span> · {f.court}</span>}
          {stats.length > 0 && <div>{stats.join(" · ")}</div>}
          {f.message && <div className={f.status === "failed" ? "text-bad-ink" : ""}>{f.message}</div>}
          {f.status === "skipped" && f.document_id && (
            <a href={`/case/${f.document_id}`} target="_blank" rel="noopener" className="text-accent hover:underline">
              open the existing copy
            </a>
          )}
        </div>
      )}
    </li>
  );
}

// ---------------------------------------------------------------- documents table

function Documents(props: { token: string; version: number; onError: (e: unknown) => void }) {
  const [q, setQ] = useState("");
  const [query, setQuery] = useState(""); // q after the user stops typing
  const [source, setSource] = useState("");
  const [page, setPage] = useState(1);
  const [data, setData] = useState<DocumentList | null>(null);
  const [reload, setReload] = useState(0);
  const { onError } = props;

  useEffect(() => {
    const timer = setTimeout(() => {
      setQuery(q);
      setPage(1);
    }, 300);
    return () => clearTimeout(timer);
  }, [q]);

  useEffect(() => {
    listDocuments({ q: query, source, page, page_size: 20 }).then(setData).catch(onError);
  }, [query, source, page, props.version, reload, onError]);

  const remove = async (id: number, title: string | null) => {
    if (!window.confirm(`Delete "${title ?? id}" from the index? This removes its paragraphs and search entries.`)) return;
    try {
      await deleteDocument(props.token, id);
      setReload((r) => r + 1);
    } catch (e) {
      onError(e);
    }
  };

  const pages = data ? Math.max(1, Math.ceil(data.total / data.page_size)) : 1;

  return (
    <section className="rounded-xl border border-line bg-surface p-5">
      <div className="flex flex-wrap items-center gap-3">
        <h2 className="font-semibold">Judgments {data && <span className="font-normal text-muted">({data.total})</span>}</h2>
        <input
          value={q}
          onChange={(e) => setQ(e.target.value)}
          placeholder="Search title, case number, file name…"
          className="ml-auto w-full rounded-md border border-line bg-page px-3 py-1.5 text-sm focus:border-accent focus:outline-none sm:w-72"
        />
        <select
          value={source}
          onChange={(e) => {
            setSource(e.target.value);
            setPage(1);
          }}
          className="rounded-md border border-line bg-page px-2 py-1.5 text-sm"
        >
          <option value="">All sources</option>
          <option value="upload">Uploads only</option>
          <option value="hf_indian_court_decisions">Dataset only</option>
        </select>
      </div>

      <div className="mt-3 overflow-x-auto">
        <table className="w-full min-w-[40rem] text-left text-sm">
          <thead className="text-xs uppercase tracking-wider text-muted">
            <tr className="border-b border-line">
              <th className="py-2 pr-3 font-medium">Title</th>
              <th className="py-2 pr-3 font-medium">Court</th>
              <th className="py-2 pr-3 font-medium">Year</th>
              <th className="py-2 pr-3 font-medium">Area</th>
              <th className="py-2 pr-3 font-medium">Source</th>
              <th className="py-2" />
            </tr>
          </thead>
          <tbody>
            {data?.items.map((d) => (
              <tr key={d.id} className="border-b border-line/60 align-top last:border-0">
                <td className="py-2 pr-3">
                  <a href={`/case/${d.id}`} target="_blank" rel="noopener" className="hover:text-accent hover:underline">
                    {d.title ?? d.doc_key}
                  </a>
                  {d.citation && <div className="text-xs text-muted">{d.citation}</div>}
                </td>
                <td className="py-2 pr-3 text-muted">{d.court ?? "—"}</td>
                <td className="py-2 pr-3 tabular-nums text-muted">{d.year ?? "—"}</td>
                <td className="py-2 pr-3 text-muted">{d.area_of_law.map(areaLabel).join(", ")}</td>
                <td className="py-2 pr-3 text-muted">{d.source === "upload" ? "upload" : "dataset"}</td>
                <td className="py-2 text-right">
                  <button onClick={() => remove(d.id, d.title)} className="text-xs text-muted hover:text-bad-ink">
                    Delete
                  </button>
                </td>
              </tr>
            ))}
            {data && data.items.length === 0 && (
              <tr>
                <td colSpan={6} className="py-6 text-center text-muted">
                  No judgments match.
                </td>
              </tr>
            )}
          </tbody>
        </table>
      </div>

      {pages > 1 && (
        <div className="mt-3 flex items-center justify-end gap-2 text-sm">
          <button disabled={page <= 1} onClick={() => setPage((p) => p - 1)} className="rounded border border-line px-2 py-1 disabled:opacity-40">
            Previous
          </button>
          <span className="tabular-nums text-muted">
            {page} / {pages}
          </span>
          <button disabled={page >= pages} onClick={() => setPage((p) => p + 1)} className="rounded border border-line px-2 py-1 disabled:opacity-40">
            Next
          </button>
        </div>
      )}
    </section>
  );
}
