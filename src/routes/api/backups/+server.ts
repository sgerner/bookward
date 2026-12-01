import type { RequestHandler } from "./$types";
import { fallbackBackupStatus, type BackupStatus } from "#lib/backup-status.js";
import { engine, engineStatus } from "#lib/server/engine.js";

export const GET: RequestHandler = async ({ request }) => {
  try {
    const status = await engine<BackupStatus>("/api/backups", { signal: request.signal });
    return Response.json({ ...fallbackBackupStatus, ...status });
  } catch (error) {
    return Response.json(
      { message: "Backup status could not be loaded." },
      { status: engineStatus(error) },
    );
  }
};
