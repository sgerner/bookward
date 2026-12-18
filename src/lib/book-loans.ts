export const VALID_LOAN_DIRECTIONS = ["lent", "borrowed"] as const;

export type LoanDirection = (typeof VALID_LOAN_DIRECTIONS)[number];

export type LoanUrgency = "overdue" | "due_soon" | "normal";

export type BookLoan = {
  id: number;
  candidate_id: number | null;
  read_id: number | null;
  direction: LoanDirection;
  counterparty: string;
  loaned_at: string;
  due_at: string | null;
  returned_at: string | null;
  note: string;
  created_at?: string;
  updated_at?: string;
};

export type BookLoanInput = {
  direction: LoanDirection;
  counterparty: string;
  loaned_at: string;
  due_at: string | null;
  note: string;
};

export const LOAN_DIRECTION_VALIDATION_MESSAGE =
  "Choose whether this book is lent or borrowed.";
export const LOAN_COUNTERPARTY_VALIDATION_MESSAGE =
  "Enter who has the book or where you borrowed it.";
export const LOAN_DATE_VALIDATION_MESSAGE =
  "Enter a valid date formatted as YYYY-MM-DD.";
export const MAX_LOAN_COUNTERPARTY_LENGTH = 200;
export const MAX_LOAN_NOTE_LENGTH = 500;
export const LOAN_DUE_SOON_DAYS = 7;

const ISO_DATE_RE = /^\d{4}-\d{2}-\d{2}$/;

export function isValidIsoDate(value: string): boolean {
  if (!ISO_DATE_RE.test(value)) return false;
  const [yearStr, monthStr, dayStr] = value.split("-");
  const year = Number(yearStr);
  const month = Number(monthStr);
  const day = Number(dayStr);
  if (
    !Number.isInteger(year) ||
    !Number.isInteger(month) ||
    !Number.isInteger(day)
  ) {
    return false;
  }
  const date = new Date(Date.UTC(year, month - 1, day));
  return (
    date.getUTCFullYear() === year &&
    date.getUTCMonth() === month - 1 &&
    date.getUTCDate() === day
  );
}

export function todayIsoDate(now: Date = new Date()): string {
  const year = now.getFullYear();
  const month = String(now.getMonth() + 1).padStart(2, "0");
  const day = String(now.getDate()).padStart(2, "0");
  return `${year}-${month}-${day}`;
}

export function normalizeLoanDirection(value: unknown): LoanDirection | null {
  if (typeof value !== "string") return null;
  const cleaned = value.trim().toLowerCase();
  if (cleaned === "lent" || cleaned === "borrowed") {
    return cleaned;
  }
  return null;
}

export function normalizeBookLoan(value: unknown): BookLoan | null {
  if (!value || typeof value !== "object" || Array.isArray(value)) {
    return null;
  }
  const record = value as Record<string, unknown>;
  const direction = normalizeLoanDirection(record.direction);
  const counterparty =
    typeof record.counterparty === "string" ? record.counterparty.trim() : "";
  const loanedAt =
    typeof record.loaned_at === "string" ? record.loaned_at.trim() : "";
  if (!direction || !counterparty || !loanedAt) {
    return null;
  }
  const id =
    typeof record.id === "number" && Number.isFinite(record.id) ? record.id : 0;
  const candidateId =
    typeof record.candidate_id === "number" &&
    Number.isFinite(record.candidate_id)
      ? record.candidate_id
      : null;
  const readId =
    typeof record.read_id === "number" && Number.isFinite(record.read_id)
      ? record.read_id
      : null;
  const dueAt =
    typeof record.due_at === "string" && record.due_at.trim()
      ? record.due_at.trim()
      : null;
  const returnedAt =
    typeof record.returned_at === "string" && record.returned_at.trim()
      ? record.returned_at.trim()
      : null;
  const note = typeof record.note === "string" ? record.note.trim() : "";
  return {
    id,
    candidate_id: candidateId,
    read_id: readId,
    direction,
    counterparty,
    loaned_at: loanedAt,
    due_at: dueAt,
    returned_at: returnedAt,
    note,
    ...(typeof record.created_at === "string"
      ? { created_at: record.created_at }
      : {}),
    ...(typeof record.updated_at === "string"
      ? { updated_at: record.updated_at }
      : {}),
  };
}

export function parseBookLoanPayload(
  raw: unknown,
): { ok: true; value: BookLoanInput } | { ok: false; message: string } {
  if (!raw || typeof raw !== "object" || Array.isArray(raw)) {
    return { ok: false, message: "Send a valid JSON request body." };
  }
  const record = raw as Record<string, unknown>;
  const direction = normalizeLoanDirection(record.direction);
  if (!direction) {
    return { ok: false, message: LOAN_DIRECTION_VALIDATION_MESSAGE };
  }
  if (typeof record.counterparty !== "string") {
    return { ok: false, message: LOAN_COUNTERPARTY_VALIDATION_MESSAGE };
  }
  const counterparty = record.counterparty.trim();
  if (!counterparty) {
    return { ok: false, message: LOAN_COUNTERPARTY_VALIDATION_MESSAGE };
  }
  if (counterparty.length > MAX_LOAN_COUNTERPARTY_LENGTH) {
    return {
      ok: false,
      message: `Counterparty must be ${MAX_LOAN_COUNTERPARTY_LENGTH} characters or fewer.`,
    };
  }

  let loanedAt: string;
  if (
    record.loaned_at === undefined ||
    record.loaned_at === null ||
    (typeof record.loaned_at === "string" && !record.loaned_at.trim())
  ) {
    loanedAt = todayIsoDate();
  } else if (typeof record.loaned_at === "string") {
    const cleaned = record.loaned_at.trim();
    if (!isValidIsoDate(cleaned)) {
      return { ok: false, message: LOAN_DATE_VALIDATION_MESSAGE };
    }
    loanedAt = cleaned;
  } else {
    return { ok: false, message: LOAN_DATE_VALIDATION_MESSAGE };
  }

  let dueAt: string | null = null;
  if (
    record.due_at !== undefined &&
    record.due_at !== null &&
    !(typeof record.due_at === "string" && !record.due_at.trim())
  ) {
    if (typeof record.due_at !== "string") {
      return { ok: false, message: LOAN_DATE_VALIDATION_MESSAGE };
    }
    const cleaned = record.due_at.trim();
    if (!isValidIsoDate(cleaned)) {
      return { ok: false, message: LOAN_DATE_VALIDATION_MESSAGE };
    }
    dueAt = cleaned;
  }

  let note = "";
  if (record.note !== undefined && record.note !== null) {
    if (typeof record.note !== "string") {
      return { ok: false, message: "Loan note must be text." };
    }
    note = record.note.trim();
    if (note.length > MAX_LOAN_NOTE_LENGTH) {
      return {
        ok: false,
        message: `Loan note must be ${MAX_LOAN_NOTE_LENGTH} characters or fewer.`,
      };
    }
  }

  return {
    ok: true,
    value: {
      direction,
      counterparty,
      loaned_at: loanedAt,
      due_at: dueAt,
      note,
    },
  };
}

function isoDateToUtcDayNumber(isoDate: string): number | null {
  if (!isValidIsoDate(isoDate)) return null;
  const [y, m, d] = isoDate.split("-").map(Number);
  return Math.floor(Date.UTC(y, m - 1, d) / 86_400_000);
}

export function getLoanDueDayDiff(
  loan: Pick<BookLoan, "due_at"> | null | undefined,
  today: string = todayIsoDate(),
): number | null {
  if (!loan?.due_at) return null;
  const dueDay = isoDateToUtcDayNumber(loan.due_at);
  const todayDay = isoDateToUtcDayNumber(today);
  if (dueDay === null || todayDay === null) return null;
  return dueDay - todayDay;
}

export function getLoanUrgency(
  loan: Pick<BookLoan, "due_at"> | null | undefined,
  today: string = todayIsoDate(),
): LoanUrgency {
  const diff = getLoanDueDayDiff(loan, today);
  if (diff === null) return "normal";
  if (diff < 0) return "overdue";
  if (diff <= LOAN_DUE_SOON_DAYS) return "due_soon";
  return "normal";
}

export function formatLoanBadgeText(
  loan: Pick<BookLoan, "direction" | "counterparty">,
): string {
  return loan.direction === "borrowed"
    ? `Borrowed · ${loan.counterparty}`
    : `Lent · ${loan.counterparty}`;
}

export function formatLoanDueText(
  loan: Pick<BookLoan, "due_at">,
  today: string = todayIsoDate(),
): string {
  if (!loan.due_at) return "";
  const diff = getLoanDueDayDiff(loan, today);
  if (diff === null) return `Due ${loan.due_at}`;
  if (diff < 0) {
    const overdueDays = Math.abs(diff);
    return overdueDays === 1
      ? `Overdue 1d (${loan.due_at})`
      : `Overdue ${overdueDays}d (${loan.due_at})`;
  }
  if (diff === 0) return `Due today (${loan.due_at})`;
  if (diff <= LOAN_DUE_SOON_DAYS) {
    return diff === 1
      ? `Due tomorrow (${loan.due_at})`
      : `Due in ${diff}d (${loan.due_at})`;
  }
  return `Due ${loan.due_at}`;
}

export function parseOnLoanFlagQuery(value: string | null | undefined): boolean {
  if (typeof value !== "string") return false;
  const cleaned = value.trim().toLowerCase();
  return (
    cleaned === "1" ||
    cleaned === "true" ||
    cleaned === "yes" ||
    cleaned === "on"
  );
}
