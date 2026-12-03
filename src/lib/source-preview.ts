export type SourcePreviewSummaryInput = {
  count: number;
  rawCount: number;
  untaggedCount?: number;
  includeGenres: string;
};

export function formatSourcePreviewSummary(
  preview: SourcePreviewSummaryInput,
): string {
  const untaggedCount = preview.untaggedCount ?? 0;
  const hasInclude = preview.includeGenres.trim().length > 0;
  if (hasInclude && untaggedCount > 0 && preview.rawCount > 0) {
    return preview.count === 0
      ? `Preview matched 0 of ${preview.rawCount} book${preview.rawCount === 1 ? "" : "s"} directly; ${untaggedCount} untagged book${untaggedCount === 1 ? "" : "s"} will be verified in catalog audits.`
      : `Preview matched ${preview.count} of ${preview.rawCount} book${preview.rawCount === 1 ? "" : "s"} (${untaggedCount} untagged queued for catalog verification).`;
  }
  return preview.count === 0
    ? `Preview matched 0 of ${preview.rawCount} book${preview.rawCount === 1 ? "" : "s"}. Saving zero-match filters will keep existing candidates.`
    : `Preview matched ${preview.count} of ${preview.rawCount} book${preview.rawCount === 1 ? "" : "s"}.`;
}
