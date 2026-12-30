
CREATE TABLE IF NOT EXISTS da_admin.permissions (
    code VARCHAR(64) PRIMARY KEY,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

INSERT INTO da_admin.permissions (code)
VALUES
    ('orders.read'),
    ('orders.write'),
    ('orders.archive'),
    ('workflows.read'),
    ('workflows.write'),
    ('comments.read'),
    ('comments.write'),
    ('orders.history.read'),
    ('orders.participants.manage'),
    ('orders.internal.read'),
    ('orders.stages.manage'),
    ('files.read'),
    ('files.upload'),
    ('files.manage'),
    ('intake.read'),
    ('intake.manage'),
    ('users.read'),
    ('users.manage'),
    ('roles.read'),
    ('roles.manage'),
    ('audit.read'),
    ('mail.manage'),
    ('backups.read'),
    ('backups.manage')
ON CONFLICT (code) DO NOTHING;
