import { describe, expect, it, vi } from "vitest";
import {
  createUndoDecisionSubmit,
  isTerminalUndoErrorStatus,
} from "./reader-form-actions";

function runUndoSubmit(
  handler: ReturnType<typeof createUndoDecisionSubmit>,
  formData: FormData,
) {
  return handler({
    formData,
    action: new URL("http://bookward.test/?/undoDecision"),
    formElement: {} as HTMLFormElement,
    submitter: null,
    cancel: vi.fn(),
    controller: new AbortController(),
  } as never);
}

describe("Undo decision form enhancement", () => {
  it("treats HTTP 404 and 409 as terminal stale Undo statuses and 5xx as transient", () => {
    expect(isTerminalUndoErrorStatus(404)).toBe(true);
    expect(isTerminalUndoErrorStatus(409)).toBe(true);
    expect(isTerminalUndoErrorStatus(400)).toBe(false);
    expect(isTerminalUndoErrorStatus(500)).toBe(false);
    expect(isTerminalUndoErrorStatus(502)).toBe(false);
    expect(isTerminalUndoErrorStatus(503)).toBe(false);
    expect(isTerminalUndoErrorStatus(undefined)).toBe(false);
  });

  it("commits optimistic state and clears Undo banner on 200 success", async () => {
    const commit = vi.fn();
    const rollback = vi.fn();
    const clearUndoKey = vi.fn();
    const clearUndoSnapshots = vi.fn();
    const setPending = vi.fn();
    const announceError = vi.fn();
    const update = vi.fn().mockResolvedValue(undefined);

    const submit = createUndoDecisionSubmit({
      key: "undo-12-88",
      setPending,
      startOptimistic: () => ({ commit, rollback }),
      clearUndoKey,
      clearUndoSnapshots,
      announceError,
    });

    const formData = new FormData();
    formData.append("id", "12");
    formData.append("decision_id", "88");

    const callback = await runUndoSubmit(submit, formData);
    await callback!({
      result: {
        type: "success",
        status: 200,
        data: { message: "Decision undone." },
      },
      update,
      action: new URL("http://bookward.test/?/undoDecision"),
      formData,
      formElement: {} as HTMLFormElement,
    } as never);

    expect(setPending).toHaveBeenNthCalledWith(1, "undo-12-88", true);
    expect(setPending).toHaveBeenNthCalledWith(2, "undo-12-88", false);
    expect(update).toHaveBeenCalledWith({ navigate: false });
    expect(commit).toHaveBeenCalledTimes(1);
    expect(rollback).not.toHaveBeenCalled();
    expect(clearUndoKey).toHaveBeenCalledWith("undo-12-88");
    expect(announceError).not.toHaveBeenCalled();
  });

  it.each([404, 409])(
    "rolls back optimistic state and dismisses the Undo banner on terminal HTTP %i failure",
    async (status) => {
      const commit = vi.fn();
      const rollback = vi.fn();
      const clearUndoKey = vi.fn();
      const clearUndoSnapshots = vi.fn();
      const announceError = vi.fn();
      const update = vi.fn().mockResolvedValue(undefined);

      const submit = createUndoDecisionSubmit({
        key: "undo-7-21-8-22",
        setPending: vi.fn(),
        startOptimistic: () => ({ commit, rollback }),
        clearUndoKey,
        clearUndoSnapshots,
        announceError,
      });

      const formData = new FormData();
      formData.append("id", "7");
      formData.append("id", "8");
      formData.append("decision_id", "21");
      formData.append("decision_id", "22");

      const callback = await runUndoSubmit(submit, formData);
      await callback!({
        result: {
          type: "failure",
          status,
          data: { message: "Only the latest decision can be undone" },
        },
        update,
        action: new URL("http://bookward.test/?/undoDecision"),
        formData,
        formElement: {} as HTMLFormElement,
      } as never);

      expect(rollback).toHaveBeenCalledTimes(1);
      expect(commit).not.toHaveBeenCalled();
      expect(clearUndoKey).toHaveBeenCalledWith("undo-7-21-8-22");
      expect(clearUndoSnapshots).toHaveBeenCalledWith([7, 8]);
      expect(update).toHaveBeenCalledWith({ navigate: false });
    },
  );

  it("rolls back optimistic state and dismisses the Undo banner on terminal HTTP 409 error result", async () => {
    const rollback = vi.fn();
    const clearUndoKey = vi.fn();
    const clearUndoSnapshots = vi.fn();
    const announceError = vi.fn();
    const update = vi.fn();

    const submit = createUndoDecisionSubmit({
      key: "undo-15-91",
      setPending: vi.fn(),
      startOptimistic: () => ({ rollback }),
      clearUndoKey,
      clearUndoSnapshots,
      announceError,
    });

    const formData = new FormData();
    formData.append("id", "15");
    formData.append("decision_id", "91");

    const callback = await runUndoSubmit(submit, formData);
    await callback!({
      result: {
        type: "error",
        status: 409,
        error: { message: "Candidate moved since decision." },
      },
      update,
      action: new URL("http://bookward.test/?/undoDecision"),
      formData,
      formElement: {} as HTMLFormElement,
    } as never);

    expect(rollback).toHaveBeenCalledTimes(1);
    expect(clearUndoKey).toHaveBeenCalledWith("undo-15-91");
    expect(clearUndoSnapshots).toHaveBeenCalledWith([15]);
    expect(announceError).toHaveBeenCalledWith(
      "Candidate moved since decision.",
    );
    expect(update).not.toHaveBeenCalled();
  });

  it.each([500, 502, 503])(
    "rolls back optimistic state while keeping the Undo banner mounted on transient HTTP %i failure",
    async (status) => {
      const rollback = vi.fn();
      const clearUndoKey = vi.fn();
      const clearUndoSnapshots = vi.fn();
      const announceError = vi.fn();
      const update = vi.fn().mockResolvedValue(undefined);

      const submit = createUndoDecisionSubmit({
        key: "undo-19-105",
        setPending: vi.fn(),
        startOptimistic: () => ({ rollback }),
        clearUndoKey,
        clearUndoSnapshots,
        announceError,
      });

      const formData = new FormData();
      formData.append("id", "19");
      formData.append("decision_id", "105");

      const callback = await runUndoSubmit(submit, formData);
      await callback!({
        result: {
          type: "failure",
          status,
          data: { message: "Recommendation engine temporarily unavailable." },
        },
        update,
        action: new URL("http://bookward.test/?/undoDecision"),
        formData,
        formElement: {} as HTMLFormElement,
      } as never);

      expect(rollback).toHaveBeenCalledTimes(1);
      expect(clearUndoKey).not.toHaveBeenCalled();
      expect(clearUndoSnapshots).not.toHaveBeenCalled();
      expect(update).toHaveBeenCalledWith({ navigate: false });
    },
  );

  it("rolls back optimistic state and keeps the Undo banner mounted on thrown network errors", async () => {
    const rollback = vi.fn();
    const clearUndoKey = vi.fn();
    const clearUndoSnapshots = vi.fn();
    const announceError = vi.fn();

    const submit = createUndoDecisionSubmit({
      key: "undo-23-114",
      setPending: vi.fn(),
      startOptimistic: () => ({ rollback }),
      clearUndoKey,
      clearUndoSnapshots,
      announceError,
    });

    const formData = new FormData();
    formData.append("id", "23");
    formData.append("decision_id", "114");

    const callback = await runUndoSubmit(submit, formData);
    await callback!({
      result: {
        type: "success",
        status: 200,
      },
      update: vi.fn().mockRejectedValue(new Error("Network connection lost.")),
      action: new URL("http://bookward.test/?/undoDecision"),
      formData,
      formElement: {} as HTMLFormElement,
    } as never);

    expect(rollback).toHaveBeenCalledTimes(1);
    expect(clearUndoKey).not.toHaveBeenCalled();
    expect(clearUndoSnapshots).not.toHaveBeenCalled();
    expect(announceError).toHaveBeenCalledWith("Network connection lost.");
  });

  it("runs prepareFocusHandoff before optimistic mutation and reports failed/terminalConflict outcomes after setPending(false)", async () => {
    const events: string[] = [];
    const submitter = {} as HTMLElement;

    const submit = createUndoDecisionSubmit({
      key: "undo-31-140",
      setPending: (_key, pending) => {
        events.push(`pending:${pending}`);
      },
      startOptimistic: () => {
        events.push("startOptimistic");
        return {
          rollback: () => {
            events.push("rollback");
          },
        };
      },
      clearUndoKey: () => {
        events.push("clearUndoKey");
      },
      clearUndoSnapshots: () => {
        events.push("clearUndoSnapshots");
      },
      announceError: vi.fn(),
      prepareFocusHandoff: ({ ids, submitter: receivedSubmitter }) => {
        expect(ids).toEqual([31]);
        expect(receivedSubmitter).toBe(submitter);
        events.push("prepareFocusHandoff");
        return {
          afterOptimistic: () => {
            events.push("afterOptimistic");
          },
          afterSettled: async ({ failed, terminalConflict }) => {
            events.push(`afterSettled:${failed}:${terminalConflict}`);
          },
        };
      },
    });

    const formData = new FormData();
    formData.append("id", "31");
    formData.append("decision_id", "140");

    const callback = await submit({
      formData,
      action: new URL("http://bookward.test/?/undoDecision"),
      formElement: {} as HTMLFormElement,
      submitter,
      cancel: vi.fn(),
      controller: new AbortController(),
    } as never);

    await callback!({
      result: {
        type: "failure",
        status: 409,
        data: { message: "Only the latest decision can be undone" },
      },
      update: vi.fn().mockResolvedValue(undefined),
      action: new URL("http://bookward.test/?/undoDecision"),
      formData,
      formElement: {} as HTMLFormElement,
    } as never);

    expect(events).toEqual([
      "prepareFocusHandoff",
      "pending:true",
      "startOptimistic",
      "afterOptimistic",
      "rollback",
      "clearUndoSnapshots",
      "clearUndoKey",
      "pending:false",
      "afterSettled:true:true",
    ]);
  });
});
