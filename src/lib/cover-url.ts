export const MAX_COVER_URL_LENGTH = 1000;

export type AlternateCoverOption = {
  cover_url: string;
  provider: string;
  provider_id?: string;
  label?: string;
  title?: string;
  author?: string;
  isbn?: string | null;
  publish_year?: number | null;
};

export type CoverUrlValidationResult =
  | { ok: true; value: string | null }
  | { ok: false; message: string };

const IPV4_PATTERN = /^\d+(?:\.\d+){0,3}$/;
const HEX_OR_DEC_LABEL = /^(?:0x[0-9a-f]+|\d+)$/i;

function isRawIpOrLocalHost(hostname: string): boolean {
  const bare = hostname.toLowerCase().replace(/\.+$/, "").replace(/^\[|\]$/g, "");
  if (!bare) return true;
  if (bare === "localhost" || bare.endsWith(".localhost")) return true;
  if (bare.includes(":")) return true; // IPv6 literal
  if (IPV4_PATTERN.test(bare)) return true;
  const parts = bare.split(".");
  if (parts.length < 2) return true;
  const tld = parts[parts.length - 1];
  if (!tld || /^\d+$/.test(tld)) return true;
  if (tld === "local" || tld === "localhost" || tld === "internal") return true;
  if (parts.every((part) => HEX_OR_DEC_LABEL.test(part))) return true;
  return false;
}

export function validateCoverUrlInput(value: unknown): CoverUrlValidationResult {
  if (value === null || value === undefined) {
    return { ok: true, value: null };
  }
  if (typeof value !== "string") {
    return { ok: false, message: "cover_url must be a valid HTTPS URL or null." };
  }
  const cleaned = value.trim();
  if (!cleaned) {
    return { ok: true, value: null };
  }
  if (cleaned.length > MAX_COVER_URL_LENGTH) {
    return {
      ok: false,
      message: `cover_url must be ${MAX_COVER_URL_LENGTH.toLocaleString("en-US")} characters or fewer.`,
    };
  }
  if (/[\s\u0000-\u001f\u007f]/.test(cleaned)) {
    return {
      ok: false,
      message: "cover_url must be a valid HTTPS URL without spaces or control characters.",
    };
  }
  let parsed: URL;
  try {
    parsed = new URL(cleaned);
  } catch {
    return { ok: false, message: "cover_url must be a valid HTTPS URL." };
  }
  if (parsed.protocol !== "https:") {
    return { ok: false, message: "cover_url must use https://." };
  }
  const authority = cleaned.slice("https://".length).split(/[/?#]/, 1)[0] ?? "";
  if (parsed.username || parsed.password || authority.includes("@")) {
    return {
      ok: false,
      message: "cover_url must not include embedded credentials.",
    };
  }
  if (!parsed.hostname || isRawIpOrLocalHost(parsed.hostname)) {
    return {
      ok: false,
      message: "cover_url must use a public domain name (no localhost or IP addresses).",
    };
  }
  parsed.hash = "";
  return { ok: true, value: parsed.toString() };
}

export function parseCoverUrlPayload(value: unknown): CoverUrlValidationResult {
  return validateCoverUrlInput(value);
}

export function normalizeCoverUrl(value: unknown): string | null {
  const result = validateCoverUrlInput(value);
  return result.ok ? result.value : null;
}
