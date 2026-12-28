ALTER TABLE da_admin.backups
    ADD COLUMN IF NOT EXISTS attempts INTEGER NOT NULL DEFAULT 0,
    ADD COLUMN IF NOT EXISTS worker_id VARCHAR(128),
    ADD COLUMN IF NOT EXISTS started_at TIMESTAMPTZ,
    ADD COLUMN IF NOT EXISTS lease_expires_at TIMESTAMPTZ,
    ADD COLUMN IF NOT EXISTS available_at TIMESTAMPTZ NOT NULL DEFAULT NOW();

DO $$
BEGIN
    IF NOT EXISTS (
        SELECT 1
        FROM pg_constraint
        WHERE conrelid = 'da_admin.backups'::regclass
          AND conname = 'ck_backups_attempts'
    ) THEN
        ALTER TABLE da_admin.backups
            ADD CONSTRAINT ck_backups_attempts
            CHECK (attempts >= 0);
    END IF;
END
$$;

CREATE INDEX IF NOT EXISTS ix_backups_queue
    ON da_admin.backups (available_at, created_at)
    WHERE state = 'pending';

CREATE INDEX IF NOT EXISTS ix_backups_expired_leases
    ON da_admin.backups (lease_expires_at)
    WHERE state = 'running';