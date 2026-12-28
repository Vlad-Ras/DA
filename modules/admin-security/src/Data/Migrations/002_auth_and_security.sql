CREATE TABLE IF NOT EXISTS da_admin.users (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    login VARCHAR(128) NOT NULL,
    display_name VARCHAR(256) NOT NULL,
    password_hash TEXT NOT NULL,
    kind VARCHAR(32) NOT NULL CHECK (
        kind IN ('administrator', 'employee', 'client', 'partner')
    ),
    enabled BOOLEAN NOT NULL DEFAULT TRUE,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT uq_da_admin_users_login UNIQUE (login)
);

CREATE TABLE IF NOT EXISTS da_admin.roles (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    name VARCHAR(128) NOT NULL UNIQUE,
    description VARCHAR(512),
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS da_admin.user_roles (
    user_id UUID NOT NULL REFERENCES da_admin.users(id) ON DELETE CASCADE,
    role_id UUID NOT NULL REFERENCES da_admin.roles(id) ON DELETE RESTRICT,
    PRIMARY KEY (user_id, role_id)
);

CREATE TABLE IF NOT EXISTS da_admin.role_permissions (
    role_id UUID NOT NULL REFERENCES da_admin.roles(id) ON DELETE CASCADE,
    permission_code VARCHAR(64) NOT NULL REFERENCES da_admin.permissions(code),
    PRIMARY KEY (role_id, permission_code)
);

CREATE TABLE IF NOT EXISTS da_admin.sessions (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    user_id UUID NOT NULL REFERENCES da_admin.users(id) ON DELETE CASCADE,
    token_hash BYTEA NOT NULL UNIQUE,
    expires_at TIMESTAMPTZ NOT NULL,
    revoked_at TIMESTAMPTZ,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS ix_da_admin_sessions_user
    ON da_admin.sessions(user_id);

CREATE INDEX IF NOT EXISTS ix_da_admin_sessions_expiry
    ON da_admin.sessions(expires_at);

CREATE TABLE IF NOT EXISTS da_admin.audit_events (
    audit_id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    service VARCHAR(64) NOT NULL,
    event_id UUID NOT NULL,
    actor_id UUID NOT NULL,
    occurred_at TIMESTAMPTZ NOT NULL,
    correlation_id UUID NOT NULL,
    object_type VARCHAR(32) NOT NULL,
    object_id UUID NOT NULL,
    action VARCHAR(128) NOT NULL,
    result VARCHAR(16) NOT NULL CHECK (result IN ('success', 'failure')),
    payload_hash BYTEA NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    UNIQUE (service, event_id)
);

CREATE INDEX IF NOT EXISTS ix_da_admin_audit_occurred
    ON da_admin.audit_events(occurred_at DESC);

CREATE TABLE IF NOT EXISTS da_admin.login_attempts (
    login_key VARCHAR(256) PRIMARY KEY,
    failed_count INTEGER NOT NULL DEFAULT 0,
    window_started_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    blocked_until TIMESTAMPTZ
);
ALTER TABLE da_admin.users
ADD COLUMN IF NOT EXISTS version BIGINT NOT NULL DEFAULT 1;

ALTER TABLE da_admin.roles
ADD COLUMN IF NOT EXISTS version BIGINT NOT NULL DEFAULT 1;

INSERT INTO da_admin.permissions (code)
VALUES
    ('orders.delete'),
    ('orders.numbering.manage'),
    ('orders.stages.execute'),
    ('orders.stages.assign'),
    ('orders.lifecycle.manage'),
    ('orders.defect.manage'),
    ('orders.documents.read'),
    ('orders.documents.manage'),
    ('orders.documents.approve'),
    ('comments.manage'),
    ('orders.partner_tasks.read'),
    ('orders.partner_tasks.manage'),
    ('orders.partner_tasks.execute'),
    ('inquiries.read'),
    ('inquiries.write'),
    ('inquiries.triage'),
    ('inquiries.manage_all'),
    ('workspace.preferences.read'),
    ('workspace.preferences.write'),
    ('notifications.read'),
    ('notifications.write')
ON CONFLICT (code) DO NOTHING;
ALTER TABLE da_admin.audit_events
    ALTER COLUMN actor_id DROP NOT NULL;

ALTER TABLE da_admin.audit_events
    ALTER COLUMN object_id DROP NOT NULL;

ALTER TABLE da_admin.audit_events
    ALTER COLUMN service TYPE VARCHAR(128);

CREATE TABLE IF NOT EXISTS da_admin.mail_settings (
    id SMALLINT PRIMARY KEY DEFAULT 1 CHECK (id = 1),
    enabled BOOLEAN NOT NULL DEFAULT FALSE,
    host VARCHAR(253),
    port INTEGER CHECK (port BETWEEN 1 AND 65535),
    username VARCHAR(256),
    password_encrypted BYTEA,
    mailbox VARCHAR(255) NOT NULL DEFAULT 'INBOX',
    tls_mode VARCHAR(32) CHECK (tls_mode IN ('implicit_tls', 'starttls')),
    version BIGINT NOT NULL DEFAULT 1,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);