CREATE TABLE IF NOT EXISTS da_admin.backups (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),

    state VARCHAR(16) NOT NULL DEFAULT 'pending'
        CHECK (state IN ('pending', 'running', 'complete', 'failed')),

    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    completed_at TIMESTAMPTZ,

    integrity VARCHAR(16) NOT NULL DEFAULT 'unknown'
        CHECK (integrity IN ('unknown', 'valid', 'invalid')),

    size BIGINT CHECK (size IS NULL OR size >= 0),

    manifest_hash BYTEA,
    failure_code VARCHAR(128),

    CHECK (
        completed_at IS NULL OR completed_at >= created_at
    )
);

CREATE INDEX IF NOT EXISTS ix_backups_created_at
    ON da_admin.backups (created_at DESC);

CREATE INDEX IF NOT EXISTS ix_backups_state
    ON da_admin.backups (state);


CREATE TABLE IF NOT EXISTS da_admin.restore_jobs (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),

    backup_id UUID NOT NULL
        REFERENCES da_admin.backups(id),

    state VARCHAR(16) NOT NULL DEFAULT 'pending'
        CHECK (state IN ('pending', 'running', 'complete', 'failed')),

    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    completed_at TIMESTAMPTZ,

    integrity VARCHAR(16) NOT NULL DEFAULT 'unknown'
        CHECK (integrity IN ('unknown', 'valid', 'invalid')),

    failure_code VARCHAR(128),

    CHECK (
        completed_at IS NULL OR completed_at >= created_at
    )
);

CREATE INDEX IF NOT EXISTS ix_restore_jobs_backup_id
    ON da_admin.restore_jobs (backup_id);

CREATE INDEX IF NOT EXISTS ix_restore_jobs_created_at
    ON da_admin.restore_jobs (created_at DESC);


CREATE TABLE IF NOT EXISTS da_admin.backup_requests (
    actor_id UUID NOT NULL
        REFERENCES da_admin.users(id),

    idempotency_key VARCHAR(255) NOT NULL,
    request_hash BYTEA NOT NULL,

    backup_id UUID NOT NULL
        REFERENCES da_admin.backups(id),

    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),

    PRIMARY KEY (actor_id, idempotency_key)
);


CREATE TABLE IF NOT EXISTS da_admin.restore_requests (
    actor_id UUID NOT NULL
        REFERENCES da_admin.users(id),

    idempotency_key VARCHAR(255) NOT NULL,
    request_hash BYTEA NOT NULL,

    restore_id UUID NOT NULL
        REFERENCES da_admin.restore_jobs(id),

    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),

    PRIMARY KEY (actor_id, idempotency_key)
);

ALTER TABLE da_admin.backups
    ADD COLUMN IF NOT EXISTS version BIGINT NOT NULL DEFAULT 1;

ALTER TABLE da_admin.backups
    ADD COLUMN IF NOT EXISTS updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW();

ALTER TABLE da_admin.restore_jobs
    ADD COLUMN IF NOT EXISTS version BIGINT NOT NULL DEFAULT 1;

ALTER TABLE da_admin.restore_jobs
    ADD COLUMN IF NOT EXISTS updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW();