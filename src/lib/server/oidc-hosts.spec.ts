import { describe, expect, it } from 'vitest';
import {
	normalizeAllowedHost,
	parseAllowedHosts,
	parseAllowedOidcAuthorizationUrl
} from '#lib/server/oidc-hosts.js';

describe('OIDC host normalization and authorization URL validation', () => {
	it('normalizes hostnames consistently with engine security.normalize_allowed_host', () => {
		expect(normalizeAllowedHost('  Keycloak.  ')).toBe('keycloak');
		expect(normalizeAllowedHost('[::1]')).toBe('::1');
		expect(normalizeAllowedHost(' [FD00::1]. ')).toBe('fd00::1');
		expect(normalizeAllowedHost('AUTH.EXAMPLE...')).toBe('auth.example');
		expect(normalizeAllowedHost('')).toBe('');
		expect(normalizeAllowedHost(null)).toBe('');
		expect(normalizeAllowedHost(undefined)).toBe('');
	});

	it('parses comma-separated and iterable allowed host lists', () => {
		expect(parseAllowedHosts(' keycloak , [::1], Authelia. , ')).toEqual(
			new Set(['keycloak', '::1', 'authelia'])
		);
		expect(parseAllowedHosts(['  Keycloak. ', '[fd00::1]'])).toEqual(
			new Set(['keycloak', 'fd00::1'])
		);
		expect(parseAllowedHosts('')).toEqual(new Set());
		expect(parseAllowedHosts(undefined)).toEqual(new Set());
	});

	it('allows HTTPS, loopback HTTP including [::1], and allowlisted HTTP URLs', () => {
		expect(parseAllowedOidcAuthorizationUrl('https://auth.example/authorize', '').href).toBe(
			'https://auth.example/authorize'
		);
		expect(parseAllowedOidcAuthorizationUrl('http://localhost:8080/authorize', '').href).toBe(
			'http://localhost:8080/authorize'
		);
		expect(parseAllowedOidcAuthorizationUrl('http://127.0.0.1:18080/authorize', '').href).toBe(
			'http://127.0.0.1:18080/authorize'
		);
		expect(parseAllowedOidcAuthorizationUrl('http://[::1]:18080/authorize', '').href).toBe(
			'http://[::1]:18080/authorize'
		);
		expect(
			parseAllowedOidcAuthorizationUrl(
				'http://keycloak:8080/realms/main/protocol/openid-connect/auth',
				' KEYCLOAK. , authelia '
			).href
		).toBe('http://keycloak:8080/realms/main/protocol/openid-connect/auth');
		expect(
			parseAllowedOidcAuthorizationUrl('http://[fd00::1]:8080/authorize', '[FD00::1]').href
		).toBe('http://[fd00::1]:8080/authorize');
	});

	it('rejects unallowlisted HTTP, non-HTTP(S) schemes, credentials, port 0, whitespace, and fragments', () => {
		const rejected = [
			'http://auth.example/authorize',
			'http://10.0.0.5:8080/authorize',
			'ftp://localhost/authorize',
			'javascript:alert(1)',
			'https://user:pass@auth.example/authorize',
			'https://user@auth.example/authorize',
			'https://:@auth.example/authorize',
			'http://user:pass@localhost:8080/authorize',
			'https://auth.example/authorize#fragment',
			'https://auth.example/authorize#',
			'http://localhost:0/authorize',
			' https://auth.example/authorize',
			'https://auth.example/authorize ',
			'not-a-url'
		];
		for (const candidate of rejected) {
			expect(() => parseAllowedOidcAuthorizationUrl(candidate, 'keycloak')).toThrow();
		}
	});
});
