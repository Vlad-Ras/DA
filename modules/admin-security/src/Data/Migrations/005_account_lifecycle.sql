ALTER TABLE da_admin.users
    ADD COLUMN IF NOT EXISTS email VARCHAR(320),
    ADD COLUMN IF NOT EXISTS email_verified_at TIMESTAMPTZ,
    ADD COLUMN IF NOT EXISTS must_change_password BOOLEAN NOT NULL DEFAULT FALSE,
    ADD COLUMN IF NOT EXISTS password_changed_at TIMESTAMPTZ,
    ADD COLUMN IF NOT EXISTS last_login_at TIMESTAMPTZ;

CREATE UNIQUE INDEX IF NOT EXISTS ux_da_admin_users_email_lower
    ON da_admin.users (LOWER(email))
    WHERE email IS NOT NULL;

CREATE TABLE IF NOT EXISTS da_admin.bootstrap_state (
    singleton BOOLEAN PRIMARY KEY DEFAULT TRUE CHECK (singleton = TRUE),
    completed_at TIMESTAMPTZ,
    administrator_id UUID REFERENCES da_admin.users(id) ON DELETE RESTRICT
);
INSERT INTO da_admin.bootstrap_state(singleton)
VALUES (TRUE) ON CONFLICT (singleton) DO NOTHING;

CREATE TABLE IF NOT EXISTS da_admin.account_tokens (
    id UUID PRIMARY KEY,
    user_id UUID NOT NULL REFERENCES da_admin.users(id) ON DELETE CASCADE,
    token_hash BYTEA NOT NULL UNIQUE,
    purpose VARCHAR(32) NOT NULL CHECK (purpose IN ('email_verification', 'password_recovery')),
    expires_at TIMESTAMPTZ NOT NULL,
    consumed_at TIMESTAMPTZ,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS ix_da_admin_account_tokens_user
    ON da_admin.account_tokens(user_id, purpose);

CREATE TABLE IF NOT EXISTS da_admin.partner_invitations (
    id UUID PRIMARY KEY,
    invited_by UUID NOT NULL REFERENCES da_admin.users(id) ON DELETE RESTRICT,
    token_hash BYTEA NOT NULL UNIQUE,
    expires_at TIMESTAMPTZ NOT NULL,
    accepted_at TIMESTAMPTZ,
    accepted_user_id UUID REFERENCES da_admin.users(id) ON DELETE RESTRICT,
    revoked_at TIMESTAMPTZ,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS da_admin.email_outbox (
    id UUID PRIMARY KEY,
    recipient VARCHAR(320) NOT NULL,
    subject VARCHAR(998) NOT NULL,
    body TEXT NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    available_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    sent_at TIMESTAMPTZ,
    attempts INTEGER NOT NULL DEFAULT 0 CHECK (attempts >= 0),
    last_error_code VARCHAR(128),
    worker_id VARCHAR(128),
    lease_expires_at TIMESTAMPTZ
);
CREATE INDEX IF NOT EXISTS ix_da_admin_email_outbox_queue
    ON da_admin.email_outbox(available_at, created_at)
    WHERE sent_at IS NULL;
