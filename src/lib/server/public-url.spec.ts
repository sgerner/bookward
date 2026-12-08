import { describe, expect, it } from 'vitest';
import { buildSetupLinkUrl, isLoopbackHostname, resolvePublicOrigin } from './public-url.js';

describe('public-url helpers', () => {
	it('prefers AFTERWORD_PUBLIC_URL when valid and strips path/trailing slash', () => {
		const reqUrl = new URL('http://127.0.0.1:3000/admin');
		const info = resolvePublicOrigin(reqUrl, {
			AFTERWORD_PUBLIC_URL: 'https://books.example.com/nested/'
		});
		expect(info).toEqual({
			origin: 'https://books.example.com',
			configured: true,
			isLocalhost: false
		});

		const built = buildSetupLinkUrl('abc-123_XYZ', reqUrl, {
			AFTERWORD_PUBLIC_URL: 'https://books.example.com/'
		});
		expect(built).toEqual({
			url: 'https://books.example.com/setup-password/abc-123_XYZ',
			origin: 'https://books.example.com',
			isLocalhost: false
		});
	});

	it('falls back to request origin when AFTERWORD_PUBLIC_URL is unset or malformed and flags loopback hosts', () => {
		const localhostUrl = new URL('http://localhost:5173/admin');
		expect(resolvePublicOrigin(localhostUrl, {})).toEqual({
			origin: 'http://localhost:5173',
			configured: false,
			isLocalhost: true
		});
		expect(resolvePublicOrigin(localhostUrl, { AFTERWORD_PUBLIC_URL: 'not-a-url' })).toEqual({
			origin: 'http://localhost:5173',
			configured: false,
			isLocalhost: true
		});

		expect(isLoopbackHostname('localhost')).toBe(true);
		expect(isLoopbackHostname('sub.localhost')).toBe(true);
		expect(isLoopbackHostname('127.0.0.1')).toBe(true);
		expect(isLoopbackHostname('127.0.1.1')).toBe(true);
		expect(isLoopbackHostname('::1')).toBe(true);
		expect(isLoopbackHostname('[::1]')).toBe(true);
		expect(isLoopbackHostname('0.0.0.0')).toBe(true);
		expect(isLoopbackHostname('books.home.arpa')).toBe(false);
	});
});
