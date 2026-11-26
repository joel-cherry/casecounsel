import { paraName, paraUrl } from "@/lib/format";
import type { Claim, Source } from "@/lib/types";

// A [n] chip. Hover (or keyboard focus) shows the quoted words; click opens the paragraph in a new tab.
export function CitationChip({ n, source }: { n: number; source?: Source }) {
  if (!source) return <sup className="text-muted">[{n}]</sup>;
  return (
    <span className="group relative inline-block align-baseline">
      <a
        href={paraUrl(source.document_id, [source.para_seq])}
        target="_blank"
        rel="noopener"
        className="mx-0.5 rounded bg-accent-soft px-1 py-px text-[0.7rem] font-semibold text-accent no-underline hover:bg-accent hover:text-accent-ink focus:bg-accent focus:text-accent-ink focus:outline-none"
        aria-label={`Source ${n}: ${source.title}, ${paraName(source.para_label, source.para_seq)}`}
      >
        {n}
      </a>
      <span
        role="tooltip"
        className="pointer-events-none invisible absolute bottom-full left-1/2 z-20 mb-2 w-72 -translate-x-1/2 whitespace-normal rounded-lg border border-line bg-surface p-3 text-left text-xs leading-relaxed opacity-0 shadow-lg transition group-hover:visible group-hover:opacity-100 group-focus-within:visible group-focus-within:opacity-100"
      >
        <span className="block font-semibold text-ink">{source.title}</span>
        <span className="block text-muted">
          {paraName(source.para_label, source.para_seq)}
          {source.court ? ` · ${source.court}` : ""}
          {source.year ? ` · ${source.year}` : ""}
        </span>
        <span className="mt-1.5 block font-reading text-[0.8rem] italic text-ink">“{source.quote}”</span>
      </span>
    </span>
  );
}

// One sentence of the answer followed by its citation chips.
export function ClaimText({ claim, sources }: { claim: Claim; sources: Map<number, Source> }) {
  return (
    <>
      {claim.text}
      {claim.citations.length > 0 && (
        <span className="whitespace-nowrap">
          {" "}
          {claim.citations.map((n) => (
            <CitationChip key={n} n={n} source={sources.get(n)} />
          ))}
        </span>
      )}
    </>
  );
}
