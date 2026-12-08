import { redirect } from '@sveltejs/kit';
import type { RequestHandler } from './$types';
import { engine } from '#lib/server/engine.js';
import {
	accountContextFromStartUrl,
	accountLocationWithContext,
	accountOidcStartErrorLocation,
	loginOidcErrorLocation,
	loginOidcStartErrorLocation,
	persistOidcStartCookies
} from '#lib/server/oidc-recovery.js';
import { safeNext } from '#lib/server/safe-next.js';

const env = process.env;
const LOOPBACK_OIDC_HOSTS = new Set(['localhost', '127.0.0.1', '::1']);

function normalizeAllowedHost(value: string | undefined | null): string {
	let host = (value ?? '').trim().toLowerCase();
	while (host.endsWith('.')) {
		host = host.slice(0, -1);
	}
	let start = 0;
	let end = host.length;
	while (start < end && (host[start] === '[' || host[start] === ']')) {
		start += 1;
	}
	while (end > start && (host[end - 1] === '[' || host[end - 1] === ']')) {
		end -= 1;
	}
	return host.slice(start, end);
}

function parseAllowedHosts(raw: string | undefined | null): Set<string> {
	const result = new Set<string>();
	if (!raw) return result;
	for (const item of raw.split(',')) {
		const normalized = normalizeAllowedHost(item);
		if (normalized) {
			result.add(normalized);
		}
	}
	return result;
}

function oidcAllowedHosts(): Set<string> {
	const raw = env.OIDC_ALLOWED_HOSTS?.trim() || env.AFTERWORD_OIDC_ALLOWED_HOSTS?.trim() || '';
	return parseAllowedHosts(raw);
}

function isAllowedAuthorizationUrl(destination: URL, allowedHosts: Set<string>): boolean {
	const normalizedHost = normalizeAllowedHost(destination.hostname);
	if (!normalizedHost || destination.username || destination.password) {
		return false;
	}
	if (destination.protocol === 'https:') {
		return true;
	}
	return (
		destination.protocol === 'http:' &&
		(LOOPBACK_OIDC_HOSTS.has(normalizedHost) || allowedHosts.has(normalizedHost))
	);
}

export const GET: RequestHandler = async ({ url, cookies, locals }) => {
	const rawIntent = url.searchParams.get('intent');
	const intent = rawIntent === 'link' || rawIntent === 'enroll' ? rawIntent : 'login';
	const prompt =
		intent === 'login' && url.searchParams.get('prompt') === 'select_account'
			? 'select_account'
			: null;
	const next = intent === 'login' ? safeNext(url.searchParams.get('next')) : '/';
	const accountContext = accountContextFromStartUrl(url, locals?.user?.must_change_password);
	const startQuery = new URLSearchParams({ intent });
	if (prompt) startQuery.set('prompt', prompt);
	let result: { authorization_url: string; csrf: string };
	try {
		result = await engine<{ authorization_url: string; csrf: string }>(
			`/auth/oidc/start?${startQuery}`
		);
	} catch (error) {
		if (intent === 'login') throw redirect(303, loginOidcStartErrorLocation(error, next));
		throw redirect(303, accountOidcStartErrorLocation(intent, error, accountContext));
	}
	let destination: URL;
	try {
		destination = new URL(result.authorization_url);
		if (!isAllowedAuthorizationUrl(destination, oidcAllowedHosts())) {
			throw new Error('The SSO provider returned an insecure authorization URL.');
		}
	} catch {
		if (intent === 'login') throw redirect(303, loginOidcErrorLocation('sso', next));
		throw redirect(
			303,
			intent === 'enroll' && accountContext.enrollTarget === '/admin' && !accountContext.forcePasswordChange
				? '/admin?enroll_error=unavailable'
				: accountLocationWithContext(
						intent === 'enroll' ? { enroll_error: 'unavailable' } : { link_error: 'unavailable' },
						accountContext
					)
		);
	}
	persistOidcStartCookies({
		cookies,
		url,
		csrf: result.csrf,
		intent,
		next,
		context: accountContext
	});
	throw redirect(302, destination.toString(), { external: true });
};
