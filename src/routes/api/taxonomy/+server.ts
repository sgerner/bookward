import type { RequestHandler } from "./$types";
import {
  getTaxonomyCategoryConfig,
  normalizeMetadataTaxonomySummaries,
  parseTaxonomyField,
  type MetadataTaxonomySummaryResponse,
} from "#lib/metadata-taxonomy.js";
import { engine, engineStatus } from "#lib/server/engine.js";

const loadErrorMessage = (error: unknown) =>
  error instanceof Error
    ? error.message
    : "Metadata taxonomy values could not be loaded.";

export const GET: RequestHandler = async ({ url }) => {
  const parsedField = parseTaxonomyField(url.searchParams.get("field"));
  if (!parsedField.ok) {
    return Response.json({ message: parsedField.message }, { status: 400 });
  }

  try {
    const payload = await engine<Partial<MetadataTaxonomySummaryResponse>>(
      `/api/taxonomy?field=${encodeURIComponent(parsedField.value)}`,
    );
    const config = getTaxonomyCategoryConfig(parsedField.value);
    return Response.json({
      field: parsedField.value,
      max_length: Number(payload?.max_length ?? config.maxLength),
      values: normalizeMetadataTaxonomySummaries(payload?.values),
    });
  } catch (error) {
    return Response.json(
      { message: loadErrorMessage(error) },
      { status: engineStatus(error) },
    );
  }
};
