export type OidcInfrastructureErrorCode =
	| 'callback_https'
	| 'issuer_https'
	| 'misconfigured'
	| 'provider_error'
	| 'unavailable';

export type LoginOidcErrorCode =
	| 'sso'
	| 'unlinked'
	| 'disabled'
	| 'expired'
	| 'rate_limited'
	| OidcInfrastructureErrorCode;

export type LinkErrorCode =
	| '1'
	| 'conflict'
	| 'expired'
	| 'rate_limited'
	| OidcInfrastructureErrorCode;

export type EnrollErrorCode =
	| '1'
	| 'no_identity'
	| 'mismatch'
	| 'stale_auth'
	| 'expired'
	| 'rate_limited'
	| OidcInfrastructureErrorCode;

const LOGIN_OIDC_ERROR_CODES = new Set<LoginOidcErrorCode>([
	'sso',
	'unlinked',
	'disabled',
	'expired',
	'rate_limited',
	'callback_https',
	'issuer_https',
	'misconfigured',
	'provider_error',
	'unavailable'
]);

const LINK_ERROR_CODES = new Set<LinkErrorCode>([
	'1',
	'conflict',
	'expired',
	'rate_limited',
	'callback_https',
	'issuer_https',
	'misconfigured',
	'provider_error',
	'unavailable'
]);

const ENROLL_ERROR_CODES = new Set<EnrollErrorCode>([
	'1',
	'no_identity',
	'mismatch',
	'stale_auth',
	'expired',
	'rate_limited',
	'callback_https',
	'issuer_https',
	'misconfigured',
	'provider_error',
	'unavailable'
]);

export function parseLoginOidcError(raw: string | null): LoginOidcErrorCode | false {
	const cleaned = raw?.trim();
	if (!cleaned) return false;
	return LOGIN_OIDC_ERROR_CODES.has(cleaned as LoginOidcErrorCode)
		? (cleaned as LoginOidcErrorCode)
		: 'sso';
}

export function parseLinkError(raw: string | null): LinkErrorCode | false {
	const cleaned = raw?.trim();
	if (!cleaned) return false;
	return LINK_ERROR_CODES.has(cleaned as LinkErrorCode) ? (cleaned as LinkErrorCode) : '1';
}

export function parseEnrollError(raw: string | null): EnrollErrorCode | false {
	const cleaned = raw?.trim();
	if (!cleaned) return false;
	return ENROLL_ERROR_CODES.has(cleaned as EnrollErrorCode) ? (cleaned as EnrollErrorCode) : '1';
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

export function resolveLoginOidcAlert(
	reason: LoginOidcErrorCode | boolean | undefined
): { message: string; tone: 'error' | 'warning' } | null {
	if (!reason) return null;
	switch (reason) {
		case 'disabled':
			return {
				tone: 'error',
				message: 'This account is disabled. Contact an administrator to restore access.'
			};
		case 'unlinked':
			return {
				tone: 'error',
				message:
					'This SSO identity is not linked yet. Sign in with your local account and link it from Account settings.'
			};
		case 'callback_https':
			return {
				tone: 'error',
				message:
					'The SSO callback URL must use HTTPS. Update AFTERWORD_PUBLIC_URL or set OIDC_REDIRECT_URI to an https:// URL, or sign in below with your local password.'
			};
		case 'issuer_https':
			return {
				tone: 'error',
				message:
					'The configured SSO issuer must use HTTPS. Update OIDC_ISSUER to an https:// URL, or sign in below with your local password.'
			};
		case 'misconfigured':
			return {
				tone: 'error',
				message:
					'Single sign-on is misconfigured on this server. Check your OIDC_* settings, or sign in below with your local password.'
			};
		case 'provider_error':
			return {
				tone: 'error',
				message:
					'The SSO provider returned an invalid discovery, token, or key response. Verify your OIDC_ISSUER and client credentials, or sign in below with your local password.'
			};
		case 'unavailable':
			return {
				tone: 'error',
				message:
					'Single sign-on is temporarily unavailable because the provider could not be reached. Try again shortly, or sign in below with your local password.'
			};
		case 'expired':
			return {
				tone: 'error',
				message:
					'The single sign-on attempt expired or could not be verified. Try again, or sign in below with your local password.'
			};
		case 'rate_limited':
			return {
				tone: 'warning',
				message:
					'Too many single sign-on attempts are in progress. Wait a moment before trying again, or sign in below with your local password.'
			};
		default:
			return {
				tone: 'error',
				message: 'Single sign-on could not be completed. Try again or use your username and password.'
			};
	}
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
		case 'callback_https':
			return {
				tone: 'error',
				message:
					'The SSO callback URL must use HTTPS. Update AFTERWORD_PUBLIC_URL or set OIDC_REDIRECT_URI to an https:// URL before linking single sign-on.'
			};
		case 'issuer_https':
			return {
				tone: 'error',
				message:
					'The configured SSO issuer must use HTTPS. Update OIDC_ISSUER to an https:// URL before linking single sign-on.'
			};
		case 'misconfigured':
			return {
				tone: 'error',
				message:
					'Single sign-on is misconfigured on this server. Check your OIDC_* settings before linking an identity.'
			};
		case 'provider_error':
			return {
				tone: 'error',
				message:
					'The SSO provider returned an invalid discovery, token, or key response. Verify your OIDC_ISSUER and client credentials before linking again.'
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
	reason: EnrollErrorCode | boolean | undefined,
	surface: 'account' | 'admin' = 'account'
): { message: string; tone: 'error' | 'warning' } | null {
	if (!reason) return null;
	switch (reason) {
		case 'mismatch':
			return {
				tone: 'error',
				message:
					surface === 'admin'
						? 'That single sign-on identity is not linked to this account. Confirm using your connected SSO account.'
						: 'That single sign-on identity is not linked to this account. Confirm using an SSO identity already connected below.'
			};
		case 'no_identity':
			return {
				tone: 'error',
				message:
					surface === 'admin'
						? 'Link a single sign-on identity in Account settings before confirming with SSO.'
						: 'Link a single sign-on identity to this account before confirming enrollment with SSO.'
			};
		case 'stale_auth':
			return {
				tone: 'error',
				message:
					surface === 'admin'
						? 'The SSO provider did not confirm a fresh sign-in. Sign in again at your provider when prompted.'
						: 'The SSO provider did not confirm a fresh sign-in (missing or older authentication time). Sign in again at your provider when prompted.'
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
		case 'callback_https':
			return {
				tone: 'error',
				message:
					'The SSO callback URL must use HTTPS. Update AFTERWORD_PUBLIC_URL or set OIDC_REDIRECT_URI to an https:// URL before confirming with SSO.'
			};
		case 'issuer_https':
			return {
				tone: 'error',
				message:
					'The configured SSO issuer must use HTTPS. Update OIDC_ISSUER to an https:// URL before confirming with SSO.'
			};
		case 'misconfigured':
			return {
				tone: 'error',
				message:
					'Single sign-on is misconfigured on this server. Check your OIDC_* settings before confirming with SSO.'
			};
		case 'provider_error':
			return {
				tone: 'error',
				message:
					'The SSO provider returned an invalid discovery, token, or key response. Verify your OIDC_ISSUER and client credentials before confirming again.'
			};
		case 'unavailable':
			return {
				tone: 'error',
				message:
					surface === 'admin'
						? 'Single sign-on confirmation is temporarily unavailable. Try again shortly.'
						: 'Single sign-on confirmation is temporarily unavailable because the provider could not be reached or returned an invalid response. Try again shortly.'
			};
		default:
			return {
				tone: 'error',
				message:
					'Single sign-on could not be confirmed. Complete a fresh sign-in with your connected SSO account and try again.'
			};
	}
}
