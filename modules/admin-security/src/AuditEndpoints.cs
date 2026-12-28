using System.Security.Cryptography;
using System.Text.Json;
using System.Text;
using Npgsql;

public static class AuditEndpoints
{
    public static void MapAuditEndpoints(this WebApplication app)
    {
        app.MapGet("/api/v1/audit", ListAsync);
        app.MapPost("/internal/v1/audit/events", RecordDeferredAsync);
    }

    public sealed record DeferredAudit(Guid EventId, Guid ActorId, DateTimeOffset OccurredAt,
        Guid CorrelationId, string ObjectType, Guid ObjectId, string Action, string Result);

    private static IResult Error(int status, string code, string message) =>
        Results.Json(new { code, message, requestId = Guid.NewGuid() }, statusCode: status);

    private static readonly HashSet<string> AuditTypes = new(StringComparer.Ordinal)
    { "system", "order", "workflow", "comment", "file", "version", "upload",
      "intake", "user", "role", "audit", "mail", "backup", "document", "partner_task", "inquiry" };

    private static async Task<IResult> RecordDeferredAsync(DeferredAudit request,
        HttpContext context, IConfiguration config, NpgsqlDataSource db, CancellationToken ct)
    {
        if (context.Request.Headers["X-Service-Token"].Count != 1)
            return Error(403, "FORBIDDEN", "Service access denied.");
        var supplied = context.Request.Headers["X-Service-Token"].ToString();
        var expected = config["DA_A_TO_D_TOKEN"];
        if (string.IsNullOrWhiteSpace(expected) ||
            !CryptographicOperations.FixedTimeEquals(Encoding.UTF8.GetBytes(supplied), Encoding.UTF8.GetBytes(expected)))
            return Error(403, "FORBIDDEN", "Service access denied.");
        if (request.EventId == Guid.Empty || request.ActorId == Guid.Empty ||
            request.CorrelationId == Guid.Empty || request.ObjectId == Guid.Empty ||
            request.OccurredAt == default || request.OccurredAt.Offset != TimeSpan.Zero ||
            !AuditTypes.Contains(request.ObjectType) || string.IsNullOrWhiteSpace(request.Action) ||
            request.Action.Length > 128 || request.Result is not ("success" or "failure"))
            return Error(400, "INVALID_REQUEST", "Invalid audit event.");
        const string service = "core-web";
        var payloadHash = SHA256.HashData(JsonSerializer.SerializeToUtf8Bytes(request));
        await using var connection = await db.OpenConnectionAsync(ct);
        await using var tx = await connection.BeginTransactionAsync(ct);
        await using var insert = new NpgsqlCommand("""
            INSERT INTO da_admin.audit_events
              (service,event_id,actor_id,occurred_at,correlation_id,object_type,object_id,action,result,payload_hash)
            VALUES
              (@service,@event,@actor,@occurred,@correlation,@type,@object,@action,@result,@hash)
            ON CONFLICT (service,event_id) DO NOTHING
            RETURNING audit_id
            """,connection,tx);
        insert.Parameters.AddWithValue("service", service);
        insert.Parameters.AddWithValue("event", request.EventId);
        insert.Parameters.AddWithValue("actor", request.ActorId);
        insert.Parameters.AddWithValue("occurred", request.OccurredAt);
        insert.Parameters.AddWithValue("correlation", request.CorrelationId);
        insert.Parameters.AddWithValue("type", request.ObjectType);
        insert.Parameters.AddWithValue("object", request.ObjectId);
        insert.Parameters.AddWithValue("action", request.Action);
        insert.Parameters.AddWithValue("result", request.Result);
        insert.Parameters.AddWithValue("hash", payloadHash);
        var inserted = await insert.ExecuteScalarAsync(ct);
        Guid auditId;
        if (inserted is Guid id) auditId = id;
        else
        {
            await using var prior = new NpgsqlCommand("""
                SELECT audit_id,payload_hash FROM da_admin.audit_events
                WHERE service=@service AND event_id=@event
                """, connection, tx);
            prior.Parameters.AddWithValue("service", service);
            prior.Parameters.AddWithValue("event", request.EventId);
            await using var reader = await prior.ExecuteReaderAsync(ct);
            if (!await reader.ReadAsync(ct))
                return Error(503, "MODULE_UNAVAILABLE", "Audit record unavailable.");
            auditId = reader.GetGuid(0);
            if (!CryptographicOperations.FixedTimeEquals(reader.GetFieldValue<byte[]>(1), payloadHash))
                return Error(409, "CONFLICT", "Event already exists with different content.");
            await reader.CloseAsync();
        }
        await tx.CommitAsync(ct);
        return Results.Json(new { eventId = request.EventId, auditId, actorId = request.ActorId,
            occurredAt = request.OccurredAt, correlationId = request.CorrelationId, service },
            statusCode: inserted is Guid ? 201 : 200);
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
            $"SELECT COUNT(*) FROM da_admin.audit_events {filter};");

        AddFilters(countCmd, actorId, objectId, action,
            objectType, result, from, to);

        var total = Convert.ToInt64(
            await countCmd.ExecuteScalarAsync(ct));

        await using var cmd = db.CreateCommand($"""
            SELECT audit_id, actor_id, created_at,
                   object_type, object_id, action,
                   result, event_id, service
            FROM da_admin.audit_events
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
                    FROM da_admin.user_roles ur
                    JOIN da_admin.role_permissions rp
                        ON rp.role_id = ur.role_id
                    WHERE ur.user_id = u.id
                      AND rp.permission_code = 'audit.read'
                )
            FROM da_admin.sessions s
            JOIN da_admin.users u ON u.id = s.user_id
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