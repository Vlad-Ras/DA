using Npgsql;

public static class AuditEndpoints
{
    public static void MapAuditEndpoints(this WebApplication app)
    {
        app.MapGet("/api/v1/audit", ListAsync);
    }

    private static async Task<IResult> ListAsync(
        HttpContext context,
        NpgsqlDataSource db,
        Guid? actorId = null,
        Guid? objectId = null,
        string? action = null,
        DateTimeOffset? from = null,
        DateTimeOffset? to = null,
        int page = 1,
        int pageSize = 20,
        string? objectType = null,
        string? result = null,
        CancellationToken ct = default)
    {
        var access = await AuthorizeAsync(context, db, ct);

        if (access == 0)
            return Results.Unauthorized();

        if (access == 2)
            return Results.StatusCode(403);

        if (page < 1 || pageSize < 1 || pageSize > 100)
            return Results.BadRequest();

        if (from.HasValue && to.HasValue && from > to)
            return Results.BadRequest();

        if (result is not null &&
            result is not ("success" or "failure"))
            return Results.BadRequest();

        const string filter = """
            WHERE (@actorId IS NULL OR actor_id = @actorId)
              AND (@objectId IS NULL OR object_id = @objectId)
              AND (@action IS NULL OR action = @action)
              AND (@objectType IS NULL OR object_type = @objectType)
              AND (@result IS NULL OR result = @result)
              AND (@from IS NULL OR created_at >= @from)
              AND (@to IS NULL OR created_at <= @to)
            """;

        await using var countCmd = db.CreateCommand(
            $"SELECT COUNT(*) FROM admin_security.audit_events {filter};");

        AddFilters(countCmd, actorId, objectId, action,
            objectType, result, from, to);

        var total = Convert.ToInt64(
            await countCmd.ExecuteScalarAsync(ct));

        await using var cmd = db.CreateCommand($"""
            SELECT audit_id, actor_id, created_at,
                   object_type, object_id, action,
                   result, event_id, service
            FROM admin_security.audit_events
            {filter}
            ORDER BY created_at DESC, audit_id DESC
            LIMIT @limit OFFSET @offset;
            """);

        AddFilters(cmd, actorId, objectId, action,
            objectType, result, from, to);

        cmd.Parameters.AddWithValue("limit", pageSize);
        cmd.Parameters.AddWithValue("offset", (page - 1) * pageSize);

        var data = new List<object>();

        await using var reader = await cmd.ExecuteReaderAsync(ct);

        while (await reader.ReadAsync(ct))
        {
            data.Add(new
            {
                id = reader.GetGuid(0),
                actorId = reader.IsDBNull(1)
                    ? (Guid?)null : reader.GetGuid(1),
                createdAt = reader.GetFieldValue<DateTimeOffset>(2),
                objectType = reader.GetString(3),
                objectId = reader.IsDBNull(4)
                    ? (Guid?)null : reader.GetGuid(4),
                action = reader.GetString(5),
                result = reader.GetString(6),
                eventId = reader.GetGuid(7),
                service = reader.GetString(8)
            });
        }

        return Results.Ok(new
        {
            data,
            totalItems = total,
            page,
            pageSize
        });
    }

    // 0 = не авторизован, 1 = доступ разрешён, 2 = запрещён.
    private static async Task<int> AuthorizeAsync(
        HttpContext context,
        NpgsqlDataSource db,
        CancellationToken ct)
    {
        var header = context.Request.Headers.Authorization.ToString();

        if (!header.StartsWith(
            "Bearer ", StringComparison.OrdinalIgnoreCase))
            return 0;

        var token = header["Bearer ".Length..].Trim();

        if (token.Length == 0)
            return 0;

        var hash =
            AdminSecurity.Security.SessionTokenSecurity.HashToken(token);

        await using var cmd = db.CreateCommand("""
            SELECT
                u.kind = 'administrator'
                AND EXISTS (
                    SELECT 1
                    FROM admin_security.user_roles ur
                    JOIN admin_security.role_permissions rp
                        ON rp.role_id = ur.role_id
                    WHERE ur.user_id = u.id
                      AND rp.permission_code = 'audit.read'
                )
            FROM admin_security.sessions s
            JOIN admin_security.users u ON u.id = s.user_id
            WHERE s.token_hash = @hash
              AND s.revoked_at IS NULL
              AND s.expires_at > NOW()
              AND u.enabled = TRUE
            LIMIT 1;
            """);

        cmd.Parameters.AddWithValue("hash", hash);

        var value = await cmd.ExecuteScalarAsync(ct);

        if (value is null)
            return 0;

        return (bool)value ? 1 : 2;
    }

    private static void AddFilters(
        NpgsqlCommand cmd,
        Guid? actorId,
        Guid? objectId,
        string? action,
        string? objectType,
        string? result,
        DateTimeOffset? from,
        DateTimeOffset? to)
    {
        cmd.Parameters.AddWithValue(
            "actorId", (object?)actorId ?? DBNull.Value);

        cmd.Parameters.AddWithValue(
            "objectId", (object?)objectId ?? DBNull.Value);

        cmd.Parameters.AddWithValue(
            "action", (object?)action ?? DBNull.Value);

        cmd.Parameters.AddWithValue(
            "objectType", (object?)objectType ?? DBNull.Value);

        cmd.Parameters.AddWithValue(
            "result", (object?)result ?? DBNull.Value);

        cmd.Parameters.AddWithValue(
            "from", (object?)from ?? DBNull.Value);

        cmd.Parameters.AddWithValue(
            "to", (object?)to ?? DBNull.Value);
    }
}