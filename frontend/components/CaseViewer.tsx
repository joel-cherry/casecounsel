"use client";

import { useSearchParams } from "next/navigation";
import { useEffect, useState } from "react";

import { ApiError, getDocument } from "@/lib/api";
import { areaLabel, formatDate, outcomeLabel, paraName, sectionLabel } from "@/lib/format";
import type { DocumentDetail, Paragraph } from "@/lib/types";

const NOISE_NOTE: Record<string, string> = {
  garbled: "Skipped by search: the scanned text here is too garbled to rely on.",
  boilerplate: "Skipped by search: mostly party names or lists, not reasoning.",
};
const ACTS_SHOWN = 10;

// Which paragraphs to highlight: ?hl=17,18 plus the #para-17 anchor.
function highlightedSeqs(hl: string | null): Set<number> {
  const seqs = new Set<number>();
  for (const part of (hl ?? "").split(",")) if (Number(part) > 0) seqs.add(Number(part));
  const hash = typeof window !== "undefined" ? window.location.hash.match(/^#para-(\d+)$/) : null;
  if (hash) seqs.add(Number(hash[1]));
  return seqs;
}

export function CaseViewer({ id }: { id: string }) {
  const params = useSearchParams();
  const [doc, setDoc] = useState<DocumentDetail | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [highlight, setHighlight] = useState<Set<number>>(new Set());

  useEffect(() => {
    getDocument(id)
      .then(setDoc)
      .catch((e: ApiError) => setError(e.status === 404 ? "This judgment isn't in the index." : e.message));
  }, [id]);

  useEffect(() => {
    if (doc?.title) document.title = `${doc.title} · CaseCounsel`;
  }, [doc]);

  // Once the paragraphs are on the page, highlight and scroll to the cited one.
  useEffect(() => {
    if (!doc) return;
    const update = () => {
      const seqs = highlightedSeqs(params.get("hl"));
      setHighlight(seqs);
      const first = Math.min(...seqs);
      if (Number.isFinite(first)) {
        requestAnimationFrame(() => document.getElementById(`para-${first}`)?.scrollIntoView({ block: "center" }));
      }
    };
    update();
    window.addEventListener("hashchange", update);
    return () => window.removeEventListener("hashchange", update);
  }, [doc, params]);

  if (error) return <p className="mx-auto max-w-4xl px-4 py-12 text-bad-ink">{error}</p>;
  if (!doc) return <p className="mx-auto max-w-4xl px-4 py-12 text-muted">Loading judgment…</p>;

  return (
    <div className="mx-auto max-w-4xl px-4 py-6">
      <Header doc={doc} highlight={highlight} />
      <div className="mt-6 rounded-xl border border-line bg-surface px-3 py-4 sm:px-6">
        {doc.paragraphs.map((p, i) => {
          const prev = doc.paragraphs[i - 1];
          return (
            <ParagraphRow
              key={p.seq}
              p={p}
              newSection={!prev || prev.section_type !== p.section_type}
              newPage={p.page != null && p.page !== prev?.page}
              highlighted={highlight.has(p.seq)}
            />
          );
        })}
      </div>
    </div>
  );
}

function Header({ doc, highlight }: { doc: DocumentDetail; highlight: Set<number> }) {
  const [allActs, setAllActs] = useState(false);
  const aiFields = Object.entries(doc.metadata_source ?? {}).filter(([, v]) => v.startsWith("llm:")).length;
  const acts = allActs ? doc.acts_referenced : doc.acts_referenced.slice(0, ACTS_SHOWN);
  const first = [...highlight].sort((a, b) => a - b)[0];
  const firstPara = doc.paragraphs.find((p) => p.seq === first);

  return (
    <header className="rounded-xl border border-line bg-surface p-5 sm:p-6">
      <h1 className="text-xl font-semibold leading-snug sm:text-2xl">{doc.title ?? doc.doc_key}</h1>
      <dl className="mt-4 grid gap-x-6 gap-y-2 text-sm sm:grid-cols-2">
        <Field label="Court" value={doc.court} />
        <Field label="Decided" value={formatDate(doc.decision_date)} />
        <Field label="Citation" value={doc.citations.join("; ") || null} />
        <Field label="Bench" value={doc.judges.join(", ") || null} />
        <Field label="Outcome" value={outcomeLabel(doc.outcome)} />
        <Field label="Area" value={doc.area_of_law.map(areaLabel).join(", ") || null} />
        <Field
          label="Source"
          value={doc.source === "upload" ? `Uploaded file: ${doc.source_file}` : "Indian Court Decisions dataset"}
        />
        {doc.page_count ? (
          <Field label="Pages" value={`${doc.page_count}${doc.ocr_pages ? ` (${doc.ocr_pages} read by OCR)` : ""}`} />
        ) : null}
      </dl>

      {acts.length > 0 && (
        <div className="mt-4 text-sm">
          <span className="text-muted">Laws referred to: </span>
          {acts.join(" · ")}
          {doc.acts_referenced.length > ACTS_SHOWN && (
            <button onClick={() => setAllActs((v) => !v)} className="ml-2 text-accent hover:underline">
              {allActs ? "show fewer" : `+${doc.acts_referenced.length - ACTS_SHOWN} more`}
            </button>
          )}
        </div>
      )}

      {aiFields > 0 && (
        <p className="mt-3 text-xs text-muted">
          Some details above were read from the document by an AI model and may contain mistakes.
        </p>
      )}

      {firstPara && (
        <a
          href={`#para-${firstPara.seq}`}
          onClick={(e) => {
            e.preventDefault();
            document.getElementById(`para-${firstPara.seq}`)?.scrollIntoView({ block: "center", behavior: "smooth" });
          }}
          className="mt-4 inline-flex items-center gap-2 rounded-md bg-mark px-3 py-1.5 text-sm font-medium"
        >
          Go to the cited paragraph ({paraName(firstPara.label, firstPara.seq)})
        </a>
      )}
    </header>
  );
}

function Field({ label, value }: { label: string; value: string | null }) {
  if (!value) return null;
  return (
    <div className="flex gap-2">
      <dt className="w-20 shrink-0 text-muted">{label}</dt>
      <dd className="min-w-0">{value}</dd>
    </div>
  );
}

function ParagraphRow(props: { p: Paragraph; newSection: boolean; newPage: boolean; highlighted: boolean }) {
  const { p } = props;
  return (
    <>
      {props.newSection && (
        <h2 className="mb-1 mt-5 pl-[3.75rem] text-[0.7rem] sm:pl-[5rem] font-semibold uppercase tracking-wider text-muted first:mt-0">
          {sectionLabel(p.section_type)}
        </h2>
      )}
      <div
        id={`para-${p.seq}`}
        className={`grid grid-cols-[3rem_1fr] gap-2 rounded-md px-1 py-2 sm:grid-cols-[4rem_1fr] sm:gap-3 ${props.highlighted ? "para-highlight" : ""}`}
      >
        <div className="pt-0.5 text-right text-xs tabular-nums leading-relaxed">
          <a href={`#para-${p.seq}`} className={p.label ? "font-medium text-ink" : "text-muted"} title="Link to this paragraph">
            {p.label ? `¶ ${p.label}` : p.seq}
          </a>
          {props.newPage && <div className="text-[0.65rem] text-muted">p. {p.page}</div>}
        </div>
        <div className="min-w-0">
          <p
            className={`whitespace-pre-line break-words font-reading leading-relaxed ${p.noise ? "text-muted" : ""} ${p.section_type === "headnote" ? "italic" : ""}`}
          >
            {p.text}
          </p>
          {p.noise && <p className="mt-1 text-xs text-muted">{NOISE_NOTE[p.noise] ?? "Skipped by search."}</p>}
        </div>
      </div>
    </>
  );
}
