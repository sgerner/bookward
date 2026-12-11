import type { RequestHandler } from './$types';
import { engine, engineStatus } from '#lib/server/engine.js';

const RESPONSE_HEADERS = {
	'cache-control': 'private, no-store'
} as const;

type EngineAdminSession = {
	session_id: string;
	client_label: string;
	auth_method: 'password' | 'oidc';
	ip_prefix: string;
	created_at: string;
	last_seen_at: string;
	idle_expires_at: string;
	absolute_expires_at: string;
	is_current?: boolean;
};

export const GET: RequestHandler = async ({ params }) => {
	const accountId = (params.accountId || '').trim();
	if (!accountId || accountId.length > 128) {
		return Response.json(
			{ message: 'Choose a valid account.' },
			{ status: 400, headers: RESPONSE_HEADERS }
		);
	}
	try {
		const data = await engine<{
			account_id?: string;
			sessions?: EngineAdminSession[];
		}>(`/admin/accounts/${encodeURIComponent(accountId)}/sessions`);
		return Response.json(
			{
				account_id: data.account_id ?? accountId,
				sessions: Array.isArray(data.sessions) ? data.sessions : []
			},
			{ headers: RESPONSE_HEADERS }
		);
	} catch (error) {
		return Response.json(
			{
				message:
					error instanceof Error ? error.message : 'Active sessions could not be loaded.'
			},
			{ status: engineStatus(error), headers: RESPONSE_HEADERS }
		);
	}
};
