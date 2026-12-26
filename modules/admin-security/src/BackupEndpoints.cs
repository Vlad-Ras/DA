using System.Security.Cryptography;
using System.Text;
using Npgsql;

public static class BackupEndpoints
{
    public static void MapBackupEndpoints(this WebApplication app)
    {
        app.MapGet("/api/v1/backups", GetBackupsAsync);
        app.MapPost("/api/v1/backups", CreateBackupAsync);
        app.MapGet("/api/v1/backups/{id:guid}", GetBackupAsync);

        app.MapPost(
            "/api/v1/backups/{id:guid}/restore",
            CreateRestoreAsync);

        app.MapGet(
            "/api/v1/backups/{id:guid}/restorations/{restoreId:guid}",
            GetRestoreAsync);
    }

    private static async Task<IResult> GetBackupsAsync(
        HttpContext context,
        NpgsqlDataSource db,
        int page = 1,
        int pageSize = 20)
    {
        var authorization = await AuthorizeAsync(
            context, db, "backups.read");

        if (authorization is not null)
            return authorization;

        if (page < 1 || pageSize < 1 || pageSize > 100)
            return Results.BadRequest(new
            {
                error = "Invalid pagination parameters."
            });

        var data = new List<BackupView>();
        long totalItems;

        await using var connection = await db.OpenConnectionAsync();

        await using (var count = connection.CreateCommand())
        {
            count.CommandText = """
                SELECT COUNT(*)
                FROM admin_security.backups;
                """;

            totalItems = (long)(await count.ExecuteScalarAsync() ?? 0L);
        }

        await using (var command = connection.CreateCommand())
        {
            command.CommandText = """
                SELECT id, state, created_at, completed_at,
                       integrity, size
                FROM admin_security.backups
                ORDER BY created_at DESC, id
                LIMIT @limit OFFSET @offset;
                """;

            command.Parameters.AddWithValue("limit", pageSize);
            command.Parameters.AddWithValue(
                "offset", (long)(page - 1) * pageSize);

            await using var reader = await command.ExecuteReaderAsync();

            while (await reader.ReadAsync())
                data.Add(ReadBackup(reader));
        }

        return Results.Ok(new
        {
            data,
            totalItems,
            page,
            pageSize
        });
    }

    private static async Task<IResult> GetBackupAsync(
        Guid id,
        HttpContext context,
        NpgsqlDataSource db)
    {
        var authorization = await AuthorizeAsync(
            context, db, "backups.read");

        if (authorization is not null)
            return authorization;

        await using var connection = await db.OpenConnectionAsync();
        await using var command = connection.CreateCommand();

        command.CommandText = """
            SELECT id, state, created_at, completed_at,
                   integrity, size
            FROM admin_security.backups
            WHERE id = @id;
            """;

        command.Parameters.AddWithValue("id", id);

        await using var reader = await command.ExecuteReaderAsync();

        if (!await reader.ReadAsync())
            return Results.NotFound();

        var backup = ReadBackup(reader);

        context.Response.Headers.ETag = CreateBackupEtag(backup);

        return Results.Ok(backup);
    }

    private static async Task<IResult> CreateBackupAsync(
        HttpContext context, NpgsqlDataSource db)
    {
        var authorization = await AuthorizeBackupActorAsync(context, db);
        if (authorization.Error is not null)
            return authorization.Error;

        var actorId = authorization.ActorId!.Value;
        var idempotencyKey = context.Request.Headers["Idempotency-Key"].ToString();

        if (string.IsNullOrWhiteSpace(idempotencyKey) ||
            idempotencyKey.Length > 255)
        {
            return Results.BadRequest(new
            {
                error = "A valid Idempotency-Key header is required."
            });
        }

        var requestHash = SHA256.HashData(
            Encoding.UTF8.GetBytes("backup:v1"));

        await using var connection = await db.OpenConnectionAsync();
        await using var transaction = await connection.BeginTransactionAsync();

        // Сериализуем запросы одного администратора с одним ключом.
        await using (var lockCommand = connection.CreateCommand())
        {
            lockCommand.Transaction = transaction;
            lockCommand.CommandText = """
                SELECT pg_advisory_xact_lock(
                    hashtextextended(@lockKey, 0)
                );
                """;
            lockCommand.Parameters.AddWithValue(
                "lockKey", $"{actorId:N}:{idempotencyKey}");

            await lockCommand.ExecuteScalarAsync();
        }

        Guid? existingBackupId = null;
        byte[]? existingRequestHash = null;

        await using (var lookup = connection.CreateCommand())
        {
            lookup.Transaction = transaction;
            lookup.CommandText = """
                SELECT backup_id, request_hash
                FROM admin_security.backup_requests
                WHERE actor_id = @actorId
                  AND idempotency_key = @key;
                """;
            lookup.Parameters.AddWithValue("actorId", actorId);
            lookup.Parameters.AddWithValue("key", idempotencyKey);

            await using var reader = await lookup.ExecuteReaderAsync();

            if (await reader.ReadAsync())
            {
                existingBackupId = reader.GetGuid(0);
                existingRequestHash = reader.GetFieldValue<byte[]>(1);
            }
        }

        if (existingBackupId.HasValue)
        {
            await transaction.CommitAsync();

            if (existingRequestHash is null ||
                !CryptographicOperations.FixedTimeEquals(
                    existingRequestHash, requestHash))
            {
                return Results.Conflict(new
                {
                    error = "Idempotency-Key was already used for another request."
                });
            }

            return Results.Accepted(
                $"/api/v1/backups/{existingBackupId.Value}",
                new
                {
                    id = existingBackupId.Value,
                    state = "pending"
                });
        }

        var backupId = Guid.NewGuid();

        await using (var createBackup = connection.CreateCommand())
        {
            createBackup.Transaction = transaction;
            createBackup.CommandText = """
                INSERT INTO admin_security.backups (id, state)
                VALUES (@id, 'pending');
                """;
            createBackup.Parameters.AddWithValue("id", backupId);

            await createBackup.ExecuteNonQueryAsync();
        }

        await using (var createRequest = connection.CreateCommand())
        {
            createRequest.Transaction = transaction;
            createRequest.CommandText = """
                INSERT INTO admin_security.backup_requests
                    (actor_id, idempotency_key, request_hash, backup_id)
                VALUES
                    (@actorId, @key, @requestHash, @backupId);
                """;
            createRequest.Parameters.AddWithValue("actorId", actorId);
            createRequest.Parameters.AddWithValue("key", idempotencyKey);
            createRequest.Parameters.AddWithValue("requestHash", requestHash);
            createRequest.Parameters.AddWithValue("backupId", backupId);

            await createRequest.ExecuteNonQueryAsync();
        }

        await transaction.CommitAsync();

        return Results.Accepted(
            $"/api/v1/backups/{backupId}",
            new
            {
                id = backupId,
                state = "pending"
            });
    }
    private static async Task<IResult> CreateRestoreAsync(
        Guid id,
        HttpContext context,
        NpgsqlDataSource db)
    {
        var authorization = await AuthorizeAsync(
            context, db, "backups.manage");

        if (authorization is not null)
            return authorization;

        await using var connection = await db.OpenConnectionAsync();
        await using var command = connection.CreateCommand();

        command.CommandText = """
            SELECT EXISTS (
                SELECT 1
                FROM admin_security.backups
                WHERE id = @id
            );
            """;

        command.Parameters.AddWithValue("id", id);

        var exists = (bool)(await command.ExecuteScalarAsync() ?? false);

        if (!exists)
            return Results.NotFound();

        // Восстановление разрешается только в изолированную
        // предварительно настроенную операторскую среду.
        return Results.Conflict(new
        {
            error = "Isolated restore environment is not configured."
        });
    }

    private static async Task<IResult> GetRestoreAsync(
        Guid id,
        Guid restoreId,
        HttpContext context,
        NpgsqlDataSource db)
    {
        var authorization = await AuthorizeAsync(
            context, db, "backups.read");

        if (authorization is not null)
            return authorization;

        await using var connection = await db.OpenConnectionAsync();
        await using var command = connection.CreateCommand();

        command.CommandText = """
            SELECT id, backup_id, state, created_at,
                   completed_at, integrity
            FROM admin_security.restore_jobs
            WHERE id = @restoreId
              AND backup_id = @backupId;
            """;

        command.Parameters.AddWithValue("restoreId", restoreId);
        command.Parameters.AddWithValue("backupId", id);

        await using var reader = await command.ExecuteReaderAsync();

        if (!await reader.ReadAsync())
            return Results.NotFound();

        var restore = new RestoreView(
            reader.GetGuid(0),
            reader.GetGuid(1),
            reader.GetString(2),
            reader.GetDateTime(3),
            reader.IsDBNull(4) ? null : reader.GetDateTime(4),
            reader.GetString(5));

        context.Response.Headers.ETag = CreateRestoreEtag(restore);

        return Results.Ok(restore);
    }

    private static async Task<(Guid? ActorId, IResult? Error)>
        AuthorizeBackupActorAsync(HttpContext context, NpgsqlDataSource db)
    {
        var header = context.Request.Headers.Authorization.ToString();

        if (!header.StartsWith("Bearer ", StringComparison.OrdinalIgnoreCase))
            return (null, Results.Unauthorized());

        var token = header["Bearer ".Length..].Trim();

        if (token.Length == 0)
            return (null, Results.Unauthorized());

        var tokenHash = SHA256.HashData(Encoding.UTF8.GetBytes(token));

        await using var connection = await db.OpenConnectionAsync();
        await using var command = connection.CreateCommand();

        command.CommandText = """
            SELECT
                u.id,
                EXISTS (
                    SELECT 1
                    FROM admin_security.user_roles ur
                    JOIN admin_security.role_permissions rp
                      ON rp.role_id = ur.role_id
                    WHERE ur.user_id = u.id
                      AND rp.permission_code = 'backups.manage'
                )
            FROM admin_security.sessions s
            JOIN admin_security.users u ON u.id = s.user_id
            WHERE s.token_hash = @tokenHash
              AND s.revoked_at IS NULL
              AND s.expires_at > NOW()
              AND u.enabled = TRUE
              AND u.kind = 'administrator';
            """;

        command.Parameters.AddWithValue("tokenHash", tokenHash);

        await using var reader = await command.ExecuteReaderAsync();

        if (!await reader.ReadAsync())
            return (null, Results.Unauthorized());

        var actorId = reader.GetGuid(0);

        if (!reader.GetBoolean(1))
            return (null, Results.Forbid());

        return (actorId, null);
    }
    private static async Task<IResult?> AuthorizeAsync(
        HttpContext context,
        NpgsqlDataSource db,
        string permission)
    {
        var header = context.Request.Headers.Authorization.ToString();

        if (!header.StartsWith(
                "Bearer ", StringComparison.OrdinalIgnoreCase))
            return Results.Unauthorized();

        var token = header["Bearer ".Length..].Trim();

        if (token.Length == 0)
            return Results.Unauthorized();

        var tokenHash = SHA256.HashData(
            Encoding.UTF8.GetBytes(token));

        await using var connection = await db.OpenConnectionAsync();
        await using var command = connection.CreateCommand();

        command.CommandText = """
            SELECT
                EXISTS (
                    SELECT 1
                    FROM admin_security.sessions s
                    JOIN admin_security.users u ON u.id = s.user_id
                    WHERE s.token_hash = @tokenHash
                      AND s.revoked_at IS NULL
                      AND s.expires_at > NOW()
                      AND u.enabled = TRUE
                ),
                EXISTS (
                    SELECT 1
                    FROM admin_security.sessions s
                    JOIN admin_security.users u ON u.id = s.user_id
                    JOIN admin_security.user_roles ur ON ur.user_id = u.id
                    JOIN admin_security.role_permissions rp
                        ON rp.role_id = ur.role_id
                    WHERE s.token_hash = @tokenHash
                      AND s.revoked_at IS NULL
                      AND s.expires_at > NOW()
                      AND u.enabled = TRUE
                      AND u.kind = 'administrator'
                      AND rp.permission_code = @permission
                );
            """;

        command.Parameters.AddWithValue("tokenHash", tokenHash);
        command.Parameters.AddWithValue("permission", permission);

        await using var reader = await command.ExecuteReaderAsync();

        if (!await reader.ReadAsync())
            return Results.Unauthorized();

        if (!reader.GetBoolean(0))
            return Results.Unauthorized();

        if (!reader.GetBoolean(1))
            return Results.Forbid();

        return null;
    }

    private static BackupView ReadBackup(NpgsqlDataReader reader)
    {
        return new BackupView(
            reader.GetGuid(0),
            reader.GetString(1),
            reader.GetDateTime(2),
            reader.IsDBNull(3) ? null : reader.GetDateTime(3),
            reader.GetString(4),
            reader.IsDBNull(5) ? null : reader.GetInt64(5));
    }

    private static string CreateBackupEtag(BackupView backup)
    {
        return $"\"{backup.Id:N}-{backup.State}-{backup.Integrity}-{backup.CompletedAt?.Ticks ?? 0}\"";
    }

    private static string CreateRestoreEtag(RestoreView restore)
    {
        return $"\"{restore.Id:N}-{restore.State}-{restore.Integrity}-{restore.CompletedAt?.Ticks ?? 0}\"";
    }

    private sealed record BackupView(
        Guid Id,
        string State,
        DateTime CreatedAt,
        DateTime? CompletedAt,
        string Integrity,
        long? Size);

    private sealed record RestoreView(
        Guid Id,
        Guid BackupId,
        string State,
        DateTime CreatedAt,
        DateTime? CompletedAt,
        string Integrity);
}
