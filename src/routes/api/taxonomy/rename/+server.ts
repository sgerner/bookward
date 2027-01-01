import type { RequestHandler } from "./$types";
import {
  normalizeMetadataTaxonomySummaries,
  parseTaxonomyField,
  parseTaxonomyValuePayload,
  type MetadataTaxonomyRenameResult,
} from "#lib/metadata-taxonomy.js";
import { engine, engineStatus } from "#lib/server/engine.js";

const renameErrorMessage = (error: unknown) =>
  error instanceof Error
    ? error.message
    : "Metadata value could not be renamed.";

export const POST: RequestHandler = async ({ request }) => {
  let body: unknown;
  try {
    body = await request.json();
  } catch {
    return Response.json(
      { message: "Send a valid JSON request body." },
      { status: 400 },
    );
  }
  if (!body || typeof body !== "object" || Array.isArray(body)) {
    return Response.json(
      { message: "Send a valid JSON request body." },
      { status: 400 },
    );
  }

  const record = body as Record<string, unknown>;
  const parsedField = parseTaxonomyField(record.field);
  if (!parsedField.ok) {
    return Response.json({ message: parsedField.message }, { status: 400 });
  }

  const parsedFrom = parseTaxonomyValuePayload(
    parsedField.value,
    record.from_value,
    "Source value is required.",
  );
  if (!parsedFrom.ok) {
    return Response.json({ message: parsedFrom.message }, { status: 400 });
  }

  const parsedTo = parseTaxonomyValuePayload(
    parsedField.value,
    record.to_value,
    "New value is required.",
  );
  if (!parsedTo.ok) {
    return Response.json({ message: parsedTo.message }, { status: 400 });
  }

  if (parsedFrom.value === parsedTo.value) {
    return Response.json(
      { message: "New value must be different from the current value." },
      { status: 400 },
    );
  }

  try {
    const result = await engine<Partial<MetadataTaxonomyRenameResult>>(
      "/api/taxonomy/rename",
      {
        method: "POST",
        body: JSON.stringify({
          field: parsedField.value,
          from_value: parsedFrom.value,
          to_value: parsedTo.value,
        }),
      },
    );
    const updatedReads = Number(result.updated_reads ?? 0);
    const updatedCandidates = Number(result.updated_candidates ?? 0);
    const updatedShortlist = Number(result.updated_shortlist ?? 0);
    const updatedCopies = Number(result.updated_copies ?? 0);
    const updatedCompletions = Number(result.updated_completions ?? 0);
    const updatedEntityNotes = Number(result.updated_entity_notes ?? 0);
    const updatedHeldSeries = Number(result.updated_held_series ?? 0);
    const updatedMutedSeries = Number(result.updated_muted_series ?? 0);
    const updatedPresets = Number(result.updated_presets ?? 0);
    const totalUpdated = Number(
      result.total_updated ??
        updatedReads +
          updatedCandidates +
          updatedCopies +
          updatedCompletions +
          updatedEntityNotes +
          updatedHeldSeries +
          updatedMutedSeries +
          updatedPresets,
    );

    const responseBody: Record<string, unknown> = {
      field: result.field ?? parsedField.value,
      from_value: result.from_value ?? parsedFrom.value,
      to_value: result.to_value ?? parsedTo.value,
      merged: Boolean(result.merged),
      updated_reads: updatedReads,
      updated_candidates: updatedCandidates,
      updated_shortlist: updatedShortlist,
      updated_copies: updatedCopies,
      updated_completions: updatedCompletions,
      updated_entity_notes: updatedEntityNotes,
      updated_held_series: updatedHeldSeries,
      updated_muted_series: updatedMutedSeries,
      updated_presets: updatedPresets,
      total_updated: totalUpdated,
      values: normalizeMetadataTaxonomySummaries(result.values),
    };
    if (Array.isArray(result.saved_filter_presets)) {
      responseBody.saved_filter_presets = result.saved_filter_presets;
    }
    if (Array.isArray(result.held_series)) {
      responseBody.held_series = result.held_series;
    }
    if (Array.isArray(result.muted_series)) {
      responseBody.muted_series = result.muted_series;
    }
    return Response.json(responseBody);
  } catch (error) {
    return Response.json(
      { message: renameErrorMessage(error) },
      { status: engineStatus(error) },
    );
  }
};
