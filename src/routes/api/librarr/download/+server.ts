import type { RequestHandler } from './$types';
import { LIBRARR_REQUEST_TIMEOUT_MS, engineStatus, engine } from '#lib/server/engine.js';

const errorMessage = (error: unknown) => error instanceof Error ? error.message : 'Librarr download failed.';

export const POST: RequestHandler = async ({ request }) => {
  const payload = await request.json().catch(() => null) as { media_type?: unknown; candidate_id?: unknown; run_id?: unknown; result?: unknown } | null;
  const mediaType = payload?.media_type;
  if (!payload || !['ebook', 'audiobook'].includes(String(mediaType)) || !payload.result || typeof payload.result !== 'object' || Array.isArray(payload.result)) {
    return Response.json({ message: 'Choose a valid Librarr result and media type.' }, { status: 400 });
  }
  const candidateId = payload.candidate_id == null ? undefined : Number(payload.candidate_id);
  if (candidateId !== undefined && (!Number.isInteger(candidateId) || candidateId <= 0)) {
    return Response.json({ message: 'Choose a valid recommendation.' }, { status: 400 });
  }
  let runId: string | undefined;
  if (payload.run_id !== undefined && payload.run_id !== null && payload.run_id !== '') {
    if (typeof payload.run_id !== 'string') {
      return Response.json({ message: 'Choose a valid recommendation run.' }, { status: 400 });
    }
    const trimmed = payload.run_id.trim();
    if (trimmed && (trimmed.length < 8 || trimmed.length > 128)) {
      return Response.json({ message: 'Choose a valid recommendation run.' }, { status: 400 });
    }
    runId = trimmed || undefined;
  }
  try {
    return Response.json(await engine('/api/librarr/download', {
      method: 'POST',
      body: JSON.stringify({
        media_type: mediaType,
        candidate_id: candidateId,
        ...(runId ? { run_id: runId } : {}),
        result: payload.result,
      }),
    }, LIBRARR_REQUEST_TIMEOUT_MS));
  } catch (error) {
    return Response.json({ message: errorMessage(error) }, { status: engineStatus(error) });
  }
};
