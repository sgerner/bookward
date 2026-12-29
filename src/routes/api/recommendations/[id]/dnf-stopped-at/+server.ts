import type { RequestHandler } from "./$types";
import { parseCandidateId } from "#lib/reading-history-reviews.js";
import { engine, engineStatus } from "#lib/server/engine.js";

type ClearDnfStoppedAtResponse = {
  id: number;
  dnf_stopped_at: string | null;
  status: string;
  job_id: string | null;
};

const clearErrorMessage = (error: unknown) =>
  error instanceof Error ? error.message : "Stopping note could not be cleared.";

export const DELETE: RequestHandler = async ({ params }) => {
  const parsedId = parseCandidateId(params.id);
  if (!parsedId.ok) {
    return Response.json({ message: parsedId.message }, { status: 400 });
  }

  try {
    const updated = await engine<ClearDnfStoppedAtResponse>(
      `/api/recommendations/${parsedId.value}/dnf-stopped-at`,
      {
        method: "DELETE",
      },
    );
    return Response.json({
      id: updated.id,
      dnf_stopped_at: null,
      status: updated.status,
      job_id: updated.job_id ?? null,
    });
  } catch (error) {
    return Response.json(
      { message: clearErrorMessage(error) },
      { status: engineStatus(error) },
    );
  }
};
