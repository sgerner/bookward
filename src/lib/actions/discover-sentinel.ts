export type DiscoverSentinelOptions = {
	enabled: boolean;
	loading: boolean;
	error: string;
	resetKey?: string | number;
	root?: Element | null;
	onIntersect: () => void;
};

function isScrollableRoot(element: Element): boolean {
	if (typeof getComputedStyle !== 'function') return false;
	const overflowY = getComputedStyle(element).overflowY;
	return overflowY === 'auto' || overflowY === 'scroll';
}

function resolveObserverRoot(
	node: HTMLElement,
	explicitRoot: Element | null | undefined
): Element | null {
	if (explicitRoot !== undefined) {
		if (!explicitRoot) return null;
		return typeof getComputedStyle === 'function' && 'style' in explicitRoot
			? isScrollableRoot(explicitRoot)
				? explicitRoot
				: null
			: explicitRoot;
	}
	const mainAncestor = typeof node.closest === 'function' ? node.closest('main') : null;
	if (mainAncestor && isScrollableRoot(mainAncestor)) {
		return mainAncestor;
	}
	return null;
}

export function discoverSentinel(node: HTMLElement, initial: DiscoverSentinelOptions) {
	let options = initial;
	let currentResetKey = initial.resetKey;
	let currentRoot: Element | null = null;
	let observer: IntersectionObserver | null = null;

	function disconnect() {
		observer?.disconnect();
		observer = null;
	}

	function sync() {
		const shouldObserve =
			options.enabled &&
			!options.loading &&
			!options.error &&
			typeof IntersectionObserver !== 'undefined';
		if (!shouldObserve) {
			disconnect();
			return;
		}
		const nextRoot = resolveObserverRoot(node, options.root);
		if (observer && nextRoot !== currentRoot) {
			disconnect();
		}
		if (observer) return;
		currentRoot = nextRoot;
		observer = new IntersectionObserver(
			(entries) => {
				if (
					entries.some((entry) => entry.isIntersecting) &&
					options.enabled &&
					!options.loading &&
					!options.error
				) {
					options.onIntersect();
				}
			},
			nextRoot ? { root: nextRoot, rootMargin: '240px 0px' } : { rootMargin: '240px 0px' }
		);
		observer.observe(node);
	}

	const onWindowResize = () => {
		if (!observer) return;
		const nextRoot = resolveObserverRoot(node, options.root);
		if (nextRoot !== currentRoot) {
			disconnect();
			sync();
		}
	};

	if (typeof window !== 'undefined' && typeof window.addEventListener === 'function') {
		window.addEventListener('resize', onWindowResize);
	}

	sync();

	return {
		update(next: DiscoverSentinelOptions) {
			const resetChanged = next.resetKey !== currentResetKey;
			options = next;
			currentResetKey = next.resetKey;
			if (resetChanged) {
				disconnect();
			}
			sync();
		},
		destroy() {
			if (typeof window !== 'undefined' && typeof window.removeEventListener === 'function') {
				window.removeEventListener('resize', onWindowResize);
			}
			disconnect();
		}
	};
}
