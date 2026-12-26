import type { BookCopy } from "./book-copies.js";

export const MAX_DDC_LENGTH = 40;
export const MAX_LCC_LENGTH = 60;
export const MAX_CALL_NUMBER_LENGTH = 80;

function cleanSingleLine(value: string): string {
  return value.replace(/[\r\n]+/g, " ").replace(/\s+/g, " ").trim();
}

export function normalizeDdc(value: unknown): string | null {
  if (typeof value !== "string") return null;
  const cleaned = cleanSingleLine(value);
  if (!cleaned) return null;
  return cleaned.length <= MAX_DDC_LENGTH
    ? cleaned
    : cleaned.slice(0, MAX_DDC_LENGTH);
}

export function normalizeLcc(value: unknown): string | null {
  if (typeof value !== "string") return null;
  const cleaned = cleanSingleLine(value);
  if (!cleaned) return null;
  return cleaned.length <= MAX_LCC_LENGTH
    ? cleaned
    : cleaned.slice(0, MAX_LCC_LENGTH);
}

export function normalizeCallNumber(value: unknown): string | null {
  if (typeof value !== "string") return null;
  const cleaned = cleanSingleLine(value);
  if (!cleaned) return null;
  return cleaned.length <= MAX_CALL_NUMBER_LENGTH
    ? cleaned
    : cleaned.slice(0, MAX_CALL_NUMBER_LENGTH);
}

export function parseDdcPayload(
  value: unknown,
): { ok: true; value: string | null } | { ok: false; message: string } {
  if (value === null || value === undefined) {
    return { ok: true, value: null };
  }
  if (typeof value !== "string") {
    return { ok: false, message: "ddc must be a string or null." };
  }
  const cleaned = cleanSingleLine(value);
  if (!cleaned) {
    return { ok: true, value: null };
  }
  if (cleaned.length > MAX_DDC_LENGTH) {
    return {
      ok: false,
      message: `ddc must be ${MAX_DDC_LENGTH} characters or fewer.`,
    };
  }
  return { ok: true, value: cleaned };
}

export function parseLccPayload(
  value: unknown,
): { ok: true; value: string | null } | { ok: false; message: string } {
  if (value === null || value === undefined) {
    return { ok: true, value: null };
  }
  if (typeof value !== "string") {
    return { ok: false, message: "lcc must be a string or null." };
  }
  const cleaned = cleanSingleLine(value);
  if (!cleaned) {
    return { ok: true, value: null };
  }
  if (cleaned.length > MAX_LCC_LENGTH) {
    return {
      ok: false,
      message: `lcc must be ${MAX_LCC_LENGTH} characters or fewer.`,
    };
  }
  return { ok: true, value: cleaned };
}

export function parseCallNumberPayload(
  value: unknown,
): { ok: true; value: string | null } | { ok: false; message: string } {
  if (value === null || value === undefined) {
    return { ok: true, value: null };
  }
  if (typeof value !== "string") {
    return { ok: false, message: "call_number must be a string or null." };
  }
  const cleaned = cleanSingleLine(value);
  if (!cleaned) {
    return { ok: true, value: null };
  }
  if (cleaned.length > MAX_CALL_NUMBER_LENGTH) {
    return {
      ok: false,
      message: `call_number must be ${MAX_CALL_NUMBER_LENGTH} characters or fewer.`,
    };
  }
  return { ok: true, value: cleaned };
}

export type EffectiveClassification = {
  work_ddc: string | null;
  work_lcc: string | null;
  ddc: string | null;
  lcc: string | null;
  call_number: string | null;
};

export type ClassificationSourceItem = {
  work_ddc?: string | null;
  work_lcc?: string | null;
  ddc?: string | null;
  lcc?: string | null;
  call_number?: string | null;
  copies?: readonly Pick<BookCopy, "is_primary" | "ddc" | "lcc" | "call_number">[];
};

export function resolveEffectiveClassification(
  copies: readonly Pick<BookCopy, "is_primary" | "ddc" | "lcc" | "call_number">[] | null | undefined,
  workDdc: string | null | undefined,
  workLcc: string | null | undefined,
): EffectiveClassification {
  const cleanWorkDdc = normalizeDdc(workDdc);
  const cleanWorkLcc = normalizeLcc(workLcc);
  const ordered = Array.isArray(copies)
    ? [...copies].sort((a, b) => Number(b.is_primary) - Number(a.is_primary))
    : [];

  let copyDdc: string | null = null;
  let copyLcc: string | null = null;
  let copyCallNumber: string | null = null;

  if (ordered.length > 0) {
    const primary = ordered[0];
    copyDdc = normalizeDdc(primary.ddc);
    copyLcc = normalizeLcc(primary.lcc);
    copyCallNumber = normalizeCallNumber(primary.call_number);
  }

  return {
    work_ddc: cleanWorkDdc,
    work_lcc: cleanWorkLcc,
    ddc: copyDdc ?? cleanWorkDdc,
    lcc: copyLcc ?? cleanWorkLcc,
    call_number: copyCallNumber,
  };
}

export function getEffectiveClassification(
  item: ClassificationSourceItem,
): EffectiveClassification {
  if (Array.isArray(item.copies) && item.copies.length > 0) {
    return resolveEffectiveClassification(
      item.copies,
      item.work_ddc ?? item.ddc,
      item.work_lcc ?? item.lcc,
    );
  }
  const workDdc = normalizeDdc(item.work_ddc);
  const workLcc = normalizeLcc(item.work_lcc);
  return {
    work_ddc: workDdc,
    work_lcc: workLcc,
    ddc: normalizeDdc(item.ddc) ?? workDdc,
    lcc: normalizeLcc(item.lcc) ?? workLcc,
    call_number: normalizeCallNumber(item.call_number),
  };
}

const NATURAL_COLLATOR = new Intl.Collator(undefined, {
  numeric: true,
  sensitivity: "base",
});

const DDC_LEADING_NUMBER_RE = /^(\d{1,3}(?:\.\d+)?)(.*)$/;
const LCC_PARTS_RE = /^([A-Za-z]{1,3})\s*(\d+(?:\.\d+)?)(.*)$/;

export function compareDdcValues(
  a: string | null | undefined,
  b: string | null | undefined,
): number {
  const cleanA = normalizeDdc(a);
  const cleanB = normalizeDdc(b);
  if (cleanA === null && cleanB === null) return 0;
  if (cleanA === null) return 1;
  if (cleanB === null) return -1;

  const matchA = DDC_LEADING_NUMBER_RE.exec(cleanA);
  const matchB = DDC_LEADING_NUMBER_RE.exec(cleanB);
  if (matchA && matchB) {
    const numA = Number(matchA[1]);
    const numB = Number(matchB[1]);
    if (Number.isFinite(numA) && Number.isFinite(numB) && numA !== numB) {
      return numA - numB;
    }
    const restCmp = NATURAL_COLLATOR.compare(matchA[2].trim(), matchB[2].trim());
    if (restCmp !== 0) return restCmp;
  } else if (matchA && !matchB) {
    return -1;
  } else if (!matchA && matchB) {
    return 1;
  }
  return NATURAL_COLLATOR.compare(cleanA, cleanB);
}

export function compareLccValues(
  a: string | null | undefined,
  b: string | null | undefined,
): number {
  const cleanA = normalizeLcc(a);
  const cleanB = normalizeLcc(b);
  if (cleanA === null && cleanB === null) return 0;
  if (cleanA === null) return 1;
  if (cleanB === null) return -1;

  const matchA = LCC_PARTS_RE.exec(cleanA);
  const matchB = LCC_PARTS_RE.exec(cleanB);
  if (matchA && matchB) {
    const lettersA = matchA[1].toUpperCase();
    const lettersB = matchB[1].toUpperCase();
    if (lettersA !== lettersB) {
      return lettersA < lettersB ? -1 : 1;
    }
    const numA = Number(matchA[2]);
    const numB = Number(matchB[2]);
    if (Number.isFinite(numA) && Number.isFinite(numB) && numA !== numB) {
      return numA - numB;
    }
    const restCmp = NATURAL_COLLATOR.compare(matchA[3].trim(), matchB[3].trim());
    if (restCmp !== 0) return restCmp;
  } else if (matchA && !matchB) {
    return -1;
  } else if (!matchA && matchB) {
    return 1;
  }
  return NATURAL_COLLATOR.compare(cleanA, cleanB);
}

export function compareCallNumberValues(
  a: string | null | undefined,
  b: string | null | undefined,
): number {
  const cleanA = normalizeCallNumber(a);
  const cleanB = normalizeCallNumber(b);
  if (cleanA === null && cleanB === null) return 0;
  if (cleanA === null) return 1;
  if (cleanB === null) return -1;
  return NATURAL_COLLATOR.compare(cleanA, cleanB);
}

export function compareByEffectiveClassification(
  a: ClassificationSourceItem,
  b: ClassificationSourceItem,
  mode: "ddc" | "lcc" | "call_number",
): number {
  const classA = getEffectiveClassification(a);
  const classB = getEffectiveClassification(b);
  if (mode === "ddc") {
    return compareDdcValues(classA.ddc, classB.ddc);
  }
  if (mode === "lcc") {
    return compareLccValues(classA.lcc, classB.lcc);
  }
  const effA = classA.call_number ?? classA.ddc ?? classA.lcc;
  const effB = classB.call_number ?? classB.ddc ?? classB.lcc;
  return compareCallNumberValues(effA, effB);
}

export type DeweyMainClassCode =
  | "000"
  | "100"
  | "200"
  | "300"
  | "400"
  | "500"
  | "600"
  | "700"
  | "800"
  | "900";

export type DeweyMainClassDefinition = {
  code: DeweyMainClassCode;
  range: string;
  label: string;
  shortLabel: string;
};

export const DEWEY_MAIN_CLASSES: readonly DeweyMainClassDefinition[] = [
  {
    code: "000",
    range: "000–099",
    label: "Computer science, information & general works",
    shortLabel: "General works & CS",
  },
  {
    code: "100",
    range: "100–199",
    label: "Philosophy & psychology",
    shortLabel: "Philosophy & psych",
  },
  {
    code: "200",
    range: "200–299",
    label: "Religion",
    shortLabel: "Religion",
  },
  {
    code: "300",
    range: "300–399",
    label: "Social sciences",
    shortLabel: "Social sciences",
  },
  {
    code: "400",
    range: "400–499",
    label: "Language",
    shortLabel: "Language",
  },
  {
    code: "500",
    range: "500–599",
    label: "Science",
    shortLabel: "Science",
  },
  {
    code: "600",
    range: "600–699",
    label: "Technology",
    shortLabel: "Technology",
  },
  {
    code: "700",
    range: "700–799",
    label: "Arts & recreation",
    shortLabel: "Arts & recreation",
  },
  {
    code: "800",
    range: "800–899",
    label: "Literature",
    shortLabel: "Literature",
  },
  {
    code: "900",
    range: "900–999",
    label: "History & geography",
    shortLabel: "History & geography",
  },
] as const;

const DEWEY_THREE_DIGIT_RE = /(?:^|[^\d])(\d{3})(?:\.\d+)?(?:$|[^\d])/;

export function extractDeweyMainClass(
  ddc: string | null | undefined,
): DeweyMainClassCode | null {
  const cleaned = normalizeDdc(ddc);
  if (!cleaned) return null;
  const match = DEWEY_THREE_DIGIT_RE.exec(cleaned);
  if (!match) return null;
  const hundred = Number(match[1][0]);
  if (!Number.isInteger(hundred) || hundred < 0 || hundred > 9) return null;
  return `${hundred}00` as DeweyMainClassCode;
}

export type DeweyBreakdownBucket = {
  code: DeweyMainClassCode;
  range: string;
  label: string;
  shortLabel: string;
  count: number;
  percentage: number;
};

export type DeweyBreakdownSummary = {
  totalCount: number;
  classifiedCount: number;
  unclassifiedCount: number;
  maxClassCount: number;
  classes: DeweyBreakdownBucket[];
};

export function computeDeweyBreakdown(
  items: readonly ClassificationSourceItem[],
): DeweyBreakdownSummary {
  const counts = new Map<DeweyMainClassCode, number>();
  for (const def of DEWEY_MAIN_CLASSES) {
    counts.set(def.code, 0);
  }

  let classifiedCount = 0;
  let unclassifiedCount = 0;

  for (const item of items) {
    const effective = getEffectiveClassification(item);
    const mainClass = extractDeweyMainClass(effective.ddc);
    if (mainClass) {
      counts.set(mainClass, (counts.get(mainClass) ?? 0) + 1);
      classifiedCount += 1;
    } else {
      unclassifiedCount += 1;
    }
  }

  const totalCount = classifiedCount + unclassifiedCount;
  let maxClassCount = 0;
  const classes: DeweyBreakdownBucket[] = DEWEY_MAIN_CLASSES.map((def) => {
    const count = counts.get(def.code) ?? 0;
    if (count > maxClassCount) maxClassCount = count;
    return {
      code: def.code,
      range: def.range,
      label: def.label,
      shortLabel: def.shortLabel,
      count,
      percentage:
        classifiedCount > 0 ? Math.round((count / classifiedCount) * 100) : 0,
    };
  });

  return {
    totalCount,
    classifiedCount,
    unclassifiedCount,
    maxClassCount,
    classes,
  };
}
