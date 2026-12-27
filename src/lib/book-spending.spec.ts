import { describe, expect, it } from "vitest";
import {
  computeBookSpendingAnalytics,
  computeYearScopedSpending,
  DEFAULT_LIBRARY_SAVINGS_VALUES,
  extractAcquiredYear,
  formatCurrencyAmount,
  formatShelfAgeDays,
  isLibraryAcquisitionSource,
  loadLibrarySavingsDefaultValues,
  normalizeAcquiredAtToUtcDay,
  normalizeLibrarySavingsFormatValues,
  parsePurchasePrice,
  resetLibrarySavingsDefaultValues,
  saveLibrarySavingsDefaultValues,
  UNSPECIFIED_CURRENCY_KEY,
  type SpendingSourceItem,
} from "./book-spending.js";
import type { BookLoan } from "./book-loans.js";

describe("book-spending", () => {
  describe("parsePurchasePrice", () => {
    it("treats null, undefined, and blank strings as empty", () => {
      expect(parsePurchasePrice(null)).toEqual({ status: "empty" });
      expect(parsePurchasePrice(undefined)).toEqual({ status: "empty" });
      expect(parsePurchasePrice("")).toEqual({ status: "empty" });
      expect(parsePurchasePrice("   ")).toEqual({ status: "empty" });
    });

    it("parses Free and zero values across formats", () => {
      expect(parsePurchasePrice("Free")).toEqual({
        status: "free",
        amount: 0,
        currencyKey: null,
        raw: "Free",
      });
      expect(parsePurchasePrice("  free  ")).toEqual({
        status: "free",
        amount: 0,
        currencyKey: null,
        raw: "free",
      });
      expect(parsePurchasePrice("0")).toEqual({
        status: "free",
        amount: 0,
        currencyKey: null,
        raw: "0",
      });
      expect(parsePurchasePrice("0.00")).toEqual({
        status: "free",
        amount: 0,
        currencyKey: null,
        raw: "0.00",
      });
      expect(parsePurchasePrice("$0")).toEqual({
        status: "free",
        amount: 0,
        currencyKey: "USD",
        raw: "$0",
      });
      expect(parsePurchasePrice("0 EUR")).toEqual({
        status: "free",
        amount: 0,
        currencyKey: "EUR",
        raw: "0 EUR",
      });
    });

    it("parses single- and multi-character currency symbols as prefix or suffix", () => {
      expect(parsePurchasePrice("$18.50")).toEqual({
        status: "parsed",
        amount: 18.5,
        currencyKey: "USD",
        raw: "$18.50",
      });
      expect(parsePurchasePrice("US$ 24.99")).toEqual({
        status: "parsed",
        amount: 24.99,
        currencyKey: "USD",
        raw: "US$ 24.99",
      });
      expect(parsePurchasePrice("CA$22.00")).toEqual({
        status: "parsed",
        amount: 22,
        currencyKey: "CAD",
        raw: "CA$22.00",
      });
      expect(parsePurchasePrice("C$19.95")).toEqual({
        status: "parsed",
        amount: 19.95,
        currencyKey: "CAD",
        raw: "C$19.95",
      });
      expect(parsePurchasePrice("A$25")).toEqual({
        status: "parsed",
        amount: 25,
        currencyKey: "AUD",
        raw: "A$25",
      });
      expect(parsePurchasePrice("€14.99")).toEqual({
        status: "parsed",
        amount: 14.99,
        currencyKey: "EUR",
        raw: "€14.99",
      });
      expect(parsePurchasePrice("14,99 €")).toEqual({
        status: "parsed",
        amount: 14.99,
        currencyKey: "EUR",
        raw: "14,99 €",
      });
      expect(parsePurchasePrice("£9.99")).toEqual({
        status: "parsed",
        amount: 9.99,
        currencyKey: "GBP",
        raw: "£9.99",
      });
      expect(parsePurchasePrice("¥1,500")).toEqual({
        status: "parsed",
        amount: 1500,
        currencyKey: "JPY",
        raw: "¥1,500",
      });
      expect(parsePurchasePrice("₹499")).toEqual({
        status: "parsed",
        amount: 499,
        currencyKey: "INR",
        raw: "₹499",
      });
    });

    it("parses leading and trailing 3-letter ISO 4217 codes", () => {
      expect(parsePurchasePrice("12 EUR")).toEqual({
        status: "parsed",
        amount: 12,
        currencyKey: "EUR",
        raw: "12 EUR",
      });
      expect(parsePurchasePrice("12 eur")).toEqual({
        status: "parsed",
        amount: 12,
        currencyKey: "EUR",
        raw: "12 eur",
      });
      expect(parsePurchasePrice("USD 18.50")).toEqual({
        status: "parsed",
        amount: 18.5,
        currencyKey: "USD",
        raw: "USD 18.50",
      });
      expect(parsePurchasePrice("24.50 CHF")).toEqual({
        status: "parsed",
        amount: 24.5,
        currencyKey: "CHF",
        raw: "24.50 CHF",
      });
      expect(parsePurchasePrice("1.234,56 EUR")).toEqual({
        status: "parsed",
        amount: 1234.56,
        currencyKey: "EUR",
        raw: "1.234,56 EUR",
      });
      expect(parsePurchasePrice("1,250.50 USD")).toEqual({
        status: "parsed",
        amount: 1250.5,
        currencyKey: "USD",
        raw: "1,250.50 USD",
      });
    });

    it("assigns bare positive numbers to UNSPECIFIED so they never mix with currencies", () => {
      expect(parsePurchasePrice("18.50")).toEqual({
        status: "parsed",
        amount: 18.5,
        currencyKey: UNSPECIFIED_CURRENCY_KEY,
        raw: "18.50",
      });
      expect(parsePurchasePrice("15")).toEqual({
        status: "parsed",
        amount: 15,
        currencyKey: UNSPECIFIED_CURRENCY_KEY,
        raw: "15",
      });
    });

    it("marks non-numeric, negative, ambiguous, or non-ISO strings as unparsed", () => {
      for (const value of [
        "Gift",
        "approx 20",
        "10-15",
        "$12 + shipping",
        "-$5",
        "-10",
        "10 off",
        "for 12",
        "12.34.56",
        "1,5000",
        "12 XYZ",
      ]) {
        expect(parsePurchasePrice(value)).toEqual({
          status: "unparsed",
          raw: value,
        });
      }
    });
  });

  describe("formatCurrencyAmount & extractAcquiredYear", () => {
    it("formats known ISO currencies and unspecified amounts cleanly", () => {
      expect(formatCurrencyAmount(18.5, "USD")).toBe("$18.50");
      expect(formatCurrencyAmount(12, "EUR")).toBe("€12.00");
      expect(formatCurrencyAmount(1500, "JPY")).toBe("¥1,500");
      expect(formatCurrencyAmount(18.5, UNSPECIFIED_CURRENCY_KEY)).toBe(
        "18.50 (no currency)",
      );
      expect(formatCurrencyAmount(12, UNSPECIFIED_CURRENCY_KEY)).toBe(
        "12 (no currency)",
      );
    });

    it("extracts valid YYYY years from YYYY, YYYY-MM, and YYYY-MM-DD", () => {
      expect(extractAcquiredYear("2026")).toBe("2026");
      expect(extractAcquiredYear("2025-07")).toBe("2025");
      expect(extractAcquiredYear("2024-11-03")).toBe("2024");
      expect(extractAcquiredYear("2026-02-30")).toBeNull();
      expect(extractAcquiredYear("not-a-date")).toBeNull();
      expect(extractAcquiredYear(null)).toBeNull();
    });
  });

  describe("computeBookSpendingAnalytics", () => {
    it("isolates currencies, groups by acquired_at year, ranks normalized sources, and tracks backlog", () => {
      const readItems: SpendingSourceItem[] = [
        {
          id: 1,
          title: "Book 1",
          owned: true,
          acquired_at: "2026-01-15",
          purchase_price: "$18.50",
          acquisition_source: "Powell's",
        },
        {
          id: 2,
          title: "Book 2",
          owned: true,
          acquired_at: "2026-04",
          purchase_price: "$14.99",
          acquisition_source: "powell's ",
        },
        {
          id: 3,
          title: "Book 3",
          owned: true,
          acquired_at: "2026",
          purchase_price: "12 EUR",
          acquisition_source: "Bookshop.org",
        },
        {
          id: 4,
          title: "Book 4",
          owned: false,
          acquired_at: "2026-05-01",
          purchase_price: "Free",
          acquisition_source: "Library",
        },
        {
          id: 5,
          title: "Book 5",
          owned: true,
          acquired_at: "2025-11-20",
          purchase_price: "20",
          acquisition_source: "Powell's",
        },
        {
          id: 6,
          title: "Book 6",
          owned: true,
          acquired_at: "2025-03-10",
          purchase_price: "approx 15",
          acquisition_source: "Thrift store",
        },
        {
          id: 7,
          title: "Book 7",
          owned: true,
          acquired_at: null,
          purchase_price: "£9.99",
          acquisition_source: "Library",
        },
      ];

      const shortlistItems: SpendingSourceItem[] = [
        {
          id: 101,
          title: "Owned Unread 1",
          owned: true,
          acquired_at: "2026-08-01",
          purchase_price: "$22.00",
          acquisition_source: "Powell's",
        },
        {
          id: 102,
          title: "Owned Unread 2",
          owned: true,
          acquired_at: "2026-09-01",
          purchase_price: "15 EUR",
          acquisition_source: "Bookshop.org",
        },
        {
          id: 103,
          title: "Owned Unread Free",
          owned: true,
          acquired_at: "2026-09-15",
          purchase_price: "Free",
          acquisition_source: "Gift",
        },
        {
          id: 104,
          title: "Not Owned Shortlist",
          owned: false,
          acquired_at: null,
          purchase_price: "$16.00",
          acquisition_source: "Wishlist",
        },
      ];

      const analytics = computeBookSpendingAnalytics(readItems, {
        shortlistItems,
        shortlistCount: shortlistItems.length,
        shortlistLoaded: true,
      });

      expect(analytics.hasData).toBe(true);
      expect(analytics.pricedCount).toBe(8);
      expect(analytics.freeCount).toBe(2);
      expect(analytics.unparsedCount).toBe(1);
      expect(analytics.unparsedSamples).toEqual(["approx 15"]);

      // Currencies are strictly isolated (USD, EUR, GBP, UNSPECIFIED never summed together)
      expect(
        analytics.totalsByCurrency.map((c) => [c.currencyKey, c.amount, c.pricedCount]),
      ).toEqual([
        ["USD", 71.49, 4],
        ["EUR", 27, 2],
        ["GBP", 9.99, 1],
        [UNSPECIFIED_CURRENCY_KEY, 20, 1],
      ]);

      // Yearly spend grouped by acquired_at descending
      expect(analytics.yearlySpend.map((y) => y.year)).toEqual(["2026", "2025"]);
      expect(analytics.yearlySpend[0]).toMatchObject({
        year: "2026",
        acquiredCount: 7,
        pricedCount: 5,
        freeCount: 2,
        unparsedCount: 0,
      });
      expect(
        analytics.yearlySpend[0].totalsByCurrency.map((c) => [c.currencyKey, c.amount]),
      ).toEqual([
        ["USD", 55.49],
        ["EUR", 27],
      ]);

      // Undated acquisitions tracked separately
      expect(analytics.undatedSpend.acquiredCount).toBe(2);
      expect(
        analytics.undatedSpend.totalsByCurrency.map((c) => [c.currencyKey, c.amount]),
      ).toEqual([
        ["GBP", 9.99],
        ["USD", 16],
      ]);

      // Top acquisition sources normalized case-insensitively and ranked descending
      expect(analytics.topSources.slice(0, 3).map((s) => [s.name, s.count])).toEqual([
        ["Powell's", 4],
        ["Bookshop.org", 2],
        ["Library", 2],
      ]);

      // Owned-unread backlog includes only owned shortlist items
      expect(analytics.backlog.unloadedShortlist).toBe(false);
      expect(analytics.backlog.ownedUnreadCount).toBe(3);
      expect(analytics.backlog.pricedCount).toBe(2);
      expect(analytics.backlog.freeCount).toBe(1);
      expect(
        analytics.backlog.totalsByCurrency.map((c) => [c.currencyKey, c.amount]),
      ).toEqual([
        ["EUR", 15],
        ["USD", 22],
      ]);
    });

    it("flags unloadedShortlist when shortlistLoaded is false and shortlistCount > 0", () => {
      const analytics = computeBookSpendingAnalytics([], {
        shortlistItems: [],
        shortlistCount: 5,
        shortlistLoaded: false,
      });

      expect(analytics.backlog.unloadedShortlist).toBe(true);
      expect(analytics.backlog.shortlistTotalCount).toBe(5);
      expect(analytics.backlog.ownedUnreadCount).toBe(0);
    });

    it("computes active replacement value with purchase-price fallback, totals disposal proceeds, and excludes deaccessioned copies from backlog", () => {
      const readItems: SpendingSourceItem[] = [
        {
          id: 1,
          title: "Collector's Hardcover",
          owned: true,
          purchase_price: "$24.00",
          copies: [
            {
              id: 10,
              candidate_id: null,
              read_id: 1,
              is_primary: true,
              book_format: "print",
              isbn: null,
              ddc: null,
              lcc: null,
              call_number: null,
              shelf_location: "Shelf A",
              acquisition_source: "Indie",
              acquired_at: "2024-01-01",
              purchase_price: "$24.00",
              replacement_value: "$85.00",
              copy_condition: "fine",
              inventory_status: "present",
              last_verified_at: "2026-01-01",
              disposition_status: null,
              deaccessioned_at: null,
              disposal_proceeds: null,
              note: "Signed first",
              created_at: "",
              updated_at: "",
            },
            {
              id: 11,
              candidate_id: null,
              read_id: 1,
              is_primary: false,
              book_format: "print",
              isbn: null,
              ddc: null,
              lcc: null,
              call_number: null,
              shelf_location: null,
              acquisition_source: "Used",
              acquired_at: "2022-01-01",
              purchase_price: "$10.00",
              replacement_value: "$30.00",
              copy_condition: "good",
              inventory_status: null,
              last_verified_at: null,
              disposition_status: "sold",
              deaccessioned_at: "2026-03-01",
              disposal_proceeds: "$15.00",
              note: "Sold reader copy",
              created_at: "",
              updated_at: "",
            },
          ],
        },
        {
          id: 2,
          title: "Fallback Paperback",
          owned: true,
          purchase_price: "$18.50",
        },
      ];

      const shortlistItems: SpendingSourceItem[] = [
        {
          id: 3,
          title: "Active Unread",
          owned: true,
          purchase_price: "€15.00",
        },
        {
          id: 4,
          title: "Unhauled Shortlist Book",
          owned: true,
          purchase_price: "$22.00",
          disposition_status: "donated",
          deaccessioned_at: "2026-04-01",
          disposal_proceeds: "€8.00",
        },
      ];

      const analytics = computeBookSpendingAnalytics(readItems, {
        shortlistItems,
        shortlistLoaded: true,
      });

      // Active replacement value: $85 (explicit) + $18.50 (fallback) = $103.50 USD, €15.00 (fallback) EUR.
      // Deaccessioned copies ($30 and $22) are excluded!
      expect(analytics.replacementValue.activeCopyCount).toBe(3);
      expect(analytics.replacementValue.explicitCount).toBe(1);
      expect(analytics.replacementValue.fallbackCount).toBe(2);
      expect(
        analytics.replacementValue.totalsByCurrency.map((c) => [
          c.currencyKey,
          c.amount,
        ]),
      ).toEqual([
        ["USD", 103.5],
        ["EUR", 15],
      ]);

      // Disposal proceeds: $15.00 USD + €8.00 EUR across 2 deaccessioned copies.
      expect(analytics.disposalProceeds.deaccessionedCount).toBe(2);
      expect(analytics.disposalProceeds.proceedsCount).toBe(2);
      expect(
        analytics.disposalProceeds.totalsByCurrency.map((c) => [
          c.currencyKey,
          c.amount,
        ]),
      ).toEqual([
        ["EUR", 8],
        ["USD", 15],
      ]);

      // Owned-unread backlog excludes the deaccessioned shortlist book.
      expect(analytics.backlog.ownedUnreadCount).toBe(1);
      expect(
        analytics.backlog.totalsByCurrency.map((c) => [c.currencyKey, c.amount]),
      ).toEqual([["EUR", 15]]);
    });

    it("computes library borrowing savings across borrowed loans and library-sourced non-owned items without double-counting, excluding lent/hold and owned library purchases", () => {
      const makeLoan = (overrides: Partial<BookLoan>): BookLoan => ({
        id: 1,
        candidate_id: null,
        read_id: null,
        direction: "borrowed",
        counterparty: "Seattle Public Library",
        loaned_at: "2026-10-01",
        due_at: "2026-10-21",
        returned_at: null,
        note: "",
        ...overrides,
      });

      const readItems: SpendingSourceItem[] = [
        {
          id: 1,
          title: "Dual-Matched Libby Ebook",
          owned: false,
          book_format: "ebook",
          acquisition_source: "Libby",
          active_loan: makeLoan({ id: 101, read_id: 1, direction: "borrowed" }),
        },
        {
          id: 2,
          title: "Hoopla Audiobook",
          owned: false,
          book_format: "audiobook",
          acquisition_source: "Hoopla Digital",
        },
        {
          id: 3,
          title: "OverDrive With Explicit Replacement",
          owned: false,
          book_format: "ebook",
          acquisition_source: "OverDrive",
          replacement_value: "€21.50",
        },
        {
          id: 4,
          title: "Library Book With Unspecified Format",
          owned: false,
          book_format: null,
          acquisition_source: "Public Library",
        },
        {
          id: 5,
          title: "Owned Library Book Sale Purchase",
          owned: true,
          book_format: "print",
          acquisition_source: "Library",
          purchase_price: "$3.00",
        },
        {
          id: 6,
          title: "Lent To Friend",
          owned: true,
          book_format: "print",
          active_loan: makeLoan({ id: 102, read_id: 6, direction: "lent" }),
        },
      ];

      const shortlistItems: SpendingSourceItem[] = [
        {
          id: 20,
          title: "Hold At Library",
          owned: false,
          book_format: "print",
          active_loan: makeLoan({
            id: 103,
            candidate_id: 20,
            direction: "hold",
            counterparty: "County Library",
          }),
        },
        {
          id: 21,
          title: "Borrowed From Friend",
          owned: false,
          book_format: "print",
          active_loan: makeLoan({
            id: 104,
            candidate_id: 21,
            direction: "borrowed",
            counterparty: "Alex",
          }),
        },
      ];

      // Include a duplicate of loan 101, a lent loan, a hold loan, and one standalone borrowed loan
      const borrowedLoans: BookLoan[] = [
        makeLoan({ id: 101, read_id: 1, direction: "borrowed" }),
        makeLoan({ id: 105, read_id: null, candidate_id: null, direction: "borrowed" }),
        makeLoan({ id: 106, read_id: null, candidate_id: null, direction: "lent" }),
        makeLoan({ id: 107, read_id: null, candidate_id: null, direction: "hold" }),
      ];

      const analytics = computeBookSpendingAnalytics(readItems, {
        shortlistItems,
        shortlistLoaded: true,
        borrowedLoans,
        referenceDate: "2026-12-19",
      });

      // Counted items (6 total):
      // 1) id 1 (ebook, $15 default) via active_loan — NOT double-counted by Libby source or borrowedLoans[0]
      // 2) id 2 (audiobook, $25 default) via Hoopla source
      // 3) id 3 (ebook, €21.50 explicit replacement_value) via OverDrive source
      // 4) id 4 (unspecified -> print, $18 default) via Public Library source
      // 5) id 21 (print, $18 default) via active_loan
      // 6) standalone loan 105 (unspecified -> print, $18 default) via borrowedLoans
      // Excluded: id 5 (owned: true), id 6 (lent), id 20 (hold), loan 106 (lent), loan 107 (hold)
      expect(analytics.librarySavings.borrowedCount).toBe(6);
      expect(analytics.librarySavings.activeLoanCount).toBe(3);
      expect(analytics.librarySavings.librarySourceCount).toBe(3);
      expect(analytics.librarySavings.explicitValueCount).toBe(1);
      expect(analytics.librarySavings.estimatedValueCount).toBe(5);
      expect(analytics.librarySavings.byFormat).toEqual({
        print: 3,
        ebook: 2,
        audiobook: 1,
      });
      // USD: $15 + $25 + $18 + $18 + $18 = $94.00; EUR: €21.50 (kept isolated)
      expect(
        analytics.librarySavings.totalsByCurrency.map((c) => [
          c.currencyKey,
          c.amount,
        ]),
      ).toEqual([
        ["USD", 94],
        ["EUR", 21.5],
      ]);

      // Custom default retail values recalculate immediately
      const custom = computeBookSpendingAnalytics(readItems, {
        shortlistItems,
        shortlistLoaded: true,
        borrowedLoans,
        referenceDate: "2026-12-19",
        defaultRetailValues: { print: 20, ebook: 12, audiobook: 30 },
      });
      // USD: 12 + 30 + 20 + 20 + 20 = 102
      expect(
        custom.librarySavings.totalsByCurrency.map((c) => [
          c.currencyKey,
          c.amount,
        ]),
      ).toEqual([
        ["USD", 102],
        ["EUR", 21.5],
      ]);
    });

    it("computes owned-shelf utilization, unread shelf age across YYYY/YYYY-MM/YYYY-MM-DD dates, and cost per finished owned book", () => {
      const readItems: SpendingSourceItem[] = [
        {
          id: 1,
          title: "Finished USD 1",
          owned: true,
          purchase_price: "$20.00",
        },
        {
          id: 2,
          title: "Finished USD 2",
          owned: true,
          purchase_price: "$10.00",
        },
        {
          id: 3,
          title: "Finished EUR",
          owned: true,
          purchase_price: "€18.00",
        },
        {
          id: 4,
          title: "Finished Free Owned",
          owned: true,
          purchase_price: "Free",
        },
        {
          id: 5,
          title: "Finished Deaccessioned",
          owned: true,
          purchase_price: "$99.00",
          disposition_status: "sold",
        },
        {
          id: 6,
          title: "Finished Library Borrow",
          owned: false,
          purchase_price: "$50.00",
        },
      ];

      const shortlistItems: SpendingSourceItem[] = [
        {
          id: 101,
          title: "Year Only Book",
          owned: true,
          acquired_at: "2025",
        },
        {
          id: 102,
          title: "Year Month Book",
          owned: true,
          acquired_at: "2026-06",
        },
        {
          id: 103,
          title: "Full Date Book",
          owned: true,
          acquired_at: "2026-12-09",
        },
        {
          id: 104,
          title: "Future Date Book",
          owned: true,
          acquired_at: "2027-02-01",
        },
        {
          id: 105,
          title: "Undated Owned Book",
          owned: true,
          acquired_at: null,
        },
        {
          id: 106,
          title: "Deaccessioned Unread",
          owned: true,
          acquired_at: "2020-01-01",
          disposition_status: "donated",
        },
      ];

      const analytics = computeBookSpendingAnalytics(readItems, {
        shortlistItems,
        shortlistLoaded: true,
        referenceDate: "2026-12-19",
      });

      // Active finished owned: 4 (ids 1-4; excludes id 5 deaccessioned & id 6 not owned)
      // Active unread owned: 5 (ids 101-105; excludes id 106 deaccessioned)
      // Total active owned: 9 -> 4/9 = 44.4%
      expect(analytics.shelfUtilization).toEqual({
        finishedOwnedCount: 4,
        unreadOwnedCount: 5,
        totalActiveOwnedCount: 9,
        utilizationPercentage: 44.4,
        shortlistLoaded: true,
        unloadedShortlist: false,
      });

      // Unread shelf age relative to 2026-12-19:
      // 2025 -> 2025-01-01 = 717 days
      // 2026-06 -> 2026-06-01 = 201 days
      // 2026-12-09 -> 10 days
      // 2027-02-01 -> clamped to 0 days (never negative!)
      // Sorted: [0, 10, 201, 717] -> median = round((10 + 201) / 2) = 106
      expect(analytics.unreadShelfAge.referenceDate).toBe("2026-12-19");
      expect(analytics.unreadShelfAge.datedUnreadCount).toBe(4);
      expect(analytics.unreadShelfAge.undatedUnreadCount).toBe(1);
      expect(analytics.unreadShelfAge.medianAgeDays).toBe(106);
      expect(analytics.unreadShelfAge.oldestAgeDays).toBe(717);
      expect(analytics.unreadShelfAge.oldestTitle).toBe("Year Only Book");
      expect(analytics.unreadShelfAge.oldestAcquiredAt).toBe("2025");

      // Cost per finished owned book:
      // USD: ($20 + $10) / 2 = $15.00
      // EUR: €18 / 1 = €18.00
      expect(analytics.costPerFinishedOwned.finishedOwnedCount).toBe(4);
      expect(analytics.costPerFinishedOwned.pricedCount).toBe(3);
      expect(analytics.costPerFinishedOwned.freeCount).toBe(1);
      expect(
        analytics.costPerFinishedOwned.averagesByCurrency.map((entry) => [
          entry.currencyKey,
          entry.averageAmount,
          entry.formattedAverage,
          entry.pricedCount,
        ]),
      ).toEqual([
        ["USD", 15, "$15.00", 2],
        ["EUR", 18, "€18.00", 1],
      ]);
    });

    it("handles empty inputs deterministically without NaN", () => {
      const analytics = computeBookSpendingAnalytics([], {
        shortlistItems: [],
        shortlistLoaded: true,
        referenceDate: "2026-12-19",
      });
      expect(analytics.hasData).toBe(false);
      expect(analytics.librarySavings.borrowedCount).toBe(0);
      expect(analytics.librarySavings.totalsByCurrency).toEqual([]);
      expect(analytics.shelfUtilization.totalActiveOwnedCount).toBe(0);
      expect(analytics.shelfUtilization.utilizationPercentage).toBeNull();
      expect(analytics.unreadShelfAge.medianAgeDays).toBeNull();
      expect(analytics.unreadShelfAge.oldestAgeDays).toBeNull();
      expect(analytics.costPerFinishedOwned.averagesByCurrency).toEqual([]);
    });
  });

  describe("library savings defaults & shelf age helpers", () => {
    it("detects library acquisition sources case-insensitively", () => {
      expect(isLibraryAcquisitionSource("Library")).toBe(true);
      expect(isLibraryAcquisitionSource("Seattle Public Library")).toBe(true);
      expect(isLibraryAcquisitionSource("Libby")).toBe(true);
      expect(isLibraryAcquisitionSource("Hoopla")).toBe(true);
      expect(isLibraryAcquisitionSource("OverDrive")).toBe(true);
      expect(isLibraryAcquisitionSource("Powell's")).toBe(false);
      expect(isLibraryAcquisitionSource(null)).toBe(false);
    });

    it("normalizes, saves, loads, and resets default retail values with safe storage fallback", () => {
      expect(
        normalizeLibrarySavingsFormatValues({
          print: 22.5,
          ebook: -5,
          audiobook: 9999,
        }),
      ).toEqual({
        print: 22.5,
        ebook: DEFAULT_LIBRARY_SAVINGS_VALUES.ebook,
        audiobook: 1000,
      });

      const store = new Map<string, string>();
      const memoryStorage = {
        getItem: (key: string) => store.get(key) ?? null,
        setItem: (key: string, value: string) => {
          store.set(key, value);
        },
        removeItem: (key: string) => {
          store.delete(key);
        },
      };

      expect(loadLibrarySavingsDefaultValues("profile-a", memoryStorage)).toEqual(
        DEFAULT_LIBRARY_SAVINGS_VALUES,
      );

      saveLibrarySavingsDefaultValues(
        { print: 24, ebook: 12.5, audiobook: 32 },
        "profile-a",
        memoryStorage,
      );
      expect(loadLibrarySavingsDefaultValues("profile-a", memoryStorage)).toEqual({
        print: 24,
        ebook: 12.5,
        audiobook: 32,
      });
      // Other profiles stay isolated
      expect(loadLibrarySavingsDefaultValues("profile-b", memoryStorage)).toEqual(
        DEFAULT_LIBRARY_SAVINGS_VALUES,
      );

      expect(resetLibrarySavingsDefaultValues("profile-a", memoryStorage)).toEqual(
        DEFAULT_LIBRARY_SAVINGS_VALUES,
      );
      expect(loadLibrarySavingsDefaultValues("profile-a", memoryStorage)).toEqual(
        DEFAULT_LIBRARY_SAVINGS_VALUES,
      );

      // Throwing storage degrades safely to built-in defaults
      const brokenStorage = {
        getItem: () => {
          throw new Error("SecurityError");
        },
        setItem: () => {
          throw new Error("QuotaExceededError");
        },
        removeItem: () => {
          throw new Error("SecurityError");
        },
      };
      expect(loadLibrarySavingsDefaultValues("p1", brokenStorage)).toEqual(
        DEFAULT_LIBRARY_SAVINGS_VALUES,
      );
      expect(
        saveLibrarySavingsDefaultValues({ print: 20 }, "p1", brokenStorage),
      ).toEqual({
        ...DEFAULT_LIBRARY_SAVINGS_VALUES,
        print: 20,
      });
      expect(resetLibrarySavingsDefaultValues("p1", brokenStorage)).toEqual(
        DEFAULT_LIBRARY_SAVINGS_VALUES,
      );
    });

    it("formats shelf ages and normalizes partial acquisition dates deterministically", () => {
      expect(normalizeAcquiredAtToUtcDay("2026")).toBe(
        normalizeAcquiredAtToUtcDay("2026-01-01"),
      );
      expect(normalizeAcquiredAtToUtcDay("2026-07")).toBe(
        normalizeAcquiredAtToUtcDay("2026-07-01"),
      );
      expect(normalizeAcquiredAtToUtcDay("invalid")).toBeNull();
      expect(formatShelfAgeDays(0)).toBe("0 days");
      expect(formatShelfAgeDays(1)).toBe("1 day");
      expect(formatShelfAgeDays(45)).toBe("45 days");
      expect(formatShelfAgeDays(120)).toBe("4 mos");
      expect(formatShelfAgeDays(400)).toBe("1 yr 1 mo");
    });
  });

  describe("computeYearScopedSpending", () => {
    it("scopes spend strictly to acquired_at year and deduplicates top sources with finished items", () => {
      const items: SpendingSourceItem[] = [
        {
          id: 1,
          acquired_at: "2026-02-10",
          purchase_price: "$18.50",
          acquisition_source: "Powell's",
        },
        {
          id: 2,
          acquired_at: "2024-06-01",
          purchase_price: "$99.00",
          acquisition_source: "Old Store",
        },
        {
          id: 3,
          acquired_at: null,
          purchase_price: "$10.00",
          acquisition_source: "Library",
        },
      ];

      const summary = computeYearScopedSpending(items, "2026", {
        finishedItemsInYear: [items[0], items[2]],
      });

      expect(summary.hasData).toBe(true);
      expect(summary.acquiredCount).toBe(1);
      expect(summary.totalsByCurrency.map((c) => [c.currencyKey, c.amount])).toEqual([
        ["USD", 18.5],
      ]);
      // items[0] is counted once even though it was both acquired and finished in 2026
      expect(summary.topSources.map((s) => [s.name, s.count])).toEqual([
        ["Library", 1],
        ["Powell's", 1],
      ]);
    });
  });
});
