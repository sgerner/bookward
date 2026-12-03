export type LinkErrorCode = '1' | 'conflict' | 'expired' | 'rate_limited' | 'unavailable';
export type EnrollErrorCode =
	| '1'
	| 'no_identity'
	| 'mismatch'
	| 'stale_auth'
	| 'expired'
	| 'rate_limited'
	| 'unavailable';

const LINK_ERROR_CODES = new Set<LinkErrorCode>([
	'1',
	'conflict',
	'expired',
	'rate_limited',
	'unavailable'
]);

const ENROLL_ERROR_CODES = new Set<EnrollErrorCode>([
	'1',
	'no_identity',
	'mismatch',
	'stale_auth',
	'expired',
	'rate_limited',
	'unavailable'
]);

export function parseLinkError(raw: string | null): LinkErrorCode | false {
	if (!raw) return false;
	return LINK_ERROR_CODES.has(raw as LinkErrorCode) ? (raw as LinkErrorCode) : '1';
}

export function parseEnrollError(raw: string | null): EnrollErrorCode | false {
	if (!raw) return false;
	return ENROLL_ERROR_CODES.has(raw as EnrollErrorCode) ? (raw as EnrollErrorCode) : '1';
}

export function buildAccountOidcStartHref(
	intent: 'link' | 'enroll',
	profileId: string,
	options: { forcePasswordChange?: boolean; next?: string } = {}
): string {
	const query = new URLSearchParams({
		intent,
		profile_id: profileId
	});
	if (options.forcePasswordChange) {
		query.set('force_password_change', '1');
	}
	if (options.next) {
		query.set('next', options.next);
	}
	return `/auth/oidc/start?${query}`;
}

export function resolveLinkAlert(
	reason: LinkErrorCode | boolean | undefined
): { message: string; tone: 'error' | 'warning' } | null {
	if (!reason) return null;
	switch (reason) {
		case 'conflict':
			return {
				tone: 'error',
				message:
					'This single sign-on identity is already linked to another Bookward account. Sign in with a different provider account.'
			};
		case 'expired':
			return {
				tone: 'error',
				message:
					'The single sign-on link attempt expired or could not be verified. Select Link SSO identity to try again.'
			};
		case 'rate_limited':
			return {
				tone: 'warning',
				message:
					'Too many single sign-on attempts are in progress. Wait a moment before linking again.'
			};
		case 'unavailable':
			return {
				tone: 'error',
				message:
					'Single sign-on is temporarily unavailable because the provider could not be reached or returned an invalid response. Try linking again shortly.'
			};
		default:
			return {
				tone: 'error',
				message:
					'Single sign-on could not verify that identity for linking. Try again from this page.'
			};
	}
}

export function resolveEnrollAlert(
	reason: EnrollErrorCode | boolean | undefined
): { message: string; tone: 'error' | 'warning' } | null {
	if (!reason) return null;
	switch (reason) {
		case 'mismatch':
			return {
				tone: 'error',
				message:
					'That single sign-on identity is not linked to this account. Confirm using an SSO identity already connected below.'
			};
		case 'no_identity':
			return {
				tone: 'error',
				message:
					'Link a single sign-on identity to this account before confirming enrollment with SSO.'
			};
		case 'stale_auth':
			return {
				tone: 'error',
				message:
					'The SSO provider did not confirm a fresh sign-in (missing or older authentication time). Sign in again at your provider when prompted.'
			};
		case 'expired':
			return {
				tone: 'error',
				message:
					'The single sign-on confirmation expired or could not be verified. Select Confirm with SSO to try again.'
			};
		case 'rate_limited':
			return {
				tone: 'warning',
				message:
					'Too many single sign-on attempts are in progress. Wait a moment before confirming again.'
			};
		case 'unavailable':
			return {
				tone: 'error',
				message:
					'Single sign-on confirmation is temporarily unavailable because the provider could not be reached or returned an invalid response. Try again shortly.'
			};
		default:
			return {
				tone: 'error',
				message:
					'Single sign-on could not be confirmed. Complete a fresh sign-in with your connected SSO account and try again.'
			};
	}
}
