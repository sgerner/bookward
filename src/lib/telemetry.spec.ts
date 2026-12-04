import { describe, expect, it, vi } from "vitest";
import { createTelemetryClient } from "./telemetry";

describe("recommendation telemetry client", () => {
  it("batches events with stable idempotency keys", async () => {
    const fetchMock = vi.fn().mockResolvedValue(new Response(null, { status: 202 }));
    let eventNumber = 0;
    const client = createTelemetryClient({
      fetchImpl: fetchMock,
      randomUUID: () => `fixed-event-id-${++eventNumber}`,
      flushDelayMs: 60_000,
    });
    client.enqueue({ candidate_id: 7, event_type: "visible", run_id: "run-1234" });
    client.enqueue({ candidate_id: 8, event_type: "detail_open", run_id: "run-1234" });
    await client.flush();

    expect(fetchMock).toHaveBeenCalledTimes(1);
    const request = fetchMock.mock.calls[0][1] as RequestInit;
    expect(request.method).toBe("POST");
    expect(JSON.parse(String(request.body))).toEqual({
      events: [
        {
          candidate_id: 7,
          event_type: "visible",
          run_id: "run-1234",
          event_key: "ui-fixed-event-id-1",
          source: "ui",
        },
        {
          candidate_id: 8,
          event_type: "detail_open",
          run_id: "run-1234",
          event_key: "ui-fixed-event-id-2",
          source: "ui",
        },
      ],
    });
    client.destroy();
  });

  it("uses sendBeacon for page-exit flushes and tolerates transport failure", async () => {
    const fetchMock = vi.fn().mockRejectedValue(new Error("offline"));
    const beaconMock = vi.fn().mockReturnValue(true);
    const client = createTelemetryClient({
      fetchImpl: fetchMock,
      beaconImpl: beaconMock,
      randomUUID: () => "beacon-event-id",
      flushDelayMs: 60_000,
    });
    client.enqueue({ candidate_id: 7, event_type: "source_open" });
    await expect(client.flush({ beacon: true })).resolves.toBeUndefined();
    expect(beaconMock).toHaveBeenCalledTimes(1);
    expect(fetchMock).not.toHaveBeenCalled();
    client.enqueue({ candidate_id: 7, event_type: "detail_open" });
    await expect(client.flush()).resolves.toBeUndefined();
    expect(fetchMock).toHaveBeenCalledTimes(1);
    client.destroy();
  });

  it("drops malformed client-side events without throwing", async () => {
    const fetchMock = vi.fn();
    const client = createTelemetryClient({ fetchImpl: fetchMock, flushDelayMs: 60_000 });
    client.enqueue({ candidate_id: 0, event_type: "visible" });
    await client.flush();
    expect(fetchMock).not.toHaveBeenCalled();
    client.destroy();
  });

  it("emits visible events only when discovery tracking is enabled and shares one observer", async () => {
    const { observeRecommendationVisibility } = await import("./telemetry");
    const instances: FakeObserver[] = [];
    const observed: HTMLElement[] = [];
    const unobserved: HTMLElement[] = [];
    const disconnectMock = vi.fn();
    class FakeObserver {
      readonly callback: IntersectionObserverCallback;
      constructor(cb: IntersectionObserverCallback) {
        this.callback = cb;
        instances.push(this);
      }
      observe(target: Element) {
        observed.push(target as HTMLElement);
      }
      unobserve(target: Element) {
        unobserved.push(target as HTMLElement);
      }
      disconnect() {
        disconnectMock();
      }
      trigger(target: Element, isIntersecting = true) {
        this.callback(
          [{ target, isIntersecting } as IntersectionObserverEntry],
          this as unknown as IntersectionObserver,
        );
      }
    }
    vi.stubGlobal("IntersectionObserver", FakeObserver);
    try {
      const visibleIds: number[] = [];
      const shortlistNode = {} as HTMLElement;
      const secondDiscoverNode = {} as HTMLElement;
      const shortlistAction = observeRecommendationVisibility(shortlistNode, {
        candidateId: 42,
        enabled: false,
        onVisible: (id) => visibleIds.push(id),
      });
      expect(instances).toHaveLength(0);
      expect(observed).toHaveLength(0);
      expect(visibleIds).toEqual([]);

      // Switching the card to discover and adding a second discover card shares one observer.
      shortlistAction.update({
        candidateId: 42,
        enabled: true,
        onVisible: (id) => visibleIds.push(id),
      });
      const secondAction = observeRecommendationVisibility(secondDiscoverNode, {
        candidateId: 99,
        enabled: true,
        onVisible: (id) => visibleIds.push(id),
      });
      expect(instances).toHaveLength(1);
      expect(observed).toEqual([shortlistNode, secondDiscoverNode]);
      instances[0].trigger(shortlistNode, true);
      instances[0].trigger(shortlistNode, true);
      expect(visibleIds).toEqual([42]);
      expect(unobserved).toEqual([shortlistNode]);
      expect(disconnectMock).toHaveBeenCalledTimes(0);

      const refreshed = {
        candidateId: 42,
        enabled: true,
        runId: "fresh-run",
        onVisible: (id: number) => visibleIds.push(id),
      };
      shortlistAction.update(refreshed);
      instances[0].trigger(shortlistNode, true);
      expect(visibleIds).toEqual([42, 42]);
      shortlistAction.update({ ...refreshed, enabled: false });
      shortlistAction.update(refreshed);
      shortlistAction.update({ ...refreshed, runId: undefined });
      instances[0].trigger(shortlistNode, true);
      expect(visibleIds).toEqual([42, 42]);

      secondAction.destroy();
      expect(unobserved).toEqual([shortlistNode, shortlistNode, secondDiscoverNode]);
      expect(disconnectMock).toHaveBeenCalledTimes(1);
      shortlistAction.destroy();
    } finally {
      vi.unstubAllGlobals();
    }
  });
});
