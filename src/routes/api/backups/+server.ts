import type { RequestHandler } from "./$types";
import { fallbackBackupStatus, type BackupStatus } from "#lib/backup-status.js";
import { engine, engineStatus } from "#lib/server/engine.js";

export const GET: RequestHandler = async ({ request }) => {
  try {
    const status = await engine<BackupStatus>("/api/backups", { signal: request.signal });
    return Response.json({
      ...fallbackBackupStatus,
      ...status,
      recovery_hold: Boolean(status.recovery_hold),
      recovery_hold_at: status.recovery_hold_at ?? null,
      retention_paused: Boolean(status.retention_paused ?? status.recovery_hold),
    });
  } catch (error) {
    return Response.json(
      { message: "Backup status could not be loaded." },
      { status: engineStatus(error) },
    );
  }
};
