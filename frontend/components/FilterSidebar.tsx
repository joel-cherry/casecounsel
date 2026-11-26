"use client";

import { areaLabel } from "@/lib/format";
import { EMPTY_FILTERS, type Facet, type Facets, type Filters } from "@/lib/types";

type Props = {
  facets: Facets | null;
  filters: Filters;
  onChange: (filters: Filters) => void;
};

export function countActive(f: Filters) {
  return f.courts.length + f.areas.length + (f.year_from ? 1 : 0) + (f.year_to ? 1 : 0);
}

// Court, year and area filters. They apply to the next question asked.
export function FilterSidebar({ facets, filters, onChange }: Props) {
  const toggle = (key: "courts" | "areas", value: string) => {
    const list = filters[key];
    onChange({ ...filters, [key]: list.includes(value) ? list.filter((v) => v !== value) : [...list, value] });
  };
  const setYear = (key: "year_from" | "year_to", raw: string) => {
    const year = raw ? Number(raw) : null;
    onChange({ ...filters, [key]: year && year >= 1947 && year <= 2100 ? year : null });
  };

  return (
    <div className="space-y-6 text-sm">
      <div className="flex items-baseline justify-between">
        <h2 className="font-semibold">Filters</h2>
        {countActive(filters) > 0 && (
          <button onClick={() => onChange(EMPTY_FILTERS)} className="text-xs text-accent hover:underline">
            Clear all
          </button>
        )}
      </div>

      {!facets ? (
        <p className="text-muted">Loading…</p>
      ) : (
        <>
          <p className="text-xs text-muted">
            Searching {facets.total} judgments. Filters apply to your next question.
          </p>

          <fieldset>
            <legend className="mb-2 text-xs font-semibold uppercase tracking-wider text-muted">Year</legend>
            <div className="flex items-center gap-2">
              <YearInput label="From" value={filters.year_from} placeholder={facets.year_min} onChange={(v) => setYear("year_from", v)} />
              <span className="text-muted">–</span>
              <YearInput label="To" value={filters.year_to} placeholder={facets.year_max} onChange={(v) => setYear("year_to", v)} />
            </div>
          </fieldset>

          <CheckList
            title="Court"
            items={facets.courts}
            selected={filters.courts}
            label={(name) => name}
            onToggle={(v) => toggle("courts", v)}
          />
          <CheckList
            title="Area of law"
            items={facets.areas}
            selected={filters.areas}
            label={areaLabel}
            onToggle={(v) => toggle("areas", v)}
          />
        </>
      )}
    </div>
  );
}

function YearInput(props: { label: string; value: number | null; placeholder: number | null; onChange: (v: string) => void }) {
  return (
    <label className="flex-1">
      <span className="sr-only">{props.label} year</span>
      <input
        type="number"
        inputMode="numeric"
        min={1947}
        max={2100}
        // Uncontrolled while typing ("20" isn't a year yet); key resets it when filters are cleared.
        key={props.value ?? "empty"}
        defaultValue={props.value ?? ""}
        placeholder={props.placeholder ? String(props.placeholder) : props.label}
        onBlur={(e) => props.onChange(e.target.value)}
        onKeyDown={(e) => e.key === "Enter" && props.onChange((e.target as HTMLInputElement).value)}
        className="w-full rounded-md border border-line bg-surface px-2 py-1.5 tabular-nums placeholder:text-muted/60 focus:border-accent focus:outline-none"
      />
    </label>
  );
}

function CheckList(props: {
  title: string;
  items: Facet[];
  selected: string[];
  label: (name: string) => string;
  onToggle: (name: string) => void;
}) {
  return (
    <fieldset>
      <legend className="mb-2 text-xs font-semibold uppercase tracking-wider text-muted">
        {props.title}
        {props.selected.length > 0 && <span className="ml-1 text-accent">({props.selected.length})</span>}
      </legend>
      <div className="max-h-64 space-y-0.5 overflow-y-auto pr-1">
        {props.items.map((item) => (
          <label key={item.name} className="flex cursor-pointer items-start gap-2 rounded px-1 py-1 hover:bg-subtle">
            <input
              type="checkbox"
              checked={props.selected.includes(item.name)}
              onChange={() => props.onToggle(item.name)}
              className="mt-0.5 accent-[var(--accent)]"
            />
            <span className="flex-1 leading-snug">{props.label(item.name)}</span>
            <span className="text-xs tabular-nums text-muted">{item.count}</span>
          </label>
        ))}
      </div>
    </fieldset>
  );
}
