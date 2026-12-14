import { describe, expect, it } from "vitest";
import {
  EXTERNAL_LINK_STARTERS,
  MAX_EXTERNAL_LINK_TEMPLATES,
  buildExternalLinkUrl,
  normalizeExternalLinkTemplates,
  resolveExternalLinksForBook,
  validateExternalLinkTemplate,
  type ExternalLinkTemplate,
} from "./external-links";

describe("validateExternalLinkTemplate", () => {
  it("accepts valid HTTPS templates with supported placeholders", () => {
    for (const starter of EXTERNAL_LINK_STARTERS) {
      const result = validateExternalLinkTemplate(
        starter.label,
        starter.url_template,
      );
      expect(result.ok).toBe(true);
    }

    const custom = validateExternalLinkTemplate(
      "  Local Public Library ",
      " https://catalog.citylibrary.org/search?isbn={isbn}&title={title} ",
    );
    expect(custom).toEqual({
      ok: true,
      label: "Local Public Library",
      url_template:
        "https://catalog.citylibrary.org/search?isbn={isbn}&title={title}",
    });
  });

  it("rejects non-HTTPS schemes including http:, javascript:, and data:", () => {
    for (const badUrl of [
      "http://catalog.example.org/search?q={query}",
      "javascript:alert('{title}')",
      "data:text/html,{title}",
      "ftp://catalog.example.org/{isbn}",
    ]) {
      const result = validateExternalLinkTemplate("Catalog", badUrl);
      expect(result.ok).toBe(false);
      if (!result.ok) {
        expect(result.error).toMatch(/https:\/\//i);
      }
    }
  });

  it("rejects embedded URL credentials", () => {
    const result = validateExternalLinkTemplate(
      "Library",
      "https://reader:secret@catalog.example.org/search?q={query}",
    );
    expect(result.ok).toBe(false);
    if (!result.ok) {
      expect(result.error).toMatch(/credentials/i);
    }
  });

  it("rejects templates without any supported placeholder", () => {
    const result = validateExternalLinkTemplate(
      "Library",
      "https://catalog.example.org/search?q={unknown}",
    );
    expect(result.ok).toBe(false);
    if (!result.ok) {
      expect(result.error).toMatch(/placeholder/i);
    }
  });

  it("rejects malformed URLs and whitespace", () => {
    expect(
      validateExternalLinkTemplate("Library", "https://bad host/search?q={query}")
        .ok,
    ).toBe(false);
    expect(
      validateExternalLinkTemplate("Library", "https://localhost/search?q={query}")
        .ok,
    ).toBe(false);
    expect(
      validateExternalLinkTemplate("Library", "https://example.org:abc/{isbn}")
        .ok,
    ).toBe(false);
  });
});

describe("buildExternalLinkUrl", () => {
  it("expands all supported placeholders with encodeURIComponent", () => {
    const url = buildExternalLinkUrl(
      "https://catalog.example.org/find?isbn={isbn}&i13={isbn13}&i10={isbn10}&t={title}&a={author}&q={query}",
      {
        title: "The Ministry of Time & Space",
        author: "Kaliane Bradley",
        isbn13: "9781668045145",
        isbn10: "1668045141",
      },
    );
    expect(url).toBe(
      "https://catalog.example.org/find?isbn=9781668045145&i13=9781668045145&i10=1668045141&t=The%20Ministry%20of%20Time%20%26%20Space&a=Kaliane%20Bradley&q=The%20Ministry%20of%20Time%20%26%20Space%20Kaliane%20Bradley",
    );
  });

  it("resolves {isbn} in order: isbn13 -> isbn10 -> item.isbn", () => {
    expect(
      buildExternalLinkUrl("https://catalog.example.org/isbn/{isbn}", {
        isbn13: "9780143127741",
        isbn10: "0143127748",
        isbn: "9999999999",
      }),
    ).toBe("https://catalog.example.org/isbn/9780143127741");

    expect(
      buildExternalLinkUrl("https://catalog.example.org/isbn/{isbn}", {
        isbn13: null,
        isbn10: "0143127748",
        isbn: "9999999999",
      }),
    ).toBe("https://catalog.example.org/isbn/0143127748");

    expect(
      buildExternalLinkUrl("https://catalog.example.org/isbn/{isbn}", {
        isbn: "9781635575637",
      }),
    ).toBe("https://catalog.example.org/isbn/9781635575637");
  });

  it("returns null when a required placeholder value is missing", () => {
    expect(
      buildExternalLinkUrl("https://catalog.example.org/isbn/{isbn}", {
        title: "Piranesi",
        author: "Susanna Clarke",
      }),
    ).toBeNull();
    expect(
      buildExternalLinkUrl("https://catalog.example.org/isbn/{isbn13}", {
        title: "Piranesi",
        isbn10: "163557563X",
      }),
    ).toBeNull();
  });

  it("derives {isbn13} and {isbn10} from valid book.isbn values", () => {
    // 13-digit 978 ISBN-13 -> derives both isbn13 and isbn10 (including X check digit)
    expect(
      buildExternalLinkUrl(
        "https://catalog.example.org/find?i13={isbn13}&i10={isbn10}",
        {
          title: "Piranesi",
          isbn: "9781635575637",
        },
      ),
    ).toBe("https://catalog.example.org/find?i13=9781635575637&i10=163557563X");

    // 10-character ISBN-10 (including lowercase x) -> derives both isbn13 and normalized isbn10
    expect(
      buildExternalLinkUrl(
        "https://catalog.example.org/find?i13={isbn13}&i10={isbn10}",
        {
          title: "Piranesi",
          isbn: "163557563x",
        },
      ),
    ).toBe("https://catalog.example.org/find?i13=9781635575637&i10=163557563X");

    // Hyphenated ISBN-13 and ISBN-10 values
    expect(
      buildExternalLinkUrl(
        "https://catalog.example.org/find?i13={isbn13}&i10={isbn10}",
        {
          title: "Station Eleven",
          isbn: "978-0-14-312774-1",
        },
      ),
    ).toBe("https://catalog.example.org/find?i13=9780143127741&i10=0143127748");

    expect(
      buildExternalLinkUrl(
        "https://catalog.example.org/find?i13={isbn13}&i10={isbn10}",
        {
          title: "Station Eleven",
          isbn: "0-14-312774-8",
        },
      ),
    ).toBe("https://catalog.example.org/find?i13=9780143127741&i10=0143127748");

    // 979-prefix ISBN-13 resolves {isbn13} but leaves {isbn10} empty (null)
    expect(
      buildExternalLinkUrl("https://catalog.example.org/isbn13/{isbn13}", {
        title: "Modern Press Book",
        isbn: "979-8-200-70720-1",
      }),
    ).toBe("https://catalog.example.org/isbn13/9798200707201");
    expect(
      buildExternalLinkUrl("https://catalog.example.org/isbn10/{isbn10}", {
        title: "Modern Press Book",
        isbn: "979-8-200-70720-1",
      }),
    ).toBeNull();

    // Malformed or invalid-checksum book.isbn returns null for {isbn13} and {isbn10}
    for (const invalidIsbn of [
      "not-an-isbn",
      "12345",
      "9781635575630",
      "0143127749",
    ]) {
      expect(
        buildExternalLinkUrl("https://catalog.example.org/isbn13/{isbn13}", {
          title: "Malformed",
          isbn: invalidIsbn,
        }),
      ).toBeNull();
      expect(
        buildExternalLinkUrl("https://catalog.example.org/isbn10/{isbn10}", {
          title: "Malformed",
          isbn: invalidIsbn,
        }),
      ).toBeNull();
    }
  });

  it("never builds links for non-HTTPS or credentialed templates", () => {
    expect(
      buildExternalLinkUrl("http://catalog.example.org/search?q={query}", {
        title: "Piranesi",
      }),
    ).toBeNull();
    expect(
      buildExternalLinkUrl("javascript:alert({title})", {
        title: "Piranesi",
      }),
    ).toBeNull();
    expect(
      buildExternalLinkUrl("https://user:pass@catalog.example.org/{title}", {
        title: "Piranesi",
      }),
    ).toBeNull();
  });
});

describe("resolveExternalLinksForBook", () => {
  const templates: ExternalLinkTemplate[] = [
    {
      id: "isbn-only",
      label: "Local Library (ISBN)",
      url_template: "https://library.example.org/isbn/{isbn}",
      enabled: true,
    },
    {
      id: "worldcat",
      label: "WorldCat",
      url_template: "https://search.worldcat.org/search?q={query}",
      enabled: true,
    },
    {
      id: "disabled-shop",
      label: "Disabled Shop",
      url_template: "https://bookshop.org/beta-search?keywords={query}",
      enabled: false,
    },
  ];

  it("omits disabled templates and omits ISBN-only templates when a book lacks an ISBN", () => {
    const withIsbn = resolveExternalLinksForBook(templates, {
      title: "Piranesi",
      author: "Susanna Clarke",
      isbn13: "9781635575637",
    });
    expect(withIsbn.map((link) => link.id)).toEqual(["isbn-only", "worldcat"]);

    const withoutIsbn = resolveExternalLinksForBook(templates, {
      title: "Piranesi",
      author: "Susanna Clarke",
      isbn13: null,
      isbn10: null,
    });
    expect(withoutIsbn.map((link) => link.id)).toEqual(["worldcat"]);
  });

  it("resolves {isbn13} and {isbn10} templates from item.isbn and skips {isbn10} for 979-prefix ISBNs", () => {
    const isbnTemplates: ExternalLinkTemplate[] = [
      {
        id: "by-isbn13",
        label: "Catalog (ISBN-13)",
        url_template: "https://library.example.org/isbn13/{isbn13}",
        enabled: true,
      },
      {
        id: "by-isbn10",
        label: "Catalog (ISBN-10)",
        url_template: "https://library.example.org/isbn10/{isbn10}",
        enabled: true,
      },
    ];

    expect(
      resolveExternalLinksForBook(isbnTemplates, {
        title: "Piranesi",
        author: "Susanna Clarke",
        isbn: "978-1-63557-563-7",
      }),
    ).toEqual([
      {
        id: "by-isbn13",
        label: "Catalog (ISBN-13)",
        href: "https://library.example.org/isbn13/9781635575637",
      },
      {
        id: "by-isbn10",
        label: "Catalog (ISBN-10)",
        href: "https://library.example.org/isbn10/163557563X",
      },
    ]);

    expect(
      resolveExternalLinksForBook(isbnTemplates, {
        title: "Modern Press Book",
        author: "Alex Author",
        isbn: "9798200707201",
      }),
    ).toEqual([
      {
        id: "by-isbn13",
        label: "Catalog (ISBN-13)",
        href: "https://library.example.org/isbn13/9798200707201",
      },
    ]);
  });
});

describe("normalizeExternalLinkTemplates", () => {
  it("caps at MAX_EXTERNAL_LINK_TEMPLATES and drops invalid entries", () => {
    const raw = Array.from({ length: MAX_EXTERNAL_LINK_TEMPLATES + 3 }, (_, idx) => ({
      id: `lib-${idx + 1}`,
      label: `Library ${idx + 1}`,
      url_template: `https://library${idx + 1}.example.org/search?q={query}`,
      enabled: true,
    }));
    const normalized = normalizeExternalLinkTemplates([
      { id: "bad", label: "Bad", url_template: "http://evil.example/{title}", enabled: true },
      ...raw,
    ]);
    expect(normalized).toHaveLength(MAX_EXTERNAL_LINK_TEMPLATES);
    expect(normalized[0]?.id).toBe("lib-1");
  });
});
