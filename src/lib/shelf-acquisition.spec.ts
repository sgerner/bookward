import { describe, expect, it } from "vitest";
import {
  computeShelfAuditSummary,
  matchesCopyConditionFilter,
  matchesInventoryStatusFilter,
  normalizeCopyCondition,
  normalizeInventoryStatus,
  normalizeLastVerifiedAt,
  parseCopyConditionPayload,
  parseInventoryStatusPayload,
  parseLastVerifiedAtPayload,
  todayUtcIsoDate,
} from "./shelf-acquisition.js";

describe("shelf verification and copy condition helpers", () => {
  it("validates and normalizes copy_condition values", () => {
    expect(parseCopyConditionPayload("Fine")).toEqual({ ok: true, value: "fine" });
    expect(parseCopyConditionPayload("  WORN ")).toEqual({
      ok: true,
      value: "worn",
    });
    expect(parseCopyConditionPayload("")).toEqual({ ok: true, value: null });
    expect(parseCopyConditionPayload(null)).toEqual({ ok: true, value: null });
    expect(parseCopyConditionPayload("mint").ok).toBe(false);
    expect(parseCopyConditionPayload(123).ok).toBe(false);

    expect(normalizeCopyCondition("Damaged")).toBe("damaged");
    expect(normalizeCopyCondition("mint")).toBeNull();
  });

  it("validates and normalizes inventory_status values", () => {
    expect(parseInventoryStatusPayload("Present")).toEqual({
      ok: true,
      value: "present",
    });
    expect(parseInventoryStatusPayload(" MISSING ")).toEqual({
      ok: true,
      value: "missing",
    });
    expect(parseInventoryStatusPayload("")).toEqual({ ok: true, value: null });
    expect(parseInventoryStatusPayload(null)).toEqual({
      ok: true,
      value: null,
    });
    expect(parseInventoryStatusPayload("lost").ok).toBe(false);
    expect(parseInventoryStatusPayload(true).ok).toBe(false);

    expect(normalizeInventoryStatus("present")).toBe("present");
    expect(normalizeInventoryStatus("unknown")).toBeNull();
  });

  it("validates strict YYYY-MM-DD last_verified_at dates", () => {
    expect(parseLastVerifiedAtPayload("2026-12-22")).toEqual({
      ok: true,
      value: "2026-12-22",
    });
    expect(parseLastVerifiedAtPayload("  ")).toEqual({ ok: true, value: null });
    expect(parseLastVerifiedAtPayload(null)).toEqual({ ok: true, value: null });
    expect(parseLastVerifiedAtPayload("2026-12").ok).toBe(false);
    expect(parseLastVerifiedAtPayload("2026").ok).toBe(false);
    expect(parseLastVerifiedAtPayload("2026-02-30").ok).toBe(false);
    expect(parseLastVerifiedAtPayload(20261222).ok).toBe(false);

    expect(normalizeLastVerifiedAt("2026-12-22")).toBe("2026-12-22");
    expect(normalizeLastVerifiedAt("2026-12")).toBeNull();
    expect(todayUtcIsoDate(new Date("2026-12-22T23:59:59.000Z"))).toBe(
      "2026-12-22",
    );
  });

  it("matches inventory status and copy condition filters and computes shelf audit summaries", () => {
    expect(matchesInventoryStatusFilter(null, "all")).toBe(true);
    expect(matchesInventoryStatusFilter(null, "unverified")).toBe(true);
    expect(matchesInventoryStatusFilter("present", "unverified")).toBe(false);
    expect(matchesInventoryStatusFilter("present", "present")).toBe(true);
    expect(matchesInventoryStatusFilter("missing", "missing")).toBe(true);
    expect(matchesInventoryStatusFilter("present", "missing")).toBe(false);

    expect(matchesCopyConditionFilter("fine", "")).toBe(true);
    expect(matchesCopyConditionFilter("fine", "fine")).toBe(true);
    expect(matchesCopyConditionFilter("worn", "fine")).toBe(false);
    expect(matchesCopyConditionFilter(null, "fine")).toBe(false);

    expect(
      computeShelfAuditSummary([
        { inventory_status: "present" },
        { inventory_status: "present" },
        { inventory_status: "missing" },
        { inventory_status: null },
        { inventory_status: undefined },
      ]),
    ).toEqual({
      total: 5,
      present: 2,
      unverified: 2,
      missing: 1,
    });
  });
});
