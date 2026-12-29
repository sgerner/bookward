export const DNF_REASON_PRESETS = [
  "wrong_mood",
  "loan_expired",
  "pacing",
  "writing_style",
  "content",
  "lost_interest",
  "other",
] as const;

export type DnfReason = (typeof DNF_REASON_PRESETS)[number];

export type DnfReasonOption = {
  value: DnfReason;
  label: string;
  situational: boolean;
  defaultAffectsTaste: boolean;
};

export const DNF_REASON_OPTIONS: readonly DnfReasonOption[] = [
  {
    value: "loan_expired",
    label: "Loan expired",
    situational: true,
    defaultAffectsTaste: false,
  },
  {
    value: "wrong_mood",
    label: "Wrong mood",
    situational: true,
    defaultAffectsTaste: false,
  },
  {
    value: "pacing",
    label: "Pacing",
    situational: false,
    defaultAffectsTaste: true,
  },
  {
    value: "writing_style",
    label: "Writing style",
    situational: false,
    defaultAffectsTaste: true,
  },
  {
    value: "content",
    label: "Content",
    situational: false,
    defaultAffectsTaste: true,
  },
  {
    value: "lost_interest",
    label: "Lost interest",
    situational: false,
    defaultAffectsTaste: true,
  },
  {
    value: "other",
    label: "Other",
    situational: false,
    defaultAffectsTaste: true,
  },
] as const;

const DNF_REASON_SET = new Set<string>(DNF_REASON_PRESETS);

const SITUATIONAL_DNF_REASON_SET = new Set<DnfReason>([
  "wrong_mood",
  "loan_expired",
]);

const DNF_REASON_LABELS: Record<DnfReason, string> = {
  wrong_mood: "Wrong mood",
  loan_expired: "Loan expired",
  pacing: "Pacing",
  writing_style: "Writing style",
  content: "Content",
  lost_interest: "Lost interest",
  other: "Other",
};

export function normalizeDnfReason(value: unknown): DnfReason | null {
  if (typeof value !== "string") return null;
  const cleaned = value.trim().toLowerCase();
  if (!cleaned || !DNF_REASON_SET.has(cleaned)) return null;
  return cleaned as DnfReason;
}

export function normalizeDnfAffectsTaste(value: unknown): boolean | null {
  if (typeof value === "boolean") return value;
  if (value === 1 || value === "1" || value === "true" || value === "on") {
    return true;
  }
  if (value === 0 || value === "0" || value === "false" || value === "off") {
    return false;
  }
  return null;
}

export function defaultDnfAffectsTaste(reason: DnfReason | null): boolean {
  if (reason && SITUATIONAL_DNF_REASON_SET.has(reason)) return false;
  return true;
}

export function isSituationalDnfReason(reason: unknown): boolean {
  const normalized = normalizeDnfReason(reason);
  return normalized !== null && SITUATIONAL_DNF_REASON_SET.has(normalized);
}

export function formatDnfReasonLabel(reason: unknown): string | null {
  const normalized = normalizeDnfReason(reason);
  return normalized ? DNF_REASON_LABELS[normalized] : null;
}

export const MAX_DNF_STOPPED_AT_LENGTH = 120;

export function normalizeDnfStoppedAt(value: unknown): string | null {
  if (typeof value !== "string") return null;
  const cleaned = value.replace(/\s+/g, " ").trim();
  if (!cleaned) return null;
  if (cleaned.length > MAX_DNF_STOPPED_AT_LENGTH) {
    return cleaned.slice(0, MAX_DNF_STOPPED_AT_LENGTH).trim() || null;
  }
  return cleaned;
}

export function isRevisitLaterDnfBook(book: {
  status: string;
  dnf_reason?: DnfReason | null;
  affects_taste?: boolean | null;
}): boolean {
  if (book.status !== "dnf") return false;
  if (book.affects_taste === false) return true;
  if (book.affects_taste === true) return false;
  return isSituationalDnfReason(book.dnf_reason);
}
