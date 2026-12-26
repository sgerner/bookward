import { describe, expect, it } from "vitest";
import {
  computeShelfAuditSummary,
  matchesCopyConditionFilter,
  matchesInventoryStatusFilter,
  normalizeCopyCondition,
  normalizeDeaccessionedAt,
  normalizeDisposalProceeds,
  normalizeDispositionStatus,
  normalizeInventoryStatus,
  normalizeLastVerifiedAt,
  normalizeReplacementValue,
  parseCopyConditionPayload,
  parseDeaccessionedAtPayload,
  parseDisposalProceedsPayload,
  parseDispositionStatusPayload,
  parseInventoryStatusPayload,
  parseLastVerifiedAtPayload,
  parseReplacementValuePayload,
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

  it("validates disposition and replacement fields and excludes deaccessioned copies from shelf audit", () => {
    expect(parseDispositionStatusPayload("Sold")).toEqual({
      ok: true,
      value: "sold",
    });
    expect(parseDispositionStatusPayload("  GIFTED ")).toEqual({
      ok: true,
      value: "gifted",
    });
    expect(parseDispositionStatusPayload("").ok).toBe(true);
    expect(parseDispositionStatusPayload("borrowed").ok).toBe(false);
    expect(normalizeDispositionStatus("Donated")).toBe("donated");
    expect(normalizeDispositionStatus("unknown")).toBeNull();

    expect(parseDeaccessionedAtPayload("2026-05-01")).toEqual({
      ok: true,
      value: "2026-05-01",
    });
    expect(parseDeaccessionedAtPayload("2026-05")).toEqual({
      ok: true,
      value: "2026-05",
    });
    expect(parseDeaccessionedAtPayload("2026")).toEqual({
      ok: true,
      value: "2026",
    });
    expect(parseDeaccessionedAtPayload("2026-02-30").ok).toBe(false);
    expect(normalizeDeaccessionedAt("2026-05")).toBe("2026-05");

    expect(parseReplacementValuePayload(" $65.00 ")).toEqual({
      ok: true,
      value: "$65.00",
    });
    expect(normalizeReplacementValue(" €40 ")).toBe("€40");
    expect(parseDisposalProceedsPayload(" $12.50 ")).toEqual({
      ok: true,
      value: "$12.50",
    });
    expect(normalizeDisposalProceeds(" $10 ")).toBe("$10");

    // Deaccessioned items are excluded from shelf audit totals and missing counts.
    expect(
      computeShelfAuditSummary([
        { inventory_status: "present", disposition_status: null },
        { inventory_status: "missing", disposition_status: null },
        { inventory_status: "missing", disposition_status: "sold" },
        { inventory_status: null, disposition_status: "donated" },
      ]),
    ).toEqual({
      total: 2,
      present: 1,
      unverified: 0,
      missing: 1,
    });
  });
});
