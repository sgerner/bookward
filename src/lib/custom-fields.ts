export const CUSTOM_FIELD_TYPES = [
  "text",
  "boolean",
  "number",
  "date",
  "select",
] as const;

export type CustomFieldType = (typeof CUSTOM_FIELD_TYPES)[number];

export const CUSTOM_FIELD_TYPE_LABELS: Record<CustomFieldType, string> = {
  text: "Text",
  boolean: "Yes / No",
  number: "Number",
  date: "Date",
  select: "Select list",
};

export const MAX_CUSTOM_FIELD_DEFINITIONS = 50;
export const MAX_CUSTOM_FIELD_LABEL_LENGTH = 80;
export const MAX_CUSTOM_FIELD_SLUG_LENGTH = 64;
export const MAX_CUSTOM_FIELD_OPTIONS = 50;
export const MAX_CUSTOM_FIELD_OPTION_LENGTH = 80;
export const MAX_CUSTOM_FIELD_TEXT_LENGTH = 500;

export const CUSTOM_FIELD_FILTER_OPERATORS = ["eq", "contains"] as const;
export type CustomFieldFilterOperator =
  (typeof CUSTOM_FIELD_FILTER_OPERATORS)[number];

export type SavedCustomFieldFilter = {
  field: string;
  operator: CustomFieldFilterOperator;
  value: string;
};

export function defaultCustomFieldFilterOperator(
  fieldType: CustomFieldType | undefined,
): CustomFieldFilterOperator {
  return fieldType === "text" ? "contains" : "eq";
}

export function normalizeCustomFieldFilterOperator(
  value: unknown,
  fieldType?: CustomFieldType,
): CustomFieldFilterOperator {
  if (typeof value === "string") {
    const cleaned = value.trim().toLowerCase();
    if (cleaned === "eq" || cleaned === "contains") {
      return cleaned;
    }
  }
  return defaultCustomFieldFilterOperator(fieldType);
}

export function normalizeSavedCustomFieldFilter(
  raw: unknown,
): SavedCustomFieldFilter | undefined {
  if (!raw || typeof raw !== "object" || Array.isArray(raw)) return undefined;
  const record = raw as Record<string, unknown>;
  const field =
    typeof record.field === "string"
      ? record.field.trim().toLowerCase().slice(0, MAX_CUSTOM_FIELD_SLUG_LENGTH)
      : "";
  let value = "";
  if (typeof record.value === "string") {
    value = record.value.trim().slice(0, MAX_CUSTOM_FIELD_TEXT_LENGTH);
  } else if (typeof record.value === "boolean") {
    value = record.value ? "true" : "false";
  } else if (
    typeof record.value === "number" &&
    Number.isFinite(record.value)
  ) {
    value = String(record.value).slice(0, MAX_CUSTOM_FIELD_TEXT_LENGTH);
  }
  if (!field || !value) return undefined;
  const operator = normalizeCustomFieldFilterOperator(record.operator);
  return { field, operator, value };
}

export type CustomFieldDefinition = {
  id: number;
  slug: string;
  label: string;
  field_type: CustomFieldType;
  options: string[];
  sort_order: number;
  created_at: string;
  updated_at: string;
};

export type CustomFieldValue = string | boolean | number;
export type CustomFieldValuesMap = Record<string, CustomFieldValue>;

export type CustomFieldBookValuesIndex = {
  candidates: Record<string, CustomFieldValuesMap>;
  reads: Record<string, CustomFieldValuesMap>;
};

export function isCustomFieldType(value: unknown): value is CustomFieldType {
  return (
    typeof value === "string" &&
    (CUSTOM_FIELD_TYPES as readonly string[]).includes(value)
  );
}

export function normalizeCustomFieldDefinition(
  raw: unknown,
): CustomFieldDefinition | null {
  if (!raw || typeof raw !== "object" || Array.isArray(raw)) return null;
  const record = raw as Record<string, unknown>;
  const id = Number(record.id);
  const slug = typeof record.slug === "string" ? record.slug.trim() : "";
  const label = typeof record.label === "string" ? record.label.trim() : "";
  const fieldType = record.field_type;
  if (
    !Number.isInteger(id) ||
    id <= 0 ||
    !slug ||
    !label ||
    !isCustomFieldType(fieldType)
  ) {
    return null;
  }
  const options =
    fieldType === "select" && Array.isArray(record.options)
      ? record.options
          .filter((item): item is string => typeof item === "string")
          .map((item) => item.trim())
          .filter(Boolean)
      : [];
  const sortOrder = Number.isFinite(Number(record.sort_order))
    ? Math.trunc(Number(record.sort_order))
    : 0;
  return {
    id,
    slug,
    label,
    field_type: fieldType,
    options,
    sort_order: sortOrder,
    created_at: typeof record.created_at === "string" ? record.created_at : "",
    updated_at: typeof record.updated_at === "string" ? record.updated_at : "",
  };
}

export function normalizeCustomFieldDefinitions(
  raw: unknown,
): CustomFieldDefinition[] {
  if (!Array.isArray(raw)) return [];
  const normalized: CustomFieldDefinition[] = [];
  for (const item of raw) {
    const parsed = normalizeCustomFieldDefinition(item);
    if (parsed) normalized.push(parsed);
  }
  return normalized.sort((a, b) => a.sort_order - b.sort_order || a.id - b.id);
}

export function normalizeCustomFieldValues(
  raw: unknown,
): CustomFieldValuesMap {
  if (!raw || typeof raw !== "object" || Array.isArray(raw)) return {};
  const result: CustomFieldValuesMap = {};
  for (const [key, value] of Object.entries(raw as Record<string, unknown>)) {
    const slug = key.trim();
    if (!slug) continue;
    if (
      typeof value === "string" ||
      typeof value === "boolean" ||
      (typeof value === "number" && Number.isFinite(value))
    ) {
      result[slug] = value;
    }
  }
  return result;
}

export function normalizeCustomFieldBookValuesIndex(
  raw: unknown,
): CustomFieldBookValuesIndex {
  if (!raw || typeof raw !== "object" || Array.isArray(raw)) {
    return { candidates: {}, reads: {} };
  }
  const record = raw as Record<string, unknown>;
  const normalizeBucket = (
    bucket: unknown,
  ): Record<string, CustomFieldValuesMap> => {
    if (!bucket || typeof bucket !== "object" || Array.isArray(bucket)) {
      return {};
    }
    const out: Record<string, CustomFieldValuesMap> = {};
    for (const [bookId, values] of Object.entries(
      bucket as Record<string, unknown>,
    )) {
      const normalized = normalizeCustomFieldValues(values);
      if (Object.keys(normalized).length > 0) {
        out[bookId] = normalized;
      }
    }
    return out;
  };
  return {
    candidates: normalizeBucket(record.candidates),
    reads: normalizeBucket(record.reads),
  };
}

export function matchesCustomFieldFilter(
  values: CustomFieldValuesMap | undefined,
  definition: CustomFieldDefinition | undefined,
  filterValue: string,
  operator?: CustomFieldFilterOperator,
): boolean {
  if (!definition) return true;
  const trimmed = filterValue.trim();
  if (!trimmed) return true;

  const actual = values?.[definition.slug];
  if (actual === undefined) return false;

  switch (definition.field_type) {
    case "boolean":
      if (trimmed === "true") return actual === true;
      if (trimmed === "false") return actual === false;
      return true;
    case "select":
      return typeof actual === "string" && actual === trimmed;
    case "date":
      return typeof actual === "string" && actual === trimmed;
    case "number": {
      const target = Number(trimmed);
      if (!Number.isFinite(target)) return false;
      return typeof actual === "number" && actual === target;
    }
    case "text": {
      if (typeof actual !== "string") return false;
      const effectiveOp = operator ?? "contains";
      if (effectiveOp === "eq") {
        return (
          actual.trim().toLocaleLowerCase() === trimmed.toLocaleLowerCase()
        );
      }
      return actual.toLocaleLowerCase().includes(trimmed.toLocaleLowerCase());
    }
  }
}

export function parseSelectOptionsInput(raw: string): string[] {
  const seen = new Set<string>();
  const options: string[] = [];
  for (const part of raw.split(/\r?\n|,/)) {
    const cleaned = part.trim().replace(/\s+/g, " ");
    if (!cleaned) continue;
    const key = cleaned.toLocaleLowerCase();
    if (seen.has(key)) continue;
    seen.add(key);
    options.push(cleaned);
  }
  return options;
}
