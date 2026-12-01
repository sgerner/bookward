export const RESTORE_FENCE_DETAIL =
	'Profile database is unavailable because an interrupted restore has not been recovered. Restore a valid backup or ask an administrator to clear the restore journal.';

export function isRestoreFenceMessage(value: unknown): value is string {
	return value === RESTORE_FENCE_DETAIL;
}
