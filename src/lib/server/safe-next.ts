/** Keep post-authentication redirects on this application and bounded for cookies. */
export function safeNext(value: unknown): string {
	const next = typeof value === 'string' ? value : '/';
	if (
		next.length > 2048 ||
		!next.startsWith('/') ||
		next.startsWith('//') ||
		next.startsWith('/\\') ||
		/[\u0000-\u001f\u007f]/.test(next)
	) return '/';

	try {
		const base = 'https://bookward.invalid';
		const target = new URL(next, base);
		if (target.origin !== base) return '/';
		return `${target.pathname}${target.search}${target.hash}`;
	} catch {
		return '/';
	}
}

export function safePostPasswordChangeTarget(value: unknown): string {
	const next = safeNext(value);
	if (
		next === '/login' ||
		next.startsWith('/login?') ||
		next.startsWith('/login/') ||
		next === '/api' ||
		next.startsWith('/api/') ||
		next === '/auth' ||
		next.startsWith('/auth/')
	) {
		return '/';
	}
	return next;
}

export function forcedPasswordLocation(value: unknown): string {
	const next = safePostPasswordChangeTarget(value);
	if (next === '/' || next.startsWith('/account/')) {
		return '/account?force_password_change=1';
	}
	if (next === '/account' || next.startsWith('/account?') || next.startsWith('/account#')) {
		const base = 'https://bookward.invalid';
		const target = new URL(next, base);
		if (target.searchParams.has('next')) {
			const nestedNext = safePostPasswordChangeTarget(target.searchParams.get('next'));
			if (
				nestedNext === '/' ||
				nestedNext === '/account' ||
				nestedNext.startsWith('/account?') ||
				nestedNext.startsWith('/account#') ||
				nestedNext.startsWith('/account/')
			) {
				target.searchParams.delete('next');
			} else {
				target.searchParams.set('next', nestedNext);
			}
		}
		target.searchParams.set('force_password_change', '1');
		return `${target.pathname}?${target.searchParams.toString()}${target.hash}`;
	}
	const query = new URLSearchParams({ force_password_change: '1', next });
	return `/account?${query}`;
}
