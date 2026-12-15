export const BOOKWARD_CSV_TEMPLATE_FILENAME = "bookward-import-template.csv";

export const BOOKWARD_CSV_TEMPLATE_HEADERS = [
  "Title",
  "Author",
  "Rating",
  "Status",
  "Date Read",
  "ISBN",
  "Tags",
] as const;

export const BOOKWARD_CSV_TEMPLATE_CONTENT = [
  BOOKWARD_CSV_TEMPLATE_HEADERS.join(","),
  "The Left Hand of Darkness,Ursula K. Le Guin,5,read,2025-01-15,9780441478125,sci-fi-classics",
  "",
].join("\n");

export function downloadCsvTemplate(): void {
  if (typeof document === "undefined" || typeof URL === "undefined") {
    return;
  }
  const blob = new Blob([BOOKWARD_CSV_TEMPLATE_CONTENT], {
    type: "text/csv;charset=utf-8",
  });
  const url = URL.createObjectURL(blob);
  const link = document.createElement("a");
  link.href = url;
  link.download = BOOKWARD_CSV_TEMPLATE_FILENAME;
  link.style.display = "none";
  document.body.appendChild(link);
  try {
    link.click();
  } finally {
    link.remove();
    URL.revokeObjectURL(url);
  }
}
