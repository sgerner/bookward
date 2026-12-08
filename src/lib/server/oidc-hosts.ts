export const LOOPBACK_OIDC_HOSTS: ReadonlySet<string> = new Set([
	'localhost',
	'127.0.0.1',
	'::1'
]);

/**
 * Normalize an allowlisted host or URL hostname to match the engine's
 * `normalize_allowed_host` policy: trim whitespace, lowercase, strip trailing
 * dots, and strip surrounding IPv6 brackets.
 */
export function normalizeAllowedHost(value: unknown): string {
	return String(value ?? '')
		.trim()
		.toLowerCase()
		.replace(/\.+$/, '')
		.replace(/^[\[\]]+|[\[\]]+$/g, '');
}

/**
 * Parse a comma-separated string or iterable of allowed hosts into a normalized
 * set, matching the engine's `parse_allowed_hosts` helper.
 */
export function parseAllowedHosts(raw: Iterable<string> | string | null | undefined): Set<string> {
	if (raw == null) return new Set();
	const items = typeof raw === 'string' ? raw.split(',') : raw;
	const result = new Set<string>();
	for (const item of items) {
		const normalized = normalizeAllowedHost(item);
		if (normalized) result.add(normalized);
	}
	return result;
}

/**
 * Parse and validate an OIDC authorization redirect URL against HTTPS, loopback
 * HTTP (`localhost`, `127.0.0.1`, `::1`), and `OIDC_ALLOWED_HOSTS`.
 *
 * Rejects non-HTTP(S) schemes, whitespace, embedded credentials, port 0, and
 * URL fragments.
 */
export function parseAllowedOidcAuthorizationUrl(
	rawUrl: string,
	allowedHostsRaw: Iterable<string> | string | null | undefined =
		process.env.OIDC_ALLOWED_HOSTS ?? process.env.AFTERWORD_OIDC_ALLOWED_HOSTS
): URL {
	if (
		typeof rawUrl !== 'string' ||
		!rawUrl ||
		/\s/.test(rawUrl) ||
		rawUrl.includes('#')
	) {
		throw new Error('The SSO provider returned an insecure authorization URL.');
	}
	const destination = new URL(rawUrl);
	if (
		(destination.protocol !== 'https:' && destination.protocol !== 'http:') ||
		destination.username !== '' ||
		destination.password !== '' ||
		/^https?:\/\/[^/?#]*@/.test(rawUrl) ||
		destination.port === '0'
	) {
		throw new Error('The SSO provider returned an insecure authorization URL.');
	}
	const host = normalizeAllowedHost(destination.hostname);
	if (!host) {
		throw new Error('The SSO provider returned an insecure authorization URL.');
	}
	if (destination.protocol === 'https:') {
		return destination;
	}
	const allowed = parseAllowedHosts(allowedHostsRaw);
	if (LOOPBACK_OIDC_HOSTS.has(host) || allowed.has(host)) {
		return destination;
	}
	throw new Error('The SSO provider returned an insecure authorization URL.');
}
