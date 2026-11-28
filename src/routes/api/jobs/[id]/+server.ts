import type { RequestHandler } from "./$types";
import { engine, engineStatus } from "#lib/server/engine.js";

type EngineJobRecord = {
  id: string;
  kind?: string;
  status?: string;
  error?: string | null;
  created_at?: string | null;
  updated_at?: string | null;
};

const JOB_ID_PATTERN = /^[A-Za-z0-9][A-Za-z0-9._:-]{0,127}$/;

const errorMessage = (error: unknown) =>
  error instanceof Error ? error.message : "Job status could not be loaded.";

export const GET: RequestHandler = async ({ params }) => {
  const id = (params.id ?? "").trim();
  if (!JOB_ID_PATTERN.test(id)) {
    return Response.json({ message: "Choose a valid job ID." }, { status: 400 });
  }

  try {
    const job = await engine<EngineJobRecord>(`/api/jobs/${encodeURIComponent(id)}`);
    return Response.json({
      id: String(job.id ?? id),
      kind: String(job.kind ?? ""),
      status: String(job.status ?? ""),
      error: job.error ?? null,
      created_at: job.created_at ?? null,
      updated_at: job.updated_at ?? null,
    });
  } catch (error) {
    return Response.json({ message: errorMessage(error) }, { status: engineStatus(error) });
  }
};
