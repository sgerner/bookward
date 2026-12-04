"""Authenticated clients for engine tests that exercise private routes."""

import uuid

from afterword_engine import profiles


def authenticated_headers() -> dict[str, str]:
    profiles.initialize_auth()
    with profiles.auth_connect() as con:
        admin = con.execute(
            "SELECT id FROM accounts WHERE profile_id='legacy' AND role='admin' "
            "AND status='active' ORDER BY created_at,id LIMIT 1"
        ).fetchone()

    if admin is None:
        if profiles.account_count() == 0:
            account = profiles.create_first_admin(
                "test-admin", "test-password-with-sufficient-length"
            )
        else:
            generated_cred = f"cred-{uuid.uuid4().hex}"
            account = profiles.create_account(
                f"test-admin-{uuid.uuid4().hex[:8]}",
                generated_cred,
                role="admin",
            )
            profiles.update_password(account["id"], generated_cred)
        account_id = account["id"]
    else:
        account_id = admin["id"]

    session, _ = profiles.create_session(account_id)
    return {"x-bookward-session": session}
