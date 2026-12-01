export const REDUCED_MOTION_QUERY = '(prefers-reduced-motion: reduce)';

export type MatchMediaTarget = Pick<Window, 'matchMedia'> | null | undefined;

export function prefersReducedMotion(win?: MatchMediaTarget): boolean {
	const target = win === undefined ? (typeof window !== 'undefined' ? window : null) : win;
	if (!target || typeof target.matchMedia !== 'function') return false;
	try {
		return Boolean(target.matchMedia(REDUCED_MOTION_QUERY)?.matches);
	} catch {
		return false;
	}
}

export function motionDuration(duration: number, win?: MatchMediaTarget): number {
	return prefersReducedMotion(win) ? 0 : duration;
}

export function motionDelay(index: number, step = 36, max = 180, win?: MatchMediaTarget): number {
	return motionDuration(Math.min(index * step, max), win);
}

export function motionScrollBehavior(win?: MatchMediaTarget): ScrollBehavior {
	return prefersReducedMotion(win) ? 'auto' : 'smooth';
}
