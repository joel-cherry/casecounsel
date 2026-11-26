// Turning stored values into readable labels.

const AREA_LABELS: Record<string, string> = {
  constitutional_writ: "Constitutional / writ",
  criminal: "Criminal",
  bail: "Bail",
  civil_procedure: "Civil procedure",
  property_land: "Property & land",
  tenancy_rent: "Tenancy & rent",
  contract_commercial: "Contract & commercial",
  banking_cheque: "Banking & cheques",
  family_matrimonial: "Family & matrimonial",
  motor_accident: "Motor accidents",
  service_employment: "Service & employment",
  labour_industrial: "Labour & industrial",
  tax: "Tax",
  consumer: "Consumer",
  company_insolvency: "Company & insolvency",
  arbitration: "Arbitration",
  environment: "Environment",
  education: "Education",
  intellectual_property: "Intellectual property",
  election: "Election",
  other: "Other",
  unclassified: "Unclassified",
};

export const areaLabel = (area: string) => AREA_LABELS[area] ?? area.replaceAll("_", " ");

const SECTION_LABELS: Record<string, string> = {
  header: "Header",
  headnote: "Headnote (written by the law reporter, not the court)",
  facts: "Facts",
  issues: "Issues",
  arguments: "Arguments",
  reasoning: "Reasoning",
  holding: "Decision",
  other: "Other",
};

export const sectionLabel = (section: string) => SECTION_LABELS[section] ?? section;

export const outcomeLabel = (outcome: string | null) =>
  outcome ? outcome.replaceAll("_", " ").replace(/^./, (c) => c.toUpperCase()) : null;

// "¶ 14" when the judgment printed a number, otherwise "passage 7" (our own count).
export const paraName = (label: string | null, seq: number) => (label ? `¶ ${label}` : `passage ${seq}`);

export function formatDate(iso: string | null) {
  if (!iso) return null;
  return new Date(iso).toLocaleDateString("en-IN", { day: "numeric", month: "short", year: "numeric" });
}

// Link to a paragraph in the case viewer; ?hl= lets the viewer highlight several at once.
export const paraUrl = (documentId: number, seqs: number[]) =>
  `/case/${documentId}?hl=${seqs.join(",")}#para-${seqs[0]}`;
