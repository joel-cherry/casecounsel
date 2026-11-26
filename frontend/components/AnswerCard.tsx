import { ClaimText } from "@/components/Citation";
import { areaLabel, outcomeLabel, paraName, paraUrl } from "@/lib/format";
import type { Claim, Filters, QueryResponse, Source } from "@/lib/types";

type Props = {
  response: QueryResponse;
  filtersWereOn: boolean; // filters applied when this question was asked
  onApplyFilters?: (suggested: Partial<Filters>) => void;
};

// The assistant's reply: a structured answer, or an explanation when there isn't one.
export function AnswerCard({ response, filtersWereOn, onApplyFilters }: Props) {
  const sources = new Map(response.sources.map((s) => [s.n, s]));
  const answer = response.status === "answered" ? response.answer : null;
  const suggested = response.suggested_filters;
  const hasSuggestion = !!suggested && (suggested.courts?.length || suggested.year_from || suggested.year_to);

  return (
    <article className="rounded-xl border border-line bg-surface shadow-sm">
      <div className="space-y-6 p-5 sm:p-6">
        {answer ? (
          <>
            <Section title="Legal issues">
              <ClaimList claims={answer.issues} sources={sources} />
            </Section>

            {answer.precedents.length > 0 && (
              <Section title="Relevant precedents">
                <div className="space-y-3">
                  {answer.precedents.map((p) => (
                    <div key={p.document_id} className="rounded-lg border border-line bg-page/60 p-4">
                      <a
                        href={p.url}
                        target="_blank"
                        rel="noopener"
                        className="font-semibold text-ink underline decoration-line underline-offset-4 hover:decoration-accent"
                      >
                        {p.title}
                      </a>
                      <p className="mt-0.5 text-xs text-muted">
                        {[p.court, p.year, p.citation].filter(Boolean).join(" · ")}
                        {p.outcome && (
                          <span className="ml-2 rounded bg-subtle px-1.5 py-0.5 text-[0.7rem] font-medium text-ink">
                            {outcomeLabel(p.outcome)}
                          </span>
                        )}
                      </p>
                      {p.how_decided.length > 0 && (
                        <SubSection title="How it was decided">
                          <ClaimList claims={p.how_decided} sources={sources} />
                        </SubSection>
                      )}
                      {p.why_relevant.length > 0 && (
                        <SubSection title="Why it matters for you">
                          <ClaimList claims={p.why_relevant} sources={sources} />
                        </SubSection>
                      )}
                    </div>
                  ))}
                </div>
              </Section>
            )}

            {answer.analysis.length > 0 && (
              <Section title="Analysis">
                <div className="space-y-2 leading-relaxed">
                  {answer.analysis.map((c, i) => (
                    <p key={i}>
                      <ClaimText claim={c} sources={sources} />
                    </p>
                  ))}
                </div>
              </Section>
            )}

            {answer.next_steps.length > 0 && (
              <Section title="Next steps">
                <ol className="list-decimal space-y-2 pl-5 leading-relaxed marker:text-muted">
                  {answer.next_steps.map((c, i) => (
                    <li key={i}>
                      <ClaimText claim={c} sources={sources} />
                      {c.general_guidance && (
                        <span className="ml-2 whitespace-nowrap rounded bg-subtle px-1.5 py-0.5 text-[0.7rem] text-muted">
                          general guidance, not from case law
                        </span>
                      )}
                    </li>
                  ))}
                </ol>
              </Section>
            )}

            {response.sources.length > 0 && <SourceList sources={response.sources} />}
          </>
        ) : (
          <NoAnswer response={response} filtersWereOn={filtersWereOn} />
        )}

        {hasSuggestion && onApplyFilters && (
          <div className="flex flex-wrap items-center gap-2 rounded-lg bg-accent-soft px-3 py-2 text-sm">
            <span>
              Your question mentions{" "}
              {[
                suggested.courts?.join(", "),
                suggested.year_from && `from ${suggested.year_from}`,
                suggested.year_to && `until ${suggested.year_to}`,
              ]
                .filter(Boolean)
                .join(" ")}
              .
            </span>
            <button
              onClick={() => onApplyFilters(suggested)}
              className="rounded-md bg-accent px-2 py-1 text-xs font-medium text-accent-ink hover:opacity-90"
            >
              Apply as filter
            </button>
          </div>
        )}

        {response.query_plan && <HowRead plan={response.query_plan} />}
      </div>

      <footer className="flex flex-wrap items-center justify-between gap-2 rounded-b-xl border-t border-line bg-subtle/60 px-5 py-3 text-xs text-muted sm:px-6">
        <span>{response.disclaimer}</span>
        {response.timing_ms?.total ? <span>{(response.timing_ms.total / 1000).toFixed(0)} s</span> : null}
      </footer>
    </article>
  );
}

function Section({ title, children }: { title: string; children: React.ReactNode }) {
  return (
    <section>
      <h3 className="mb-2 text-xs font-semibold uppercase tracking-wider text-muted">{title}</h3>
      {children}
    </section>
  );
}

function SubSection({ title, children }: { title: string; children: React.ReactNode }) {
  return (
    <div className="mt-3">
      <h4 className="mb-1 text-xs font-medium text-muted">{title}</h4>
      {children}
    </div>
  );
}

function ClaimList({ claims, sources }: { claims: Claim[]; sources: Map<number, Source> }) {
  return (
    <ul className="list-disc space-y-1.5 pl-5 leading-relaxed marker:text-muted">
      {claims.map((c, i) => (
        <li key={i}>
          <ClaimText claim={c} sources={sources} />
        </li>
      ))}
    </ul>
  );
}

function SourceList({ sources }: { sources: Source[] }) {
  return (
    <Section title="Sources">
      <ol className="space-y-3">
        {sources.map((s) => (
          <li key={s.n} id={`source-${s.n}`} className="flex gap-3 text-sm">
            <span className="mt-0.5 h-fit rounded bg-accent-soft px-1.5 text-xs font-semibold text-accent">{s.n}</span>
            <div className="min-w-0">
              <a
                href={paraUrl(s.document_id, [s.para_seq])}
                target="_blank"
                rel="noopener"
                className="font-medium hover:text-accent hover:underline"
              >
                {s.title}, {paraName(s.para_label, s.para_seq)}
              </a>
              <span className="text-muted">{[s.court, s.year].filter(Boolean).map((x) => ` · ${x}`)}</span>
              <blockquote className="mt-1 border-l-2 border-line pl-3 font-reading italic text-muted">
                “{s.quote}”
              </blockquote>
            </div>
          </li>
        ))}
      </ol>
    </Section>
  );
}

function NoAnswer({ response, filtersWereOn }: { response: QueryResponse; filtersWereOn: boolean }) {
  const low = response.status === "low_confidence";
  return (
    <div className="space-y-4">
      <div className={`rounded-lg p-4 leading-relaxed ${low ? "bg-warn-soft text-warn-ink" : "bg-subtle"}`}>
        <p>{response.message}</p>
        {low && filtersWereOn && (
          <p className="mt-2 text-sm">
            Filters were on for this question. Clearing or widening them lets me search all the judgments.
          </p>
        )}
      </div>
      {response.possibly_related.length > 0 && (
        <Section title="Possibly related">
          <ul className="space-y-1.5 text-sm">
            {response.possibly_related.map((r) => (
              <li key={r.document_id}>
                <a href={r.url} target="_blank" rel="noopener" className="font-medium hover:text-accent hover:underline">
                  {r.title}
                </a>
                <span className="text-muted">{[r.court, r.year].filter(Boolean).map((x) => ` · ${x}`)}</span>
              </li>
            ))}
          </ul>
        </Section>
      )}
    </div>
  );
}

function HowRead({ plan }: { plan: NonNullable<QueryResponse["query_plan"]> }) {
  return (
    <details className="text-sm text-muted">
      <summary className="cursor-pointer select-none hover:text-ink">How I read your question</summary>
      <div className="mt-2 space-y-1.5 rounded-lg bg-subtle/60 p-3">
        <p>
          <span className="font-medium text-ink">Searched for:</span> {plan.standalone_question}
        </p>
        {plan.legal_issues.length > 0 && (
          <p>
            <span className="font-medium text-ink">Issues:</span> {plan.legal_issues.join("; ")}
          </p>
        )}
        {plan.relevant_acts.length > 0 && (
          <p>
            <span className="font-medium text-ink">Laws:</span> {plan.relevant_acts.join(", ")}
          </p>
        )}
        {plan.area_of_law.length > 0 && (
          <p>
            <span className="font-medium text-ink">Areas:</span> {plan.area_of_law.map(areaLabel).join(", ")}
          </p>
        )}
      </div>
    </details>
  );
}
