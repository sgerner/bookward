import type { RequestHandler } from "./$types";
import {
  normalizeChallengeShortlistOptions,
  normalizeReadingChallenges,
} from "#lib/reading-challenges.js";
import { engine, engineStatus } from "#lib/server/engine.js";

const errorMessage = (error: unknown) =>
  error instanceof Error ? error.message : "Reading challenges could not be loaded.";

export const GET: RequestHandler = async () => {
  try {
    const payload = await engine<{
      challenges?: unknown;
      shortlist_books?: unknown;
    }>("/api/challenges");
    return Response.json({
      challenges: normalizeReadingChallenges(payload?.challenges ?? []),
      shortlist_books: normalizeChallengeShortlistOptions(
        payload?.shortlist_books ?? [],
      ),
    });
  } catch (error) {
    return Response.json(
      { message: errorMessage(error) },
      { status: engineStatus(error) },
    );
  }
};
