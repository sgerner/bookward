export type BackupSnapshot = {
  id: string;
  created_at: string;
  size_bytes: number;
  trigger?: "scheduled" | "manual" | "safety" | "unknown" | string | null;
  reads_count?: number | null;
  shortlist_count?: number | null;
  sources_count?: number | null;
  unreadable_secrets_count?: number | null;
};

export type BackupStatus = {
  enabled: boolean;
  interval_hours: number;
  retention_count: number;
  recovery_hold?: boolean;
  recovery_hold_at?: string | null;
  retention_paused?: boolean;
  last_success_at: string | null;
  last_error: string | null;
  next_backup_at: string | null;
  backups: Array<BackupSnapshot>;
  retention_enabled?: boolean;
  evidence_rotation_enabled?: boolean;
  database_size_bytes?: number;
  wal_size_bytes?: number;
  live_size_bytes?: number;
  reclaimable_bytes?: number;
  backup_total_size_bytes?: number;
  auto_vacuum_mode?: "none" | "full" | "incremental";
  evidence_used_bytes?: number;
  evidence_quota_bytes?: number;
  evidence_high_watermark_bytes?: number;
  evidence_low_watermark_bytes?: number;
  evidence_usage_ratio?: number;
  evidence_status?: "healthy" | "warning" | "exceeded";
  evidence_complete_runs?: number;
  evidence_incomplete_runs?: number;
};

export const fallbackBackupStatus: BackupStatus = {
  enabled: false,
  interval_hours: 0,
  retention_count: 0,
  recovery_hold: false,
  recovery_hold_at: null,
  retention_paused: false,
  last_success_at: null,
  last_error: null,
  next_backup_at: null,
  backups: [],
  retention_enabled: false,
  evidence_rotation_enabled: false,
  database_size_bytes: 0,
  wal_size_bytes: 0,
  live_size_bytes: 0,
  reclaimable_bytes: 0,
  backup_total_size_bytes: 0,
  auto_vacuum_mode: "incremental",
  evidence_used_bytes: 0,
  evidence_quota_bytes: 2 * 1024 * 1024 * 1024,
  evidence_high_watermark_bytes: Math.floor(2 * 1024 * 1024 * 1024 * 0.8),
  evidence_low_watermark_bytes: Math.floor(2 * 1024 * 1024 * 1024 * 0.65),
  evidence_usage_ratio: 0,
  evidence_status: "healthy",
  evidence_complete_runs: 0,
  evidence_incomplete_runs: 0,
};
