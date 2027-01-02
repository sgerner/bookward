import { describe, expect, it } from "vitest";
import {
  compareAuthorsForFiling,
  compareByFilingAuthor,
  compareByFilingTitle,
  compareTitlesForFiling,
  computeAuthorFilingKey,
  computeTitleFilingKey,
} from "./filing-sort.js";
import { sortReadingHistory } from "./page-state.js";
import { sortShortlistBooks } from "./shortlist-picker.js";

describe("computeTitleFilingKey", () => {
  it("strips leading English articles when followed by another word", () => {
    expect(computeTitleFilingKey("The Left Hand of Darkness")).toBe(
      "Left Hand of Darkness",
    );
    expect(computeTitleFilingKey("A Wizard of Earthsea")).toBe(
      "Wizard of Earthsea",
    );
    expect(computeTitleFilingKey("An Ember in the Ashes")).toBe(
      "Ember in the Ashes",
    );
    expect(computeTitleFilingKey("the dispossessed")).toBe("dispossessed");
    expect(computeTitleFilingKey("  The   Dispossessed  ")).toBe("Dispossessed");
  });

  it("strips leading quotes and punctuation before checking articles", () => {
    expect(computeTitleFilingKey('"The Left Hand of Darkness"')).toBe(
      'Left Hand of Darkness"',
    );
    expect(computeTitleFilingKey("“A Wizard of Earthsea”")).toBe(
      "Wizard of Earthsea”",
    );
    expect(computeTitleFilingKey("'An Ember in the Ashes'")).toBe(
      "Ember in the Ashes'",
    );
    expect(computeTitleFilingKey("...And Then There Were None")).toBe(
      "And Then There Were None",
    );
    expect(computeTitleFilingKey('The "Good" Earth')).toBe('Good" Earth');
  });

  it("preserves article-only titles, punctuation-only titles, and non-English articles", () => {
    expect(computeTitleFilingKey("The")).toBe("The");
    expect(computeTitleFilingKey("A")).toBe("A");
    expect(computeTitleFilingKey("An")).toBe("An");
    expect(computeTitleFilingKey("The   ")).toBe("The");
    expect(computeTitleFilingKey("The ...")).toBe("The ...");
    expect(computeTitleFilingKey("...")).toBe("...");
    expect(computeTitleFilingKey("'A' Is for Alibi")).toBe("A' Is for Alibi");
    expect(computeTitleFilingKey("Le Petit Prince")).toBe("Le Petit Prince");
    expect(computeTitleFilingKey("Der Prozess")).toBe("Der Prozess");
    expect(computeTitleFilingKey("")).toBe("");
    expect(computeTitleFilingKey("   ")).toBe("");
    expect(computeTitleFilingKey(null)).toBe("");
    expect(computeTitleFilingKey(undefined)).toBe("");
  });
});

describe("computeAuthorFilingKey", () => {
  it("inverts standard first-last names to surname-first order", () => {
    expect(computeAuthorFilingKey("Isaac Asimov")).toBe("Asimov, Isaac");
    expect(computeAuthorFilingKey("Octavia E. Butler")).toBe(
      "Butler, Octavia E.",
    );
    expect(computeAuthorFilingKey("Emily St. John Mandel")).toBe(
      "Mandel, Emily St. John",
    );
  });

  it("keeps surname particles attached to the surname", () => {
    expect(computeAuthorFilingKey("Ursula K. Le Guin")).toBe(
      "Le Guin, Ursula K.",
    );
    expect(computeAuthorFilingKey("Ludwig van Beethoven")).toBe(
      "van Beethoven, Ludwig",
    );
    expect(computeAuthorFilingKey("Leonardo da Vinci")).toBe(
      "da Vinci, Leonardo",
    );
    expect(computeAuthorFilingKey("Charles de Gaulle")).toBe(
      "de Gaulle, Charles",
    );
    expect(computeAuthorFilingKey("Erich von Däniken")).toBe(
      "von Däniken, Erich",
    );
    expect(computeAuthorFilingKey("John St. Clair")).toBe("St. Clair, John");
    expect(computeAuthorFilingKey("Juan de la Cruz")).toBe("de la Cruz, Juan");
    expect(computeAuthorFilingKey("Le Guin")).toBe("Le Guin");
  });

  it("detaches trailing generational suffixes out of the surname token", () => {
    expect(computeAuthorFilingKey("Martin Luther King Jr.")).toBe(
      "King, Martin Luther, Jr.",
    );
    expect(computeAuthorFilingKey("Martin Luther King, Jr.")).toBe(
      "King, Martin Luther, Jr.",
    );
    expect(computeAuthorFilingKey("Walter M. Miller Jr")).toBe(
      "Miller, Walter M., Jr",
    );
    expect(computeAuthorFilingKey("John Smith III")).toBe("Smith, John, III");
    expect(computeAuthorFilingKey("Henry Ford II")).toBe("Ford, Henry, II");
    expect(computeAuthorFilingKey("George Foreman Sr.")).toBe(
      "Foreman, George, Sr.",
    );
    expect(computeAuthorFilingKey("King, Martin Luther, Jr.")).toBe(
      "King, Martin Luther, Jr.",
    );
    expect(computeAuthorFilingKey("King, Jr., Martin Luther")).toBe(
      "King, Martin Luther, Jr.",
    );
  });

  it("handles mononyms, already-inverted names, multi-author strings, and empty values", () => {
    expect(computeAuthorFilingKey("Plato")).toBe("Plato");
    expect(computeAuthorFilingKey("Aristotle")).toBe("Aristotle");
    expect(computeAuthorFilingKey("Asimov, Isaac")).toBe("Asimov, Isaac");
    expect(computeAuthorFilingKey("Le Guin, Ursula K.")).toBe(
      "Le Guin, Ursula K.",
    );
    expect(computeAuthorFilingKey("Terry Pratchett & Neil Gaiman")).toBe(
      "Pratchett, Terry",
    );
    expect(computeAuthorFilingKey("N. K. Jemisin; Ted Chiang")).toBe(
      "Jemisin, N. K.",
    );
    expect(computeAuthorFilingKey("")).toBe("");
    expect(computeAuthorFilingKey("   ")).toBe("");
    expect(computeAuthorFilingKey(null)).toBe("");
    expect(computeAuthorFilingKey(undefined)).toBe("");
  });
});

describe("filing comparators", () => {
  it("compares titles case-insensitively and accent-insensitively with deterministic tie-breakers", () => {
    expect(
      compareTitlesForFiling("The Dispossessed", "An Ember in the Ashes"),
    ).toBeLessThan(0);
    expect(
      compareTitlesForFiling("An Ember in the Ashes", "A Wizard of Earthsea"),
    ).toBeLessThan(0);
    expect(compareTitlesForFiling("Éloge", "Ember")).toBeLessThan(0);
    expect(compareTitlesForFiling("Book 2", "Book 10")).toBeLessThan(0);
    expect(
      compareTitlesForFiling("Dispossessed", "The Dispossessed"),
    ).toBeLessThan(0);
    expect(compareTitlesForFiling("Dune", "")).toBeLessThan(0);
    expect(compareTitlesForFiling("", "Dune")).toBeGreaterThan(0);
  });

  it("compares authors by surname, places empty authors last, and tie-breaks by title filing key", () => {
    expect(
      compareAuthorsForFiling("Isaac Asimov", "Martin Luther King Jr."),
    ).toBeLessThan(0);
    expect(
      compareAuthorsForFiling("Martin Luther King Jr.", "Ursula K. Le Guin"),
    ).toBeLessThan(0);
    expect(
      compareAuthorsForFiling("Ursula K. Le Guin", "Plato"),
    ).toBeLessThan(0);
    expect(compareAuthorsForFiling("Plato", "")).toBeLessThan(0);
    expect(compareAuthorsForFiling(null, "Isaac Asimov")).toBeGreaterThan(0);

    const leGuinBooks = [
      { title: "A Wizard of Earthsea", author: "Ursula K. Le Guin" },
      { title: "The Left Hand of Darkness", author: "Ursula K. Le Guin" },
      { title: "The Dispossessed", author: "Ursula K. Le Guin" },
    ];
    expect([...leGuinBooks].sort(compareByFilingAuthor).map((b) => b.title)).toEqual([
      "The Dispossessed",
      "The Left Hand of Darkness",
      "A Wizard of Earthsea",
    ]);

    expect(
      [...leGuinBooks].sort(compareByFilingTitle).map((b) => b.title),
    ).toEqual([
      "The Dispossessed",
      "The Left Hand of Darkness",
      "A Wizard of Earthsea",
    ]);
  });

  it("produces identical title and author filing order in Reading History and Shortlist", () => {
    const books = [
      { id: 1, title: "A Wizard of Earthsea", author: "Ursula K. Le Guin" },
      { id: 2, title: "An Ember in the Ashes", author: "Sabaa Tahir" },
      { id: 3, title: "The Dispossessed", author: "Ursula K. Le Guin" },
      { id: 4, title: "Foundation", author: "Isaac Asimov" },
      { id: 5, title: "Stride Toward Freedom", author: "Martin Luther King Jr." },
      { id: 6, title: "The Republic", author: "Plato" },
      { id: 7, title: "Untitled Fragment", author: "" },
    ];

    const historyItems = books.map((book) => ({
      ...book,
      rating: 4,
      read_at: "2026-01-01",
      created_at: "2026-01-01T00:00:00Z",
      algorithm_score: 80,
    }));
    const shortlistItems = books.map((book) => ({
      ...book,
      score: 80,
    }));

    const historyByTitle = sortReadingHistory(historyItems, "title").map(
      (b) => b.title,
    );
    const shortlistByTitle = sortShortlistBooks(shortlistItems, "title").map(
      (b) => b.title,
    );
    expect(historyByTitle).toEqual([
      "The Dispossessed",
      "An Ember in the Ashes",
      "Foundation",
      "The Republic",
      "Stride Toward Freedom",
      "Untitled Fragment",
      "A Wizard of Earthsea",
    ]);
    expect(shortlistByTitle).toEqual(historyByTitle);

    const historyByAuthor = sortReadingHistory(historyItems, "author").map(
      (b) => b.title,
    );
    const shortlistByAuthor = sortShortlistBooks(shortlistItems, "author").map(
      (b) => b.title,
    );
    expect(historyByAuthor).toEqual([
      "Foundation", // Asimov, Isaac
      "Stride Toward Freedom", // King, Martin Luther, Jr.
      "The Dispossessed", // Le Guin, Ursula K. (D before W)
      "A Wizard of Earthsea", // Le Guin, Ursula K.
      "The Republic", // Plato
      "An Ember in the Ashes", // Tahir, Sabaa
      "Untitled Fragment", // empty author last
    ]);
    expect(shortlistByAuthor).toEqual(historyByAuthor);
  });
});

describe("author filing for multi-author and annotated strings", () => {
  it("files under the first author, not a later one or an annotation", () => {
    for (const author of [
      "Neil Gaiman, Terry Pratchett",
      "Neil Gaiman and Terry Pratchett",
      "Neil Gaiman et al.",
      "Neil Gaiman (Editor)",
    ]) {
      expect(computeAuthorFilingKey(author), author).toBe("Gaiman, Neil");
    }
    expect(computeAuthorFilingKey("Jane Doe, PhD")).toBe("Doe, Jane, PhD");
  });

  it("keeps inverted names with compound surnames", () => {
    expect(computeAuthorFilingKey("Le Guin, Ursula K.")).toBe("Le Guin, Ursula K.");
    expect(computeAuthorFilingKey("García Márquez, Gabriel")).toBe(
      "García Márquez, Gabriel",
    );
  });

  it("orders one author's books by title across both name spellings", () => {
    const books = [
      { title: "Beta", author: "Ann Lee" },
      { title: "Alpha", author: "Lee, Ann" },
    ];
    expect([...books].sort(compareByFilingAuthor).map((b) => b.title)).toEqual([
      "Alpha",
      "Beta",
    ]);
  });
});
