type VisibilityCallback = () => void;

const pendingCallbacks = new Map<Element, VisibilityCallback>();
let sharedObserver: IntersectionObserver | null = null;

function disconnectWhenIdle() {
	if (pendingCallbacks.size > 0 || !sharedObserver) return;
	sharedObserver.disconnect();
	sharedObserver = null;
}

function getObserver(): IntersectionObserver | null {
	if (sharedObserver) return sharedObserver;
	if (typeof IntersectionObserver === 'undefined') return null;

	const observer = new IntersectionObserver(
		(entries) => {
			for (const entry of entries) {
				if (sharedObserver !== observer) return;
				if (!entry.isIntersecting) continue;
				const callback = pendingCallbacks.get(entry.target);
				if (!callback) continue;

				pendingCallbacks.delete(entry.target);
				observer.unobserve(entry.target);
				disconnectWhenIdle();
				callback();
			}
		},
		{ threshold: 0.25 },
	);
	sharedObserver = observer;
	return observer;
}

/** Observe a node once and share the observer with other once-visible actions. */
export function onceVisible(node: Element, onVisible: VisibilityCallback) {
	let callback = onVisible;
	const observer = getObserver();

	if (!observer) {
		onVisible();
		return {
			update() {},
			destroy() {},
		};
	}

	pendingCallbacks.set(node, () => callback());
	observer.observe(node);

	return {
		update(next: VisibilityCallback) {
			callback = next;
		},
		destroy() {
			if (!pendingCallbacks.delete(node)) return;
			sharedObserver?.unobserve(node);
			disconnectWhenIdle();
		},
	};
}
