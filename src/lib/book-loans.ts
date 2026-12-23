export const VALID_LOAN_DIRECTIONS = ["lent", "borrowed", "hold"] as const;

export type LoanDirection = (typeof VALID_LOAN_DIRECTIONS)[number];

export const VALID_HOLD_STATUSES = ["waiting", "ready", "suspended"] as const;

export type HoldStatus = (typeof VALID_HOLD_STATUSES)[number];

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
  hold_status?: HoldStatus | null;
  queue_position?: number | null;
  estimated_wait_days?: number | null;
  pickup_expires_at?: string | null;
  created_at?: string;
  updated_at?: string;
};

export type BookLoanInput = {
  direction: LoanDirection;
  counterparty: string;
  loaned_at: string;
  due_at: string | null;
  note: string;
  hold_status?: HoldStatus | null;
  queue_position?: number | null;
  estimated_wait_days?: number | null;
  pickup_expires_at?: string | null;
};

export type BookHoldCheckoutInput = {
  loaned_at?: string | null;
  due_at?: string | null;
  note?: string | null;
};

export const LOAN_DIRECTION_VALIDATION_MESSAGE =
  "Choose whether this book is lent, borrowed, or on a library hold.";
export const HOLD_STATUS_VALIDATION_MESSAGE =
  "Choose a hold status: waiting, ready, or suspended.";
export const HOLD_QUEUE_POSITION_VALIDATION_MESSAGE =
  "Queue position must be a positive whole number.";
export const HOLD_WAIT_DAYS_VALIDATION_MESSAGE =
  "Estimated wait must be a non-negative whole number of days.";
export const LOAN_COUNTERPARTY_VALIDATION_MESSAGE =
  "Enter who has the book, where you borrowed it, or the library name.";
export const LOAN_DATE_VALIDATION_MESSAGE =
  "Enter a valid date formatted as YYYY-MM-DD.";
export const MAX_LOAN_COUNTERPARTY_LENGTH = 200;
export const MAX_LOAN_NOTE_LENGTH = 500;
export const LOAN_DUE_SOON_DAYS = 7;
export const HOLD_PICKUP_SOON_DAYS = 3;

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
  if (cleaned === "lent" || cleaned === "borrowed" || cleaned === "hold") {
    return cleaned;
  }
  return null;
}

export function normalizeHoldStatus(value: unknown): HoldStatus | null {
  if (typeof value !== "string") return null;
  const cleaned = value.trim().toLowerCase();
  if (
    cleaned === "waiting" ||
    cleaned === "ready" ||
    cleaned === "suspended"
  ) {
    return cleaned;
  }
  return null;
}

export function isLibraryHold(
  loan: Pick<BookLoan, "direction"> | null | undefined,
): boolean {
  return loan?.direction === "hold";
}

export function isBorrowedOrLentLoan(
  loan: Partial<Pick<BookLoan, "direction">> | null | undefined,
): boolean {
  return Boolean(loan) && loan?.direction !== "hold";
}

function parseOptionalWholeNumber(
  raw: unknown,
  min: number,
  errorMessage: string,
): { ok: true; value: number | null } | { ok: false; message: string } {
  if (raw === undefined || raw === null) {
    return { ok: true, value: null };
  }
  if (typeof raw === "string") {
    const cleaned = raw.trim();
    if (!cleaned) return { ok: true, value: null };
    if (!/^\d+$/.test(cleaned)) {
      return { ok: false, message: errorMessage };
    }
    const parsed = Number(cleaned);
    if (!Number.isSafeInteger(parsed) || parsed < min) {
      return { ok: false, message: errorMessage };
    }
    return { ok: true, value: parsed };
  }
  if (typeof raw === "number") {
    if (!Number.isSafeInteger(raw) || raw < min) {
      return { ok: false, message: errorMessage };
    }
    return { ok: true, value: raw };
  }
  return { ok: false, message: errorMessage };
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
  const holdStatus = normalizeHoldStatus(record.hold_status);
  const queuePosition =
    typeof record.queue_position === "number" &&
    Number.isSafeInteger(record.queue_position) &&
    record.queue_position >= 1
      ? record.queue_position
      : null;
  const estimatedWaitDays =
    typeof record.estimated_wait_days === "number" &&
    Number.isSafeInteger(record.estimated_wait_days) &&
    record.estimated_wait_days >= 0
      ? record.estimated_wait_days
      : null;
  const pickupExpiresAt =
    typeof record.pickup_expires_at === "string" &&
    record.pickup_expires_at.trim()
      ? record.pickup_expires_at.trim()
      : null;
  const includeHoldFields =
    direction === "hold" ||
    holdStatus !== null ||
    queuePosition !== null ||
    estimatedWaitDays !== null ||
    pickupExpiresAt !== null;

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
    ...(includeHoldFields
      ? {
          hold_status: holdStatus ?? (direction === "hold" ? "waiting" : null),
          queue_position: queuePosition,
          estimated_wait_days: estimatedWaitDays,
          pickup_expires_at: pickupExpiresAt,
        }
      : {}),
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

  let holdStatus: HoldStatus | null = null;
  if (
    record.hold_status !== undefined &&
    record.hold_status !== null &&
    !(typeof record.hold_status === "string" && !record.hold_status.trim())
  ) {
    const parsedHoldStatus = normalizeHoldStatus(record.hold_status);
    if (!parsedHoldStatus) {
      return { ok: false, message: HOLD_STATUS_VALIDATION_MESSAGE };
    }
    holdStatus = parsedHoldStatus;
  }

  const parsedQueue = parseOptionalWholeNumber(
    record.queue_position,
    1,
    HOLD_QUEUE_POSITION_VALIDATION_MESSAGE,
  );
  if (!parsedQueue.ok) return parsedQueue;

  const parsedWaitDays = parseOptionalWholeNumber(
    record.estimated_wait_days,
    0,
    HOLD_WAIT_DAYS_VALIDATION_MESSAGE,
  );
  if (!parsedWaitDays.ok) return parsedWaitDays;

  let pickupExpiresAt: string | null = null;
  if (
    record.pickup_expires_at !== undefined &&
    record.pickup_expires_at !== null &&
    !(
      typeof record.pickup_expires_at === "string" &&
      !record.pickup_expires_at.trim()
    )
  ) {
    if (typeof record.pickup_expires_at !== "string") {
      return { ok: false, message: LOAN_DATE_VALIDATION_MESSAGE };
    }
    const cleaned = record.pickup_expires_at.trim();
    if (!isValidIsoDate(cleaned)) {
      return { ok: false, message: LOAN_DATE_VALIDATION_MESSAGE };
    }
    pickupExpiresAt = cleaned;
  }

  if (direction === "hold") {
    return {
      ok: true,
      value: {
        direction,
        counterparty,
        loaned_at: loanedAt,
        due_at: null,
        note,
        hold_status: holdStatus ?? "waiting",
        queue_position: parsedQueue.value,
        estimated_wait_days: parsedWaitDays.value,
        pickup_expires_at: pickupExpiresAt,
      },
    };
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

export function parseBookHoldCheckoutPayload(
  raw: unknown,
): { ok: true; value: BookHoldCheckoutInput } | { ok: false; message: string } {
  if (raw === undefined || raw === null) {
    return { ok: true, value: {} };
  }
  if (typeof raw !== "object" || Array.isArray(raw)) {
    return { ok: false, message: "Send a valid JSON request body." };
  }
  const record = raw as Record<string, unknown>;
  const value: BookHoldCheckoutInput = {};

  if (
    record.loaned_at !== undefined &&
    record.loaned_at !== null &&
    !(typeof record.loaned_at === "string" && !record.loaned_at.trim())
  ) {
    if (typeof record.loaned_at !== "string") {
      return { ok: false, message: LOAN_DATE_VALIDATION_MESSAGE };
    }
    const cleaned = record.loaned_at.trim();
    if (!isValidIsoDate(cleaned)) {
      return { ok: false, message: LOAN_DATE_VALIDATION_MESSAGE };
    }
    value.loaned_at = cleaned;
  }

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
    value.due_at = cleaned;
  }

  if (record.note !== undefined && record.note !== null) {
    if (typeof record.note !== "string") {
      return { ok: false, message: "Loan note must be text." };
    }
    const cleaned = record.note.trim();
    if (cleaned.length > MAX_LOAN_NOTE_LENGTH) {
      return {
        ok: false,
        message: `Loan note must be ${MAX_LOAN_NOTE_LENGTH} characters or fewer.`,
      };
    }
    value.note = cleaned;
  }

  return { ok: true, value };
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

export function getHoldPickupDayDiff(
  loan: Pick<BookLoan, "pickup_expires_at"> | null | undefined,
  today: string = todayIsoDate(),
): number | null {
  if (!loan?.pickup_expires_at) return null;
  const pickupDay = isoDateToUtcDayNumber(loan.pickup_expires_at);
  const todayDay = isoDateToUtcDayNumber(today);
  if (pickupDay === null || todayDay === null) return null;
  return pickupDay - todayDay;
}

export function getLoanUrgency(
  loan:
    | (Pick<BookLoan, "due_at"> &
        Partial<Pick<BookLoan, "direction" | "hold_status" | "pickup_expires_at">>)
    | null
    | undefined,
  today: string = todayIsoDate(),
): LoanUrgency {
  if (!loan) return "normal";
  if (loan.direction === "hold") {
    if (loan.hold_status !== "ready") return "normal";
    const pickupDiff = getHoldPickupDayDiff(loan, today);
    if (pickupDiff === null) return "normal";
    if (pickupDiff < 0) return "overdue";
    if (pickupDiff <= HOLD_PICKUP_SOON_DAYS) return "due_soon";
    return "normal";
  }
  const diff = getLoanDueDayDiff(loan, today);
  if (diff === null) return "normal";
  if (diff < 0) return "overdue";
  if (diff <= LOAN_DUE_SOON_DAYS) return "due_soon";
  return "normal";
}

export function formatHoldStatusLabel(
  status: HoldStatus | null | undefined,
): string {
  if (status === "ready") return "Ready";
  if (status === "suspended") return "Suspended";
  return "Waiting";
}

export function formatLoanBadgeText(
  loan: Pick<BookLoan, "direction" | "counterparty"> &
    Partial<Pick<BookLoan, "hold_status" | "queue_position">>,
): string {
  if (loan.direction === "hold") {
    const statusLabel = formatHoldStatusLabel(loan.hold_status);
    const parts = ["Hold", loan.counterparty, statusLabel];
    if (
      typeof loan.queue_position === "number" &&
      Number.isSafeInteger(loan.queue_position) &&
      loan.queue_position >= 1
    ) {
      parts.push(`#${loan.queue_position}`);
    }
    return parts.join(" · ");
  }
  return loan.direction === "borrowed"
    ? `Borrowed · ${loan.counterparty}`
    : `Lent · ${loan.counterparty}`;
}

export function formatLoanDueText(
  loan: Pick<BookLoan, "due_at"> &
    Partial<
      Pick<
        BookLoan,
        "direction" | "hold_status" | "estimated_wait_days" | "pickup_expires_at"
      >
    >,
  today: string = todayIsoDate(),
): string {
  if (loan.direction === "hold") {
    // A pickup deadline left over from an earlier "ready" state no longer applies.
    if (loan.hold_status === "ready" && loan.pickup_expires_at) {
      const diff = getHoldPickupDayDiff(loan, today);
      if (diff === null) return `Pickup by ${loan.pickup_expires_at}`;
      if (diff < 0) {
        const overdueDays = Math.abs(diff);
        return overdueDays === 1
          ? `Pickup overdue 1d (${loan.pickup_expires_at})`
          : `Pickup overdue ${overdueDays}d (${loan.pickup_expires_at})`;
      }
      if (diff === 0) return `Pickup today (${loan.pickup_expires_at})`;
      if (diff <= HOLD_PICKUP_SOON_DAYS) {
        return diff === 1
          ? `Pickup tomorrow (${loan.pickup_expires_at})`
          : `Pickup in ${diff}d (${loan.pickup_expires_at})`;
      }
      return `Pickup by ${loan.pickup_expires_at}`;
    }
    if (
      typeof loan.estimated_wait_days === "number" &&
      Number.isSafeInteger(loan.estimated_wait_days) &&
      loan.estimated_wait_days >= 0
    ) {
      if (loan.estimated_wait_days === 0) return "Est. wait <1d";
      return `Est. wait ${loan.estimated_wait_days}d`;
    }
    return "";
  }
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

export function parseOnHoldFlagQuery(value: string | null | undefined): boolean {
  return parseOnLoanFlagQuery(value);
}
