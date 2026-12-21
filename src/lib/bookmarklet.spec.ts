import { describe, expect, it, vi } from "vitest";
import {
  BOOKMARKLET_MAX_QUERY_LENGTH,
  buildCheckBookBookmarklet,
  normalizeBookmarkletOrigin,
} from "./bookmarklet.js";

type MockElement = {
  getAttribute: (name: string) => string | null;
  textContent: string | null;
};

type RunBookmarkletOptions = {
  href?: string;
  title?: string;
  selection?: string;
  metaIsbns?: string[];
  jsonLdBlocks?: string[];
};

function runBookmarklet(bookmarklet: string, options: RunBookmarkletOptions = {}) {
  const bookmarkletPrefix = "javascript:";
  expect(bookmarklet.slice(0, bookmarkletPrefix.length)).toBe(bookmarkletPrefix);
  // Ensure percent-decoding by a browser never mutates the script body.
  expect(bookmarklet).not.toContain("%");

  const code = bookmarklet.slice(bookmarkletPrefix.length);
  const openSpy = vi.fn();
  const metaEls: MockElement[] = (options.metaIsbns ?? []).map((content) => ({
    getAttribute: (name: string) => (name === "content" ? content : null),
    textContent: null,
  }));
  const jsonLdEls: MockElement[] = (options.jsonLdBlocks ?? []).map((text) => ({
    getAttribute: () => null,
    textContent: text,
  }));

  const mockWindow = {
    getSelection: () => (options.selection ?? ""),
    open: openSpy,
  };
  const mockDocument = {
    title: options.title ?? "",
    querySelectorAll: (selector: string) => {
      if (selector.includes("ld+json")) return jsonLdEls;
      return metaEls;
    },
  };
  const mockLocation = {
    href: options.href ?? "https://bookstore.example/page",
  };

  const fn = new Function("window", "document", "location", code);
  fn(mockWindow, mockDocument, mockLocation);
  return openSpy;
}

describe("bookmarklet origin validation and builder", () => {
  it("validates http and https origins and rejects unsafe or credentialed URLs", () => {
    expect(normalizeBookmarkletOrigin("https://bookward.example")).toBe(
      "https://bookward.example",
    );
    expect(normalizeBookmarkletOrigin("http://127.0.0.1:3000/settings?view=settings")).toBe(
      "http://127.0.0.1:3000",
    );
    expect(normalizeBookmarkletOrigin("  https://books.local:8443/  ")).toBe(
      "https://books.local:8443",
    );
    expect(normalizeBookmarkletOrigin("")).toBeNull();
    expect(normalizeBookmarkletOrigin("javascript:alert(1)")).toBeNull();
    expect(normalizeBookmarkletOrigin("data:text/html,hi")).toBeNull();
    expect(normalizeBookmarkletOrigin("file:///tmp/bookward")).toBeNull();
    expect(normalizeBookmarkletOrigin("https://user:pass@bookward.example")).toBeNull();
    expect(normalizeBookmarkletOrigin("not a url")).toBeNull();

    expect(buildCheckBookBookmarklet("javascript:alert(1)")).toBeNull();
  });

  it("prioritizes active text selection and routes ISBN vs title selections accurately", () => {
    const bookmarklet = buildCheckBookBookmarklet("https://bookward.example")!;
    expect(bookmarklet).toBeTruthy();

    const openTitle = runBookmarklet(bookmarklet, {
      selection: "  Dune   Messiah & Children  ",
      metaIsbns: ["9780441172719"],
      title: "Ignored Page Title",
    });
    expect(openTitle).toHaveBeenCalledTimes(1);
    expect(openTitle).toHaveBeenCalledWith(
      "https://bookward.example/?view=sources&check_q=Dune%20Messiah%20%26%20Children",
      "_blank",
      "noopener",
    );

    const openIsbnSelection = runBookmarklet(bookmarklet, {
      selection: "ISBN 978-0-441-17271-9",
      title: "Ignored Page Title",
    });
    expect(openIsbnSelection).toHaveBeenCalledWith(
      "https://bookward.example/?view=sources&check_isbn=9780441172719",
      "_blank",
      "noopener",
    );
  });

  it("caps long selections and titles at the maximum query length", () => {
    const bookmarklet = buildCheckBookBookmarklet("https://bookward.example")!;
    const longSelection = "A".repeat(BOOKMARKLET_MAX_QUERY_LENGTH + 50);

    const openLong = runBookmarklet(bookmarklet, {
      selection: longSelection,
    });
    const openedUrl = new URL(openLong.mock.calls[0][0] as string);
    expect(openedUrl.searchParams.get("check_q")).toBe(
      "A".repeat(BOOKMARKLET_MAX_QUERY_LENGTH),
    );
  });

  it("extracts valid ISBN-13 and ISBN-10 from metadata, JSON-LD, and bookstore URLs", () => {
    const bookmarklet = buildCheckBookBookmarklet("https://bookward.example")!;

    const openMeta13 = runBookmarklet(bookmarklet, {
      metaIsbns: ["978-0-441-17271-9"],
      title: "Dune - Bookstore",
    });
    expect(openMeta13).toHaveBeenCalledWith(
      "https://bookward.example/?view=sources&check_isbn=9780441172719",
      "_blank",
      "noopener",
    );

    const openJsonLd10 = runBookmarklet(bookmarklet, {
      jsonLdBlocks: ['{"@type":"Book","isbn":"0-8044-2957-x"}'],
      title: "Some Book",
    });
    expect(openJsonLd10).toHaveBeenCalledWith(
      "https://bookward.example/?view=sources&check_isbn=080442957X",
      "_blank",
      "noopener",
    );

    const openUrl13 = runBookmarklet(bookmarklet, {
      href: "https://bookshop.org/p/books/dune-frank-herbert/9780441172719",
      title: "Dune",
    });
    expect(openUrl13).toHaveBeenCalledWith(
      "https://bookward.example/?view=sources&check_isbn=9780441172719",
      "_blank",
      "noopener",
    );

    const openUrl10 = runBookmarklet(bookmarklet, {
      href: "https://www.amazon.com/Dune-Frank-Herbert/dp/0441172717/ref=sr_1_1",
      title: "Amazon.com: Dune",
    });
    expect(openUrl10).toHaveBeenCalledWith(
      "https://bookward.example/?view=sources&check_isbn=0441172717",
      "_blank",
      "noopener",
    );
  });

  it("ignores invalid ISBN checksums and falls back to document.title", () => {
    const bookmarklet = buildCheckBookBookmarklet("https://bookward.example")!;

    const openFallback = runBookmarklet(bookmarklet, {
      metaIsbns: ["9780441172710"], // invalid checksum
      href: "https://blog.example/2026/12/1700000000-review",
      title: "  Piranesi by Susanna Clarke — Book Review  ",
    });
    expect(openFallback).toHaveBeenCalledWith(
      "https://bookward.example/?view=sources&check_q=Piranesi%20by%20Susanna%20Clarke%20%E2%80%94%20Book%20Review",
      "_blank",
      "noopener",
    );
  });
});
