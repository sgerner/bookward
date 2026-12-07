export function parseNormalizedChoice<T extends string>(
  value: unknown,
  allowed: ReadonlySet<string>,
  fallback?: T,
): T | null {
  if (value === undefined || value === null) {
    return fallback ?? null;
  }
  if (typeof value !== "string") {
    return null;
  }
  const normalized = value.trim().toLowerCase();
  if (!normalized) {
    return fallback ?? null;
  }
  return allowed.has(normalized) ? (normalized as T) : null;
}

export function hasUnsafeQueryValue(search: string): boolean {
  const lowered = search.toLowerCase();
  if (
    lowered.includes("://") ||
    lowered.includes("%2f") ||
    lowered.includes("%5c") ||
    lowered.includes("\\")
  ) {
    return true;
  }
  for (let i = 0; i < search.length; i += 1) {
    const code = search.charCodeAt(i);
    if (code < 0x20 || code === 0x7f) {
      return true;
    }
  }
  return false;
}

export interface AppendPathRule {
  suffixes: readonly string[];
  append: string;
}

export interface CanonicalizeEndpointOptions {
  allowQuery?: boolean;
  rejectRawQueryOrHash?: boolean;
  rejectUnsafeQuery?: boolean;
  rejectPortZero?: boolean;
  rejectEmptyHost?: boolean;
  safePathPattern?: RegExp;
  stripSuffixes?: readonly string[];
  defaultPath?: string;
  appendPathWhenEndsWith?: AppendPathRule;
}

export function canonicalizeEndpointKey(
  raw: string,
  options: CanonicalizeEndpointOptions = {},
): string | null {
  const trimmed = raw.trim();
  if (!trimmed || trimmed.includes("\\")) return null;
  const schemeEnd = trimmed.indexOf("://");
  if (schemeEnd <= 0) return null;
  const afterScheme = trimmed.slice(schemeEnd + 3);
  const pathStart = afterScheme.indexOf("/");
  const queryOrHashStart = afterScheme.search(/[?#]/);
  if (options.rejectRawQueryOrHash && queryOrHashStart !== -1) {
    return null;
  }
  if (
    pathStart !== -1 &&
    (queryOrHashStart === -1 || pathStart < queryOrHashStart)
  ) {
    const rawUnnormalizedPath =
      queryOrHashStart === -1
        ? afterScheme.slice(pathStart)
        : afterScheme.slice(pathStart, queryOrHashStart);
    if (
      rawUnnormalizedPath.includes("%") ||
      rawUnnormalizedPath
        .split("/")
        .some((segment) => segment === "." || segment === "..")
    ) {
      return null;
    }
  }
  try {
    const parsed = new URL(trimmed);
    const scheme = parsed.protocol.toLowerCase();
    if (scheme !== "http:" && scheme !== "https:") return null;
    if (
      !parsed.hostname ||
      parsed.username ||
      parsed.password ||
      parsed.hash ||
      (options.rejectPortZero && parsed.port === "0")
    ) {
      return null;
    }
    const allowQuery = options.allowQuery ?? false;
    if (!allowQuery && parsed.search) {
      return null;
    }
    const rejectUnsafeQuery = options.rejectUnsafeQuery ?? true;
    if (
      allowQuery &&
      parsed.search &&
      rejectUnsafeQuery &&
      hasUnsafeQueryValue(parsed.search)
    ) {
      return null;
    }
    const rawPath = parsed.pathname || "";
    if (
      rawPath.includes("%") ||
      rawPath.split("/").some((seg) => seg === "." || seg === "..") ||
      (options.safePathPattern &&
        rawPath &&
        !options.safePathPattern.test(rawPath))
    ) {
      return null;
    }
    const host = parsed.hostname.toLowerCase().replace(/\.$/, "");
    if (options.rejectEmptyHost && !host) {
      return null;
    }
    const port = parsed.port || (scheme === "https:" ? "443" : "80");
    let path = rawPath.replace(/\/+$/, "");
    if (options.stripSuffixes) {
      for (const suffix of options.stripSuffixes) {
        if (path.endsWith(suffix)) {
          path = path.slice(0, -suffix.length).replace(/\/+$/, "");
          break;
        }
      }
    }
    if (!path && options.defaultPath) {
      path = options.defaultPath;
    } else if (
      path &&
      options.appendPathWhenEndsWith &&
      options.appendPathWhenEndsWith.suffixes.some((suffix) =>
        path.endsWith(suffix),
      )
    ) {
      path = `${path}${options.appendPathWhenEndsWith.append}`;
    }
    const query = allowQuery ? parsed.search : "";
    return `${scheme}//${host}:${port}${path}${query}`;
  } catch {
    return null;
  }
}

export const DEFAULT_LOCAL_DOMAIN_SUFFIXES = [
  ".localhost",
  ".local",
] as const;

export interface LocalHostnameOptions {
  localDomainSuffixes?: readonly string[];
}

export function isLocalOrPrivateHostname(
  rawHost: string,
  options: LocalHostnameOptions = {},
): boolean {
  const host = rawHost
    .trim()
    .toLowerCase()
    .replace(/^\[|\]$/g, "")
    .replace(/\.$/, "");
  if (!host) return false;
  const suffixes = options.localDomainSuffixes ?? DEFAULT_LOCAL_DOMAIN_SUFFIXES;
  if (
    host === "localhost" ||
    suffixes.some((suffix) => host.endsWith(suffix)) ||
    !host.includes(".")
  ) {
    return true;
  }
  if (host.includes(":")) {
    return (
      host === "::1" ||
      host === "::" ||
      host.startsWith("fc") ||
      host.startsWith("fd") ||
      host.startsWith("fe80:")
    );
  }
  const ipv4Match = /^(\d{1,3})\.(\d{1,3})\.(\d{1,3})\.(\d{1,3})$/.exec(host);
  if (!ipv4Match) return false;
  const octets = ipv4Match.slice(1).map((part) => Number(part));
  if (octets.some((n) => Number.isNaN(n) || n < 0 || n > 255)) return false;
  const [a, b] = octets;
  return (
    a === 0 ||
    a === 10 ||
    a === 127 ||
    (a === 169 && b === 254) ||
    (a === 172 && b >= 16 && b <= 31) ||
    (a === 192 && b === 168) ||
    (a === 100 && b >= 64 && b <= 127)
  );
}
