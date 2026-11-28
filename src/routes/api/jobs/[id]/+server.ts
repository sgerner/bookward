import type { RequestHandler } from "./$types";
import { engine, engineStatus } from "#lib/server/engine.js";

type EngineJobResponse = {
  id: string;
  kind: string;
  status: string;
  error?: string | null;
  created_at?: string | null;
  started_at?: string | null;
  finished_at?: string | null;
};

const JOB_ID_RE = /^[A-Za-z0-9][A-Za-z0-9._:-]{0,127}$/;

const errorMessage = (error: unknown) =>
  error instanceof Error ? error.message : "Job status could not be loaded.";

export const GET: RequestHandler = async ({ params }) => {
  const rawId = typeof params.id === "string" ? params.id.trim() : "";
  if (!rawId || !JOB_ID_RE.test(rawId)) {
    return Response.json({ message: "Choose a valid job ID." }, { status: 400 });
  }

  try {
    const job = await engine<EngineJobResponse>(`/api/jobs/${encodeURIComponent(rawId)}`);
    return Response.json({
      id: job.id,
      kind: job.kind,
      status: job.status,
      error: job.error ?? null,
      created_at: job.created_at ?? null,
      started_at: job.started_at ?? null,
      finished_at: job.finished_at ?? null,
    });
  } catch (error) {
    return Response.json({ message: errorMessage(error) }, { status: engineStatus(error) });
  }
};
