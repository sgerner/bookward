import { describe, expect, it, vi } from "vitest";
import {
  CITATION_COPY_FAILURE_MESSAGE,
  REFERENCE_DOWNLOAD_FAILURE_MESSAGE,
  buildReferenceExportFilename,
  copyCitationText,
  downloadReferenceFile,
  escapeBibtexValue,
  extractAuthors,
  formatApaCitation,
  formatBibliography,
  formatBibtexEntry,
  formatBibtexLibrary,
  formatChicagoCitation,
  formatCitation,
  formatMlaCitation,
  formatRisEntry,
  formatRisLibrary,
  generateBibtexKey,
  slugifyExportName,
  type CitationBookInput,
} from "./citations";

describe("citations formatting", () => {
  const sampleBook: CitationBookInput = {
    title: "Seeing Like a State",
    author: "James C. Scott",
    isbn13: "9780300078152",
    release_date: "1998-03-01",
    note: "Seminar primary source",
  };

  it("formats APA 7th citations for single, multiple, translated, and missing-field books", () => {
    expect(formatApaCitation(sampleBook)).toBe(
      "Scott, J. C. (1998). Seeing Like a State.",
    );

    expect(
      formatApaCitation({
        title: "The Dawn of Everything",
        author: "David Graeber and David Wengrow",
        published_on: "2021-11-09",
      }),
    ).toBe("Graeber, D., & Wengrow, D. (2021). The Dawn of Everything.");

    expect(
      formatApaCitation({
        title: "The Memory Police",
        author: "Yoko Ogawa",
        translator: "Stephen Snyder",
        first_publication_year: 2019,
      }),
    ).toBe("Ogawa, Y. (2019). The Memory Police (S. Snyder, Trans.).");

    // Missing author and year (CustomListItem fallback)
    expect(
      formatApaCitation({
        title: "Untitled Notes",
        author: "",
      }),
    ).toBe("Untitled Notes. (n.d.).");

    // Missing year only
    expect(
      formatApaCitation({
        title: "How Infrastructure Works",
        author: "Deb Chachra",
      }),
    ).toBe("Chachra, D. (n.d.). How Infrastructure Works.");
  });

  it("formats MLA 9th citations with single, two, and three-plus authors", () => {
    expect(formatMlaCitation(sampleBook)).toBe(
      "Scott, James C. Seeing Like a State. 1998.",
    );

    expect(
      formatMlaCitation({
        title: "The Dawn of Everything",
        author: "David Graeber",
        additional_authors: "David Wengrow",
        release_date: "2021",
      }),
    ).toBe("Graeber, David, and David Wengrow. The Dawn of Everything. 2021.");

    expect(
      formatMlaCitation({
        title: "Design Patterns",
        author: "Erich Gamma",
        additional_authors: "Richard Helm, Ralph Johnson, John Vlissides",
        release_date: "1994",
      }),
    ).toBe("Gamma, Erich, et al. Design Patterns. 1994.");

    expect(
      formatMlaCitation({
        title: "The Memory Police",
        author: "Yoko Ogawa",
        translator: "Stephen Snyder",
      }),
    ).toBe("Ogawa, Yoko. The Memory Police. Translated by Stephen Snyder.");
  });

  it("formats Chicago 17th citations with contributors, translator, and missing-field fallbacks", () => {
    expect(formatChicagoCitation(sampleBook)).toBe(
      "Scott, James C. Seeing Like a State. 1998.",
    );

    expect(
      formatChicagoCitation({
        title: "Design Patterns",
        author: "Erich Gamma",
        additional_authors: "Richard Helm, Ralph Johnson, John Vlissides",
        release_date: "1994",
      }),
    ).toBe(
      "Gamma, Erich, Richard Helm, Ralph Johnson, and John Vlissides. Design Patterns. 1994.",
    );

    expect(
      formatChicagoCitation({
        title: "Anonymous Chronicle",
        author: null,
        release_date: null,
      }),
    ).toBe("Anonymous Chronicle.");
  });

  it("escapes LaTeX special characters in BibTeX values", () => {
    expect(
      escapeBibtexValue("A & B: 100% $5 #1 _test_ {braces} ~tilde^ \\slash"),
    ).toBe(
      "A \\& B: 100\\% \\$5 \\#1 \\_test\\_ \\{braces\\} \\textasciitilde{}tilde\\textasciicircum{} \\textbackslash{}slash",
    );
  });

  it("formats BibTeX entries and disambiguates duplicate keys cleanly", () => {
    const entry = formatBibtexEntry(sampleBook);
    expect(entry).toContain("@book{scott1998seeing,");
    expect(entry).toContain("author = {Scott, James C.}");
    expect(entry).toContain("title = {{Seeing Like a State}}");
    expect(entry).toContain("year = {1998}");
    expect(entry).toContain("isbn = {9780300078152}");
    expect(entry).toContain("note = {Seminar primary source}");

    const used = new Set<string>();
    expect(generateBibtexKey(sampleBook, used)).toBe("scott1998seeing");
    expect(generateBibtexKey(sampleBook, used)).toBe("scott1998seeinga");
    expect(generateBibtexKey(sampleBook, used)).toBe("scott1998seeingb");

    const library = formatBibtexLibrary([
      sampleBook,
      { ...sampleBook, note: "Second copy & edition #2" },
    ]);
    expect(library).toContain("@book{scott1998seeing,");
    expect(library).toContain("@book{scott1998seeinga,");
    expect(library).toContain("note = {Second copy \\& edition \\#2}");
    expect(library.endsWith("\n")).toBe(true);
  });

  it("includes publisher in APA, MLA, Chicago, BibTeX, and RIS when present", () => {
    const bookWithPublisher: CitationBookInput = {
      title: "The Years",
      author: "Annie Ernaux",
      translator: "Alison L. Strayer",
      publisher: "Fitzcarraldo Editions",
      imprint: "Fitzcarraldo Essays",
      first_publication_year: 2018,
      isbn13: "9781910695531",
    };

    expect(formatApaCitation(bookWithPublisher)).toBe(
      "Ernaux, A. (2018). The Years (A. L. Strayer, Trans.). Fitzcarraldo Editions.",
    );
    expect(formatMlaCitation(bookWithPublisher)).toBe(
      "Ernaux, Annie. The Years. Translated by Alison L. Strayer. Fitzcarraldo Editions, 2018.",
    );
    expect(formatChicagoCitation(bookWithPublisher)).toBe(
      "Ernaux, Annie. The Years. Translated by Alison L. Strayer. Fitzcarraldo Editions, 2018.",
    );

    const bibtex = formatBibtexEntry(bookWithPublisher);
    expect(bibtex).toContain("publisher = {Fitzcarraldo Editions}");

    const ris = formatRisEntry(bookWithPublisher);
    expect(ris).toContain("PB  - Fitzcarraldo Editions");

    // Non-translated book with publisher & special BibTeX chars
    const directBook: CitationBookInput = {
      title: "Seeing Like a State",
      author: "James C. Scott",
      publisher: "Yale University Press & Co.",
      release_date: "1998-03-01",
    };
    expect(formatApaCitation(directBook)).toBe(
      "Scott, J. C. (1998). Seeing Like a State. Yale University Press & Co.",
    );
    expect(formatMlaCitation(directBook)).toBe(
      "Scott, James C. Seeing Like a State. Yale University Press & Co., 1998.",
    );
    expect(formatChicagoCitation(directBook)).toBe(
      "Scott, James C. Seeing Like a State. Yale University Press & Co., 1998.",
    );
    expect(formatBibtexEntry(directBook)).toContain(
      "publisher = {Yale University Press \\& Co.}",
    );
    expect(formatRisEntry(directBook)).toContain(
      "PB  - Yale University Press & Co.",
    );
  });

  it("omits missing fields cleanly in BibTeX and RIS (CustomListItem parity)", () => {
    const customListItemLike: CitationBookInput = {
      title: "How Infrastructure Works",
      author: "Deb Chachra",
      isbn13: "9780593086599",
      note: "",
    };

    const bib = formatBibtexEntry(customListItemLike);
    expect(bib).toContain("@book{chachrandhow,");
    expect(bib).not.toContain("year =");
    expect(bib).not.toContain("translator =");
    expect(bib).not.toContain("note =");

    const ris = formatRisEntry(customListItemLike);
    expect(ris).toBe(
      [
        "TY  - BOOK",
        "TI  - How Infrastructure Works",
        "AU  - Chachra, Deb",
        "SN  - 9780593086599",
        "ER  - ",
      ].join("\r\n"),
    );
  });

  it("formats RIS entries and multi-book RIS libraries with CRLF endings", () => {
    const ris = formatRisLibrary([
      {
        title: "The Dawn of Everything",
        author: "David Graeber",
        additional_authors: "David Wengrow",
        isbn13: "9780374157357",
        published_on: "2021-11-09",
        translator: "Jane Doe",
        note: "Book club pick",
      },
      {
        title: "Untitled",
        author: "",
      },
    ]);

    expect(ris).toContain("TY  - BOOK\r\n");
    expect(ris).toContain("TI  - The Dawn of Everything\r\n");
    expect(ris).toContain("AU  - Graeber, David\r\n");
    expect(ris).toContain("AU  - Wengrow, David\r\n");
    expect(ris).toContain("A2  - Doe, Jane\r\n");
    expect(ris).toContain("DP  - Bookward\r\n");
    expect(ris).toContain("PY  - 2021\r\n");
    expect(ris).toContain("SN  - 9780374157357\r\n");
    expect(ris).toContain("N1  - Book club pick\r\n");
    expect(ris).toContain("ER  - \r\n\r\nTY  - BOOK\r\n");
    expect(ris.endsWith("ER  - \r\n")).toBe(true);
  });

  it("extracts and deduplicates authors cleanly", () => {
    expect(
      extractAuthors({
        author: "David Graeber and David Wengrow",
        additional_authors: "David Wengrow; Ada Lovelace",
      }),
    ).toEqual(["David Graeber", "David Wengrow", "Ada Lovelace"]);
  });

  it("dispatches formatCitation and formatBibliography across styles", () => {
    expect(formatCitation(sampleBook, "apa")).toContain("Scott, J. C.");
    expect(formatCitation(sampleBook, "mla")).toContain("Scott, James C.");
    expect(formatCitation(sampleBook, "chicago")).toContain("Scott, James C.");
    expect(formatCitation(sampleBook, "bibtex")).toContain("@book{scott1998seeing,");

    const bib = formatBibliography([
      sampleBook,
      { title: "Piranesi", author: "Susanna Clarke", published_on: "2020" },
    ]);
    expect(bib).toBe(
      "Scott, J. C. (1998). Seeing Like a State.\n\nClarke, S. (2020). Piranesi.",
    );
    expect(formatBibliography([])).toBe("");
    expect(formatBibtexLibrary([])).toBe("");
    expect(formatRisLibrary([])).toBe("");
  });

  it("builds dated slugs for reference export filenames", () => {
    const fixedDate = new Date(2026, 11, 23);
    expect(slugifyExportName("Nonfiction Research 2026!")).toBe(
      "nonfiction-research-2026",
    );
    expect(slugifyExportName("   ")).toBe("bookward-references");
    expect(
      buildReferenceExportFilename("Nonfiction Research 2026", "bibtex", fixedDate),
    ).toBe("nonfiction-research-2026-2026-12-23.bib");
    expect(
      buildReferenceExportFilename("Book Club Picks", "ris", fixedDate),
    ).toBe("book-club-picks-2026-12-23.ris");
  });

  it("copies citations via clipboard and reports failure gracefully", async () => {
    const writeText = vi.fn(async () => undefined);
    const ok = await copyCitationText("Scott, J. C. (1998).", "Copied APA.", {
      writeText,
    });
    expect(ok).toEqual({ error: false, message: "Copied APA." });
    expect(writeText).toHaveBeenCalledWith("Scott, J. C. (1998).");

    const missing = await copyCitationText("Scott", "Copied.", undefined);
    expect(missing).toEqual({
      error: true,
      message: CITATION_COPY_FAILURE_MESSAGE,
    });

    const failing = await copyCitationText("Scott", "Copied.", {
      writeText: async () => {
        throw new Error("denied");
      },
    });
    expect(failing).toEqual({
      error: true,
      message: CITATION_COPY_FAILURE_MESSAGE,
    });
  });

  it("downloads UTF-8 reference files via Blob URL and revokes object URLs", () => {
    const click = vi.fn();
    const remove = vi.fn();
    const appendChild = vi.fn();
    const fakeLink = {
      href: "",
      download: "",
      style: { display: "" },
      click,
      remove,
    } as unknown as HTMLAnchorElement;
    const createObjectURL = vi.fn(() => "blob:bookward-test-url");
    const revokeObjectURL = vi.fn();

    const result = downloadReferenceFile({
      content: formatBibtexLibrary([sampleBook]),
      filename: "nonfiction-2026-12-23.bib",
      format: "bibtex",
      itemCount: 1,
      doc: {
        createElement: () => fakeLink,
        body: { appendChild } as unknown as HTMLElement,
      },
      urlApi: { createObjectURL, revokeObjectURL },
    });

    expect(result).toEqual({
      error: false,
      message: "Downloaded BibTeX (.bib) for 1 book.",
    });
    expect(createObjectURL).toHaveBeenCalledTimes(1);
    const createdBlob = (createObjectURL.mock.calls[0] as unknown as [Blob])[0];
    expect(createdBlob).toBeInstanceOf(Blob);
    expect(createdBlob.type).toContain("charset=utf-8");
    expect(fakeLink.href).toBe("blob:bookward-test-url");
    expect(fakeLink.download).toBe("nonfiction-2026-12-23.bib");
    expect(appendChild).toHaveBeenCalledWith(fakeLink);
    expect(click).toHaveBeenCalledTimes(1);
    expect(remove).toHaveBeenCalledTimes(1);
    expect(revokeObjectURL).toHaveBeenCalledWith("blob:bookward-test-url");

    const emptyResult = downloadReferenceFile({
      content: "",
      filename: "empty.bib",
      format: "bibtex",
      itemCount: 0,
    });
    expect(emptyResult).toEqual({
      error: true,
      message: REFERENCE_DOWNLOAD_FAILURE_MESSAGE,
    });
  });
});
