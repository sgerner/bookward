import type { RequestHandler } from './$types';
import { engineStatus, engine } from '#lib/server/engine.js';

const errorMessage = (error: unknown) =>
  error instanceof Error ? error.message : 'Could not load Librarr handoff history.';

export const GET: RequestHandler = async ({ url }) => {
  const rawCandidateId = url.searchParams.get('candidate_id');
  const params = new URLSearchParams();
  if (rawCandidateId !== null && rawCandidateId !== '') {
    const parsed = Number(rawCandidateId);
    if (!Number.isInteger(parsed) || parsed <= 0) {
      return Response.json({ message: 'Choose a valid recommendation.' }, { status: 400 });
    }
    params.set('candidate_id', String(parsed));
  }
  const suffix = params.toString() ? `?${params.toString()}` : '';
  try {
    return Response.json(await engine(`/api/librarr/handoffs${suffix}`));
  } catch (error) {
    return Response.json({ message: errorMessage(error) }, { status: engineStatus(error) });
  }
};
