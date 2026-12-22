const env = process.env;
import { error as httpError } from '@sveltejs/kit';
import { RESTORE_FENCE_DETAIL } from '#lib/restore-fence.js';
import {
	ALLOWED_CLIENT_LABELS,
	currentClientIp,
	currentClientLabel,
	currentEngineUnavailableReason,
	currentEngineVerification,
	currentExpectedProfileId,
	currentSessionToken,
	recordEngineVerification
} from '#lib/server/request-context.js';

const base = (env.ENGINE_URL || 'http://127.0.0.1:8000').replace(/\/$/, '');

export function validateClientIpConfig(
  runtimeEnv: NodeJS.ProcessEnv = process.env,
  options: { warn?: (message: string) => void } = {}
): void {
  const addressHeader = runtimeEnv.ADDRESS_HEADER?.trim() || '';
  const serviceSecret = runtimeEnv.ENGINE_SERVICE_SECRET?.trim() || '';
  if (addressHeader && !serviceSecret) {
    throw new Error(
      'ENGINE_SERVICE_SECRET must be set when ADDRESS_HEADER is configured so the engine trusts forwarded client IPs.'
    );
  }
  if (addressHeader.toLowerCase() === 'x-forwarded-for') {
    const rawDepth = runtimeEnv.XFF_DEPTH?.trim();
    if (rawDepth !== undefined && rawDepth !== '' && !/^[1-9]\d*$/.test(rawDepth)) {
      throw new Error('XFF_DEPTH must be a positive integer when ADDRESS_HEADER=x-forwarded-for.');
    }
  }
  const warn = options.warn;
  if (warn) {
    if (!serviceSecret) {
      warn(
        '[bookward] ENGINE_SERVICE_SECRET is not set; the engine ignores forwarded client IPs and sign-in rate limiting shares one peer IP bucket.'
      );
    } else if (!addressHeader) {
      warn(
        '[bookward] ADDRESS_HEADER is not set; sign-in rate limiting uses direct socket addresses (behind a reverse proxy, all clients share the proxy IP bucket until ADDRESS_HEADER and XFF_DEPTH are configured).'
      );
    }
  }
}

function internalHeaders(headers?: HeadersInit, accept = 'application/json') {
  validateClientIpConfig(env);
  const merged = new Headers(headers);
  merged.set('accept', accept);
  merged.delete('x-bookward-service');
  merged.delete('x-bookward-client-ip');
  merged.delete('x-bookward-client-label');
  merged.delete('x-bookward-profile');
  const serviceSecret = env.ENGINE_SERVICE_SECRET?.trim();
  if (serviceSecret) merged.set('x-bookward-service', serviceSecret);
  const session = currentSessionToken();
  if (session) merged.set('x-bookward-session', session);
  const expectedProfile = currentExpectedProfileId();
  if (expectedProfile) merged.set('x-bookward-profile', expectedProfile);
  const clientIp = currentClientIp();
  if (clientIp) merged.set('x-bookward-client-ip', clientIp);
  const clientLabel = currentClientLabel();
  if (clientLabel && ALLOWED_CLIENT_LABELS.has(clientLabel)) {
    merged.set('x-bookward-client-label', clientLabel);
  }
  return merged;
}
export const SERVICE_AUTH_MISMATCH_CODE = 'service_auth_mismatch' as const;
export type EngineErrorCode = typeof SERVICE_AUTH_MISMATCH_CODE;
export type EngineUnavailableReason = 'unreachable' | typeof SERVICE_AUTH_MISMATCH_CODE;

export const ENGINE_UNAVAILABLE_MESSAGE = "Bookward's recommendation engine is unavailable.";
export const SERVICE_AUTH_MISMATCH_MESSAGE =
  'Bookward is temporarily unavailable due to a server configuration mismatch. Ask an administrator to verify the service secret settings.';
export const SERVICE_AUTH_WARN_COOLDOWN_MS = 60_000;
export const LIBRARR_REQUEST_TIMEOUT_MS = 40_000;
export const LIBRARR_STREAM_TIMEOUT_MS = 65_000;

let lastServiceAuthWarnAtMs: number | null = null;
let suppressedServiceAuthMismatchCount = 0;

export function resetServiceAuthWarningState(): void {
  lastServiceAuthWarnAtMs = null;
  suppressedServiceAuthMismatchCount = 0;
}

export function recordServiceAuthMismatchWarning(
  context = 'request',
  options: { now?: number; warn?: (message: string) => void } = {}
): void {
  const now = options.now ?? Date.now();
  if (
    lastServiceAuthWarnAtMs !== null &&
    now - lastServiceAuthWarnAtMs < SERVICE_AUTH_WARN_COOLDOWN_MS
  ) {
    suppressedServiceAuthMismatchCount += 1;
    return;
  }
  const suppressed = suppressedServiceAuthMismatchCount;
  suppressedServiceAuthMismatchCount = 0;
  lastServiceAuthWarnAtMs = now;
  const warn = options.warn ?? console.warn;
  const suffix = suppressed > 0 ? ` (${suppressed} mismatched requests suppressed).` : '.';
  warn(
    `[bookward] Engine service authentication mismatch (${SERVICE_AUTH_MISMATCH_CODE}) during ${context}: verify ENGINE_SERVICE_SECRET on the web server matches AFTERWORD_SERVICE_SECRET on the engine${suffix}`
  );
}

function parseRetryAfter(headers: Headers): number | undefined {
  const raw = headers.get('retry-after')?.trim();
  if (!raw || !/^\d+$/.test(raw)) return undefined;
  const parsed = Number.parseInt(raw, 10);
  return Number.isSafeInteger(parsed) && parsed > 0 ? parsed : undefined;
}

const SAFE_ENGINE_CODE_RE = /^[a-z][a-z0-9_]{0,63}$/;

export function sanitizeEngineCode(code: unknown): string | undefined {
  if (typeof code !== 'string') return undefined;
  const trimmed = code.trim();
  return SAFE_ENGINE_CODE_RE.test(trimmed) ? trimmed : undefined;
}

export class EngineError extends Error {
  readonly retryAfterSeconds?: number;
  readonly unavailable: boolean;
  readonly code?: string;

  constructor(
    message: string,
    readonly status: number,
    retryAfterOrUnavailable?: number | boolean,
    unavailable?: boolean,
    code?: string
  ) {
    super(message);
    if (typeof retryAfterOrUnavailable === 'number') {
      this.retryAfterSeconds = retryAfterOrUnavailable;
      this.unavailable = unavailable ?? status >= 500;
    } else {
      this.unavailable = retryAfterOrUnavailable ?? unavailable ?? status >= 500;
    }
    const cleanCode = sanitizeEngineCode(code);
    if (cleanCode) {
      this.code = cleanCode;
    }
  }
}

export function isServiceAuthMismatch(
  error: unknown
): error is EngineError & { code: typeof SERVICE_AUTH_MISMATCH_CODE } {
  return error instanceof EngineError && error.code === SERVICE_AUTH_MISMATCH_CODE;
}

export function isServiceAuthMismatchResponse(
  status: number,
  headers: Headers,
  payload?: unknown
): boolean {
  if (status !== 403) return false;
  if (headers.get('x-bookward-error-code') === SERVICE_AUTH_MISMATCH_CODE) return true;
  return Boolean(
    payload &&
      typeof payload === 'object' &&
      'code' in payload &&
      (payload as { code?: unknown }).code === SERVICE_AUTH_MISMATCH_CODE
  );
}

export function throwEngineUnavailable(
  reasonOrError?: EngineUnavailableReason | unknown
): never {
  if (
    reasonOrError === SERVICE_AUTH_MISMATCH_CODE ||
    isServiceAuthMismatch(reasonOrError)
  ) {
    httpError(503, SERVICE_AUTH_MISMATCH_MESSAGE, {
      code: SERVICE_AUTH_MISMATCH_CODE
    });
  }
  httpError(503, ENGINE_UNAVAILABLE_MESSAGE);
}

function toServiceAuthMismatchError(context: string): EngineError {
  recordServiceAuthMismatchWarning(context);
  recordEngineVerification('unavailable', SERVICE_AUTH_MISMATCH_CODE);
  return new EngineError(
    SERVICE_AUTH_MISMATCH_MESSAGE,
    503,
    undefined,
    true,
    SERVICE_AUTH_MISMATCH_CODE
  );
}

export function isEngineUnavailable(error: unknown): boolean {
  return !(error instanceof EngineError) || error.unavailable || error.status >= 500;
}

export const SELF_DELETE_DEFERRED_MESSAGE =
  'Account access was revoked; remaining profile cleanup will finish automatically.';
export const ADMIN_DELETE_DEFERRED_MESSAGE =
  'Account access was revoked, but profile cleanup could not complete immediately. Retry deleting this account or wait for background cleanup.';

export const IMPORT_QUEUE_FULL_MESSAGE =
  'Import worker queue is full; try again shortly.';
export const IDENTITY_BACKUP_FAILED_MESSAGE =
  'The identity-registry backup could not be completed.';

const SAFE_EXACT_5XX_MESSAGES = new Set([
  RESTORE_FENCE_DETAIL,
  'API token verification is busy. Try again shortly.',
  'Feed token verification is busy. Try again shortly.',
  'Password verification is busy. Try again shortly.',
  IMPORT_QUEUE_FULL_MESSAGE,
  IDENTITY_BACKUP_FAILED_MESSAGE,
  'Your Bookward profile is temporarily unavailable. Please try again.',
  'The account was created but its profile could not be initialized',
  SELF_DELETE_DEFERRED_MESSAGE,
  ADMIN_DELETE_DEFERRED_MESSAGE,
  'The configured SSO issuer must use HTTPS',
  'The SSO callback URL must use HTTPS',
  'Invalid OIDC maximum response size configuration'
]);

const SAFE_INTEGRATION_502_PREFIX =
  /^(?:Librarr (?:request|search|download|connection test) failed:|Unable to fetch models\.dev catalog:|Unable to fetch models from (?:ollama|openai-compatible) endpoint:|The SSO provider\b|Google Books preview failed:|LLM connection (?:check|test|verification) failed:|Embedding (?:provider check|connection (?:check|test|verification)) failed:)/;

const SAFE_NETWORK_ERRNO_GROUPS: ReadonlyArray<readonly [readonly number[], RegExp]> = [
  // DNS lookup failures (Linux EAI_NONAME=-2, macOS EAI_NONAME=8)
  [
    [-2, 8],
    /^(?:Name or service not known|Name does not resolve|nodename nor servname provided, or not known)\b/i
  ],
  // Temporary DNS failures (Linux EAI_AGAIN=-3, macOS EAI_AGAIN=2)
  [[-3, 2], /^Temporary failure in name resolution\b/i],
  // Non-recoverable DNS failures (Linux EAI_FAIL=-4, macOS EAI_FAIL=4)
  [[-4, 4], /^Non-recoverable failure in name resolution\b/i],
  // No DNS address record (Linux EAI_NODATA=-5, macOS EAI_NODATA=7)
  [[-5, 7], /^No address associated with (?:hostname|nodename)\b/i],
  // Connection refused (Linux ECONNREFUSED=111, macOS=61)
  [[111, 61], /^Connection refused\b/i],
  // Connection timed out (Linux ETIMEDOUT=110, macOS=60)
  [[110, 60], /^(?:Connection|Operation) timed out\b/i],
  // Connection reset by peer (Linux ECONNRESET=104, macOS=54)
  [[104, 54], /^Connection reset by peer\b/i],
  // Software caused connection abort (Linux ECONNABORTED=103, macOS=53)
  [[103, 53], /^Software caused connection abort\b/i],
  // Network is unreachable (Linux ENETUNREACH=101, macOS=51)
  [[101, 51], /^Network is unreachable\b/i],
  // Network is down (Linux ENETDOWN=100, macOS=50)
  [[100, 50], /^Network is down\b/i],
  // Network dropped connection on reset (Linux ENETRESET=102, macOS=52)
  [[102, 52], /^Network dropped connection on reset\b/i],
  // No route to host (Linux EHOSTUNREACH=113, macOS=65)
  [[113, 65], /^No route to host\b/i],
  // Host is down (Linux EHOSTDOWN=112, macOS=64)
  [[112, 64], /^Host is down\b/i]
];

const SAFE_NETWORK_ERRNO_REASONS: ReadonlyMap<number, RegExp> = new Map(
  SAFE_NETWORK_ERRNO_GROUPS.flatMap(([codes, reason]) => codes.map((code) => [code, reason] as const))
);

function stripSafeNetworkErrnoPrefixes(message: string): string {
  return message.replace(
    /\[Errno\s+(-?\d+)\]\s+/gi,
    (match, rawCode: string, offset: number, full: string) => {
      const code = Number.parseInt(rawCode, 10);
      const reasonPattern = SAFE_NETWORK_ERRNO_REASONS.get(code);
      if (!reasonPattern) return match;
      const trailing = full.slice(offset + match.length);
      return reasonPattern.test(trailing) ? '' : match;
    }
  );
}

/**
 * Scrubs upstream error payloads before returning them to browsers or `/api/v1`
 * callers.
 *
 * - `status >= 500` fails closed to `ENGINE_UNAVAILABLE_MESSAGE` so raw 5xx
 *   exception strings, proxy gateway messages, or upstream hostnames never leak
 *   through; only explicit user-facing recovery/config messages and `502`
 *   third-party integration prefixes (Librarr, models.dev, OIDC discovery,
 *   Google Books, LLM reranker connection probes) are preserved when free of
 *   internal leaks.
 * - `status < 500` preserves user-actionable validation/auth messages after
 *   redacting configured secrets, API/Bearer tokens, and URL credentials, while
 *   replacing stack traces, driver/OS exception names, and local filesystem
 *   paths with a generic message.
 */
export function sanitizeEngineMessage(detail: unknown, status: number): string {
  const fallback = status >= 500 ? ENGINE_UNAVAILABLE_MESSAGE : `Engine returned ${status}`;
  if (detail === undefined || detail === null) return fallback;
  if (typeof detail !== 'string') {
    return status >= 500 ? ENGINE_UNAVAILABLE_MESSAGE : 'The request could not be completed.';
  }
  if (!detail.trim()) return fallback;

  let cleaned = detail.trim();
  for (const rawSecret of [
    env.ENGINE_SERVICE_SECRET,
    env.AFTERWORD_SERVICE_SECRET,
    env.AFTERWORD_SECRET_KEY
  ]) {
    const secret = rawSecret?.trim();
    if (secret && cleaned.includes(secret)) {
      cleaned = cleaned.replaceAll(secret, '[redacted]');
    }
  }
  cleaned = cleaned
    .replace(/\bbk[wf]_[A-Za-z0-9_-]+/g, '[redacted]')
    .replace(/\bBearer\s+\S+/gi, 'Bearer [redacted]')
    .replace(/(https?:\/\/)[^\s/@]+@/gi, '$1[redacted]@');

  cleaned = stripSafeNetworkErrnoPrefixes(cleaned);

  const hasStackTrace =
    cleaned.includes('Traceback (most recent call last)') ||
    /\n\s*File "[^"]+", line \d+/.test(cleaned) ||
    /\n\s+at\s+\S+/.test(cleaned);
  const hasInternalException =
    /\b(?:sqlite3\.|OperationalError|IntegrityError|DatabaseError|PermissionError|FileNotFoundError|IsADirectoryError|KeyError|AttributeError)\b/i.test(cleaned) ||
    /\[Errno\s+-?\d+\]/i.test(cleaned);
  const hasLocalPath =
    /(?<![:\w])\/(?:app|data|etc|home|opt|proc|root|run|srv|tmp|usr|var|Users|Volumes)\/\S+/.test(cleaned) ||
    /(?<![:\w])\/\S*\.(?:db|sqlite|sqlite3|py|pyc|ts|js|key|pem|env|crt|log|sock|toml|lock)(?:-(?:wal|shm|journal))?\b/i.test(cleaned) ||
    /\b[A-Za-z]:\\[^\s"']+/i.test(cleaned);
  const hasInternalLeak = hasStackTrace || hasInternalException || hasLocalPath;

  if (status >= 500) {
    if (!hasInternalLeak && SAFE_EXACT_5XX_MESSAGES.has(cleaned)) {
      return cleaned;
    }
    if (status === 502 && !hasInternalLeak && SAFE_INTEGRATION_502_PREFIX.test(cleaned)) {
      return cleaned;
    }
    return ENGINE_UNAVAILABLE_MESSAGE;
  }
  if (hasInternalLeak) {
    return 'The request could not be completed.';
  }
  return cleaned;
}

export function sanitizeJobError(detail: unknown): string | null {
  if (detail === undefined || detail === null) return null;
  if (typeof detail === 'string' && !detail.trim()) return null;
  return sanitizeEngineMessage(detail, 400);
}

function sanitizeJobValue(value: unknown, depth = 0): unknown {
  if (depth > 6 || value === null || value === undefined) return value ?? null;
  if (Array.isArray(value)) {
    return value.map((item) => sanitizeJobValue(item, depth + 1));
  }
  if (typeof value === 'object') {
    const out: Record<string, unknown> = {};
    for (const [key, entry] of Object.entries(value as Record<string, unknown>)) {
      if (key === 'lease_token' || key === 'heartbeat_at') continue;
      if ((key === 'error' || key === 'last_error') && entry !== null && entry !== undefined) {
        out[key] = sanitizeJobError(entry);
      } else if (key === 'last_status' && typeof entry === 'string' && entry.startsWith('error:')) {
        out[key] = `error:${sanitizeJobError(entry.slice('error:'.length)) ?? ''}`;
      } else {
        out[key] = sanitizeJobValue(entry, depth + 1);
      }
    }
    return out;
  }
  return value;
}

export function sanitizeJobResult(rawResult: unknown): Record<string, unknown> | null {
  if (rawResult === undefined || rawResult === null) return null;
  let parsed: unknown = rawResult;
  if (typeof rawResult === 'string') {
    const trimmed = rawResult.trim();
    if (!trimmed) return null;
    try {
      parsed = JSON.parse(trimmed) as unknown;
    } catch {
      return null;
    }
  }
  if (!parsed || typeof parsed !== 'object' || Array.isArray(parsed)) {
    return null;
  }
  return sanitizeJobValue(parsed) as Record<string, unknown>;
}

export const GOODREADS_CSV_MAX_BYTES = 10_000_000;
export const GOODREADS_CSV_LIMIT_MESSAGE =
  'CSV or TSV library exports must be 10 MB or smaller (up to 20,000 books). Choose a smaller file and try again.';
export const OPML_MAX_BYTES = 2_000_000;
export const OPML_LIMIT_MESSAGE =
  'OPML files must be 2 MB or smaller (up to 250 feeds). Choose a smaller OPML file and try again.';

export function isPayloadTooLarge(error: unknown): boolean {
  let current: unknown = error;
  for (let depth = 0; depth < 4 && current && typeof current === 'object'; depth++) {
    if ((current as { status?: unknown }).status === 413) return true;
    current = (current as { cause?: unknown }).cause;
  }
  return false;
}

/**
 * Maps caught upstream errors onto HTTP status codes for SvelteKit endpoints
 * and form actions:
 * - `4xx` `EngineError`s pass through unchanged.
 * - `503` `EngineError`s and non-`EngineError` exceptions (e.g. network/timeout
 *   failures) return `503` so clients and boundaries treat engine outages
 *   consistently (previously non-`EngineError`s mapped to `502`).
 * - `passthroughStatus` (such as `501` on optional SSE stream fallback) passes
 *   through when explicitly requested by the route.
 * - Other `5xx` `EngineError`s map to `502`.
 */
export function engineStatus(error: unknown, passthroughStatus?: number): number {
  if (error instanceof EngineError) {
    return error.status < 500 || error.status === passthroughStatus || error.status === 503
      ? error.status
      : 502;
  }
  return 503;
}

function recordResponseVerification(
  response: Response,
  sanitizedMessage: string,
  code?: string
): void {
  const { status } = response;
  if (status === 401) {
    recordEngineVerification('unauthenticated');
    return;
  }
  if (status === 409 && code === 'profile_mismatch') {
    recordEngineVerification('profile_mismatch');
    return;
  }
  if (status === 403 && code === 'must_change_password') {
    recordEngineVerification('must_change_password');
    return;
  }
  if (status >= 500) {
    const cacheControl = response.headers.get('cache-control')?.toLowerCase() ?? '';
    const postAuthError =
      code === 'restore_fence' ||
      Boolean(code?.startsWith('oidc_')) ||
      sanitizedMessage !== ENGINE_UNAVAILABLE_MESSAGE ||
      cacheControl.includes('private');
    recordEngineVerification(postAuthError ? 'authenticated' : 'unavailable');
    return;
  }
  recordEngineVerification('authenticated');
}

export async function engineFetch(
  path: string,
  init?: RequestInit,
  accept = 'application/json',
  timeoutMs = 30_000
): Promise<Response> {
  const timeout = AbortSignal.timeout(timeoutMs);
  const requestHeaders = internalHeaders(init?.headers, accept);
  let response: Response;
  try {
    response = await fetch(`${base}${path}`, {
      ...init,
      headers: requestHeaders,
      signal: init?.signal ? AbortSignal.any([init.signal, timeout]) : timeout
    });
  } catch (error) {
    if (init?.signal?.aborted) throw error;
    recordEngineVerification('unavailable');
    throw new EngineError(ENGINE_UNAVAILABLE_MESSAGE, 503, true);
  }
  if (!response.ok) {
    const payload = (await response.json().catch(() => ({}))) as {
      detail?: unknown;
      code?: unknown;
    };
    if (isServiceAuthMismatchResponse(response.status, response.headers, payload)) {
      throw toServiceAuthMismatchError(path === '/api/sources/opml' ? 'OPML export' : 'engine request');
    }
    const cleanCode = sanitizeEngineCode(payload.code);
    const cleanMessage = sanitizeEngineMessage(payload.detail, response.status);
    recordResponseVerification(response, cleanMessage, cleanCode);
    throw new EngineError(
      cleanMessage,
      response.status,
      parseRetryAfter(response.headers),
      undefined,
      cleanCode
    );
  }
  recordEngineVerification('authenticated');
  return response;
}

const deferredSessionLookups = new WeakMap<object, Promise<'ready' | 'failed'>>();

export async function resolveDeferredSessionUser(
  locals: App.Locals | undefined
): Promise<'ready' | 'failed'> {
  if (!locals || locals.engineUnavailable) return 'ready';
  const verification = currentEngineVerification();
  if (
    verification === 'unauthenticated' ||
    verification === 'profile_mismatch' ||
    verification === 'must_change_password' ||
    verification === 'unavailable'
  ) {
    if (verification === 'unavailable' && !locals.engineUnavailableReason) {
      locals.engineUnavailableReason = currentEngineUnavailableReason() ?? 'unreachable';
    }
    return 'failed';
  }
  if (locals.user) {
    if (locals.user.must_change_password) {
      recordEngineVerification('must_change_password');
      return 'failed';
    }
    return 'ready';
  }
  if (!currentSessionToken()) return 'ready';
  const existing = deferredSessionLookups.get(locals);
  if (existing) return existing;
  const pending = (async (): Promise<'ready' | 'failed'> => {
    try {
      const user = await engine<NonNullable<App.Locals['user']>>('/auth/me');
      locals.user = user;
      if (user.must_change_password) {
        recordEngineVerification('must_change_password');
        return 'failed';
      }
      return 'ready';
    } catch (error) {
      if (!(error instanceof EngineError && error.status === 401)) {
        locals.engineUnavailableReason = isServiceAuthMismatch(error)
          ? SERVICE_AUTH_MISMATCH_CODE
          : 'unreachable';
      }
      return 'failed';
    } finally {
      deferredSessionLookups.delete(locals);
    }
  })();
  deferredSessionLookups.set(locals, pending);
  return pending;
}

export async function engineWithHeaders<T>(
  path: string,
  init?: RequestInit,
  timeoutMs = 30_000,
): Promise<{ data: T; headers: Headers }> {
  const headers = new Headers(init?.headers);
  if (!(init?.body instanceof FormData) && !headers.has('content-type')) {
    headers.set('content-type', 'application/json');
  }
  const response = await engineFetch(
    path,
    { ...init, headers },
    'application/json',
    timeoutMs,
  );
  try {
    const data = (await response.json()) as T;
    return { data, headers: response.headers };
  } catch {
    recordEngineVerification('unavailable');
    throw new EngineError(ENGINE_UNAVAILABLE_MESSAGE, 503, true);
  }
}

export async function engine<T>(path: string, init?: RequestInit, timeoutMs = 30_000): Promise<T> {
  const { data } = await engineWithHeaders<T>(path, init, timeoutMs);
  return data;
}

export async function engineStream(
  path: string,
  init?: RequestInit,
  timeoutMs = LIBRARR_STREAM_TIMEOUT_MS
): Promise<Response> {
  const timeout = AbortSignal.timeout(timeoutMs);
  const signal = init?.signal ? AbortSignal.any([init.signal, timeout]) : timeout;
  const requestHeaders = internalHeaders(init?.headers, 'text/event-stream');
  let response: Response;
  try {
    response = await fetch(`${base}${path}`, {
      ...init,
      headers: requestHeaders,
      signal
    });
  } catch (error) {
    if (init?.signal?.aborted) throw error;
    recordEngineVerification('unavailable');
    throw new EngineError(ENGINE_UNAVAILABLE_MESSAGE, 503, true);
  }
  if (!response.ok) {
    const payload = (await response.json().catch(() => ({}))) as {
      detail?: unknown;
      code?: unknown;
    };
    if (isServiceAuthMismatchResponse(response.status, response.headers, payload)) {
      throw toServiceAuthMismatchError('engine stream');
    }
    const cleanCode = sanitizeEngineCode(payload.code);
    const cleanMessage = sanitizeEngineMessage(payload.detail, response.status);
    recordResponseVerification(response, cleanMessage, cleanCode);
    throw new EngineError(
      cleanMessage,
      response.status,
      parseRetryAfter(response.headers),
      undefined,
      cleanCode
    );
  }
  recordEngineVerification('authenticated');
  if (!response.headers.get('content-type')?.toLowerCase().startsWith('text/event-stream')) {
    await response.body?.cancel();
    throw new EngineError('Engine did not return a Librarr event stream.', 501);
  }
  return response;
}
