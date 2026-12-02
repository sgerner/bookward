import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { onceVisible } from './once-visible';

class FakeIntersectionObserver {
	static instances: FakeIntersectionObserver[] = [];
	readonly observed = new Set<Element>();
	readonly unobserved: Element[] = [];
	disconnectCount = 0;

	constructor(
		private readonly callback: IntersectionObserverCallback,
		readonly options?: IntersectionObserverInit,
	) {
		FakeIntersectionObserver.instances.push(this);
	}

	observe(target: Element) {
		this.observed.add(target);
	}

	unobserve(target: Element) {
		this.observed.delete(target);
		this.unobserved.push(target);
	}

	disconnect() {
		this.disconnectCount += 1;
		this.observed.clear();
	}

	trigger(target: Element, isIntersecting: boolean) {
		this.callback(
			[
				{
					target,
					isIntersecting,
					intersectionRatio: isIntersecting ? 1 : 0,
				} as IntersectionObserverEntry,
			],
			this as unknown as IntersectionObserver,
		);
	}
}

function fakeNode() {
	return {} as Element;
}

describe('onceVisible action', () => {
	beforeEach(() => {
		FakeIntersectionObserver.instances = [];
		vi.stubGlobal('IntersectionObserver', FakeIntersectionObserver);
	});

	afterEach(() => {
		vi.unstubAllGlobals();
	});

	it('shares one observer, uses the quarter-visible threshold, and calls each callback once', () => {
		const firstNode = fakeNode();
		const secondNode = fakeNode();
		const firstVisible = vi.fn();
		const updatedFirstVisible = vi.fn();
		const secondVisible = vi.fn();

		const first = onceVisible(firstNode, firstVisible);
		const second = onceVisible(secondNode, secondVisible);
		first.update(updatedFirstVisible);

		const [observer] = FakeIntersectionObserver.instances;
		expect(FakeIntersectionObserver.instances).toHaveLength(1);
		expect(observer.options).toEqual({ threshold: 0.25 });
		expect(observer.observed).toEqual(new Set([firstNode, secondNode]));

		observer.trigger(firstNode, false);
		expect(updatedFirstVisible).not.toHaveBeenCalled();
		expect(observer.observed.has(firstNode)).toBe(true);

		observer.trigger(firstNode, true);
		observer.trigger(firstNode, true);
		expect(firstVisible).not.toHaveBeenCalled();
		expect(updatedFirstVisible).toHaveBeenCalledTimes(1);
		expect(observer.unobserved).toContain(firstNode);
		expect(observer.disconnectCount).toBe(0);

		observer.trigger(secondNode, true);
		expect(secondVisible).toHaveBeenCalledTimes(1);
		expect(observer.disconnectCount).toBe(1);
	});

	it('unobserves a destroyed node and disconnects after the last action is destroyed', () => {
		const firstNode = fakeNode();
		const secondNode = fakeNode();
		const firstVisible = vi.fn();
		const secondVisible = vi.fn();
		const first = onceVisible(firstNode, firstVisible);
		const second = onceVisible(secondNode, secondVisible);
		const [observer] = FakeIntersectionObserver.instances;

		first.destroy();
		observer.trigger(firstNode, true);
		expect(firstVisible).not.toHaveBeenCalled();
		expect(observer.disconnectCount).toBe(0);

		second.destroy();
		expect(secondVisible).not.toHaveBeenCalled();
		expect(observer.unobserved).toEqual([firstNode, secondNode]);
		expect(observer.disconnectCount).toBe(1);
	});

	it('ignores queued entries from an observer that was replaced after teardown', () => {
		const node = fakeNode();
		const oldVisible = vi.fn();
		const newVisible = vi.fn();
		const oldAction = onceVisible(node, oldVisible);
		const [oldObserver] = FakeIntersectionObserver.instances;

		oldAction.destroy();
		const newAction = onceVisible(node, newVisible);
		const [, newObserver] = FakeIntersectionObserver.instances;

		oldObserver.trigger(node, true);
		expect(oldVisible).not.toHaveBeenCalled();
		expect(newVisible).not.toHaveBeenCalled();

		newObserver.trigger(node, true);
		expect(newVisible).toHaveBeenCalledTimes(1);
	});

	it('marks the node visible immediately when IntersectionObserver is unavailable', () => {
		vi.stubGlobal('IntersectionObserver', undefined);
		const onVisible = vi.fn();

		const action = onceVisible(fakeNode(), onVisible);

		expect(onVisible).toHaveBeenCalledTimes(1);
		action.destroy();
		expect(FakeIntersectionObserver.instances).toHaveLength(0);
	});
});
