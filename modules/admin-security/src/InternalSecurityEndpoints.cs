using System.Net;
using System.Net.Http.Json;
using System.Security.Cryptography;
using System.Text;
using System.Text.Json;
using Npgsql;

public static class InternalSecurityEndpoints
{
    private const string CoreWebService = "core-web";
    private static readonly JsonSerializerOptions JsonOptions = new(JsonSerializerDefaults.Web);

    public static void MapInternalSecurityEndpoints(this WebApplication app)
    {
        app.MapPost("/internal/v1/auth/check", CheckAccessAsync);
        app.MapGet("/internal/v1/users/{id:guid}/identity", GetIdentityAsync);
        app.MapPost("/internal/v1/audit/events", RecordAuditEventAsync);
    }

    private static async Task<IResult> CheckAccessAsync(
        HttpContext context,
        AccessCheckRequest request,
        IConfiguration configuration,
        NpgsqlDataSource db,
        IHttpClientFactory clients,
        CancellationToken ct)
    {
        var serviceToken = context.Request.Headers["X-Service-Token"].ToString();
        if (!MatchesConfiguredSecret(serviceToken, configuration["DA_INTERNAL_TOKEN"]) &&
            !MatchesConfiguredSecret(serviceToken, configuration["DA_A_TO_D_TOKEN"]))
            return Results.Unauthorized();

        if (!AllowedPermissionCodes.Contains(request.Action) ||
            !AllowedAccessObjectTypes.Contains(request.ObjectType) ||
            request.ObjectId == Guid.Empty ||
            request.OrderId == Guid.Empty)
            return Results.BadRequest();

        var user = await FindSessionAsync(context, db, ct);
        if (user is null)
            return Results.Unauthorized();

        var hasPermission = await HasPermissionAsync(db, user.Id, user.Kind, request.Action, ct);
        if (!hasPermission)
            return Results.Ok(new { allowed = false, userId = user.Id });

        var orderId = request.OrderId ??
            (string.Equals(request.ObjectType, "order", StringComparison.Ordinal)
                ? request.ObjectId
                : null);

        if (orderId.HasValue)
        {
            var coreUrl = configuration["DA_CORE_URL"];
            var dToAToken = configuration["DA_D_TO_A_TOKEN"];
            if (string.IsNullOrWhiteSpace(coreUrl) || string.IsNullOrWhiteSpace(dToAToken))
                return Results.StatusCode(StatusCodes.Status503ServiceUnavailable);

            OrderMembership? membership;
            try
            {
                var client = clients.CreateClient();
                client.Timeout = TimeSpan.FromSeconds(3);
                using var message = new HttpRequestMessage(
                    HttpMethod.Get,
                    $"{coreUrl.TrimEnd('/')}/internal/v1/orders/{orderId.Value:D}/access/{user.Id:D}");
                message.Headers.Add("X-Service-Token", dToAToken);
                using var response = await client.SendAsync(message, ct);

                if (response.StatusCode == HttpStatusCode.NotFound)
                    return Results.Ok(new { allowed = false, userId = user.Id });

                if (response.StatusCode != HttpStatusCode.OK)
                    return Results.StatusCode(StatusCodes.Status503ServiceUnavailable);

                membership = await response.Content.ReadFromJsonAsync<OrderMembership>(JsonOptions, ct);
            }
            catch (HttpRequestException)
            {
                return Results.StatusCode(StatusCodes.Status503ServiceUnavailable);
            }
            catch (TaskCanceledException) when (!ct.IsCancellationRequested)
            {
                return Results.StatusCode(StatusCodes.Status503ServiceUnavailable);
            }

            var membershipKind = user.Kind == "administrator"
                ? "employee"
                : user.Kind;

            var isMember = membership is not null &&
                membership.OrderId == orderId.Value &&
                membership.UserId == user.Id &&
                membership.Kinds is not null &&
                membership.Kinds.Contains(membershipKind, StringComparer.Ordinal);

            if (!isMember)
                return Results.Ok(new { allowed = false, userId = user.Id });
        }

        return Results.Ok(new { allowed = true, userId = user.Id });
    }

    private static async Task<IResult> GetIdentityAsync(
        Guid id,
        HttpContext context,
        IConfiguration configuration,
        NpgsqlDataSource db,
        CancellationToken ct)
    {
        if (!MatchesConfiguredSecret(
            context.Request.Headers["X-Service-Token"].ToString(),
            configuration["DA_A_TO_D_TOKEN"]))
            return Results.Unauthorized();

        await using var command = db.CreateCommand("""
            SELECT id, kind, enabled
            FROM da_admin.users
            WHERE id = @id
            LIMIT 1;
            """);
        command.Parameters.AddWithValue("id", id);

        await using var reader = await command.ExecuteReaderAsync(ct);
        if (!await reader.ReadAsync(ct))
            return Results.NotFound();

        return Results.Ok(new
        {
            id = reader.GetGuid(0),
            kind = reader.GetString(1),
            enabled = reader.GetBoolean(2)
        });
    }

    private static async Task<IResult> RecordAuditEventAsync(
        HttpContext context,
        DeferredAuditEvent request,
        IConfiguration configuration,
        NpgsqlDataSource db,
        CancellationToken ct)
    {
        if (!MatchesConfiguredSecret(
            context.Request.Headers["X-Service-Token"].ToString(),
            configuration["DA_A_TO_D_TOKEN"]))
            return Results.Unauthorized();

        if (request.EventId == Guid.Empty ||
            request.ActorId == Guid.Empty ||
            request.CorrelationId == Guid.Empty ||
            request.ObjectId == Guid.Empty ||
            request.OccurredAt.Offset != TimeSpan.Zero ||
            string.IsNullOrWhiteSpace(request.Action) ||
            request.Action.Length > 128 ||
            request.Result is not ("success" or "failure") ||
            !AllowedObjectTypes.Contains(request.ObjectType))
            return Results.BadRequest();

        var payload = JsonSerializer.SerializeToUtf8Bytes(request, JsonOptions);
        var payloadHash = SHA256.HashData(payload);

        await using var insert = db.CreateCommand("""
            INSERT INTO da_admin.audit_events
                (service, event_id, actor_id, occurred_at, correlation_id,
                 object_type, object_id, action, result, payload_hash)
            VALUES
                (@service, @event_id, @actor_id, @occurred_at, @correlation_id,
                 @object_type, @object_id, @action, @result, @payload_hash)
            ON CONFLICT (service, event_id) DO NOTHING
            RETURNING audit_id;
            """);
        AddAuditParameters(insert, request, payloadHash);

        var insertedId = await insert.ExecuteScalarAsync(ct);
        if (insertedId is Guid auditId)
        {
            return Results.Json(
                CreateReceipt(auditId, request),
                statusCode: StatusCodes.Status201Created);
        }

        await using var existing = db.CreateCommand("""
            SELECT audit_id, actor_id, occurred_at, correlation_id,
                   object_type, object_id, action, result, payload_hash
            FROM da_admin.audit_events
            WHERE service = @service AND event_id = @event_id;
            """);
        existing.Parameters.AddWithValue("service", CoreWebService);
        existing.Parameters.AddWithValue("event_id", request.EventId);

        await using var reader = await existing.ExecuteReaderAsync(ct);
        if (!await reader.ReadAsync(ct))
            return Results.StatusCode(StatusCodes.Status503ServiceUnavailable);

        var samePayload = CryptographicOperations.FixedTimeEquals(
            reader.GetFieldValue<byte[]>(8), payloadHash);
        var priorReceipt = new
        {
            eventId = request.EventId,
            auditId = reader.GetGuid(0),
            actorId = reader.GetGuid(1),
            occurredAt = reader.GetFieldValue<DateTimeOffset>(2),
            correlationId = reader.GetGuid(3),
            service = CoreWebService
        };

        return samePayload
            ? Results.Ok(priorReceipt)
            : Results.Conflict();
    }

    private static void AddAuditParameters(
        NpgsqlCommand command,
        DeferredAuditEvent request,
        byte[] payloadHash)
    {
        command.Parameters.AddWithValue("service", CoreWebService);
        command.Parameters.AddWithValue("event_id", request.EventId);
        command.Parameters.AddWithValue("actor_id", request.ActorId);
        command.Parameters.AddWithValue("occurred_at", request.OccurredAt);
        command.Parameters.AddWithValue("correlation_id", request.CorrelationId);
        command.Parameters.AddWithValue("object_type", request.ObjectType);
        command.Parameters.AddWithValue("object_id", request.ObjectId);
        command.Parameters.AddWithValue("action", request.Action);
        command.Parameters.AddWithValue("result", request.Result);
        command.Parameters.AddWithValue("payload_hash", payloadHash);
    }

    private static object CreateReceipt(Guid auditId, DeferredAuditEvent request) => new
    {
        eventId = request.EventId,
        auditId,
        actorId = request.ActorId,
        occurredAt = request.OccurredAt,
        correlationId = request.CorrelationId,
        service = CoreWebService
    };

    private static async Task<SessionUser?> FindSessionAsync(
        HttpContext context,
        NpgsqlDataSource db,
        CancellationToken ct)
    {
        var header = context.Request.Headers.Authorization.ToString();
        if (!header.StartsWith("Bearer ", StringComparison.OrdinalIgnoreCase))
            return null;

        var token = header["Bearer ".Length..].Trim();
        if (token.Length == 0)
            return null;

        var tokenHash = AdminSecurity.Security.SessionTokenSecurity.HashToken(token);
        await using var command = db.CreateCommand("""
            SELECT u.id, u.kind
            FROM da_admin.sessions s
            JOIN da_admin.users u ON u.id = s.user_id
            WHERE s.token_hash = @hash
              AND s.revoked_at IS NULL
              AND s.expires_at > NOW()
              AND u.enabled = TRUE
            LIMIT 1;
            """);
        command.Parameters.AddWithValue("hash", tokenHash);

        await using var reader = await command.ExecuteReaderAsync(ct);
        return await reader.ReadAsync(ct)
            ? new SessionUser(reader.GetGuid(0), reader.GetString(1))
            : null;
    }

    private static async Task<bool> HasPermissionAsync(
        NpgsqlDataSource db,
        Guid userId,
        string kind,
        string action,
        CancellationToken ct)
    {
        await using var command = db.CreateCommand("""
            SELECT EXISTS (
                SELECT 1
                FROM da_admin.user_roles ur
                JOIN da_admin.role_permissions rp ON rp.role_id = ur.role_id
                WHERE ur.user_id = @user_id
                  AND rp.permission_code = @action
            );
            """);
        command.Parameters.AddWithValue("user_id", userId);
        command.Parameters.AddWithValue("action", action);

        var exists = (bool)(await command.ExecuteScalarAsync(ct) ?? false);
        if (!exists)
            return false;

        if (kind is "client" or "partner" &&
            (action.StartsWith("users.", StringComparison.Ordinal) ||
             action.StartsWith("roles.", StringComparison.Ordinal) ||
             action.StartsWith("audit.", StringComparison.Ordinal) ||
             action.StartsWith("mail.", StringComparison.Ordinal) ||
             action.StartsWith("backups.", StringComparison.Ordinal) ||
             action.StartsWith("intake.", StringComparison.Ordinal) ||
             action.StartsWith("workflows.", StringComparison.Ordinal)))
            return false;

        return true;
    }

    private static bool MatchesConfiguredSecret(string supplied, string? configured)
    {
        if (string.IsNullOrEmpty(supplied) || string.IsNullOrEmpty(configured))
            return false;

        var suppliedBytes = Encoding.UTF8.GetBytes(supplied);
        var configuredBytes = Encoding.UTF8.GetBytes(configured);
        return suppliedBytes.Length == configuredBytes.Length &&
            CryptographicOperations.FixedTimeEquals(suppliedBytes, configuredBytes);
    }

    private static readonly HashSet<string> AllowedPermissionCodes = new(StringComparer.Ordinal)
    {
        "orders.read", "orders.write", "orders.archive",
        "workflows.read", "workflows.write",
        "comments.read", "comments.write",
        "orders.history.read", "orders.participants.manage",
        "orders.internal.read", "orders.stages.manage",
        "files.read", "files.upload", "files.manage",
        "intake.read", "intake.manage",
        "users.read", "users.manage",
        "roles.read", "roles.manage",
        "audit.read", "mail.manage",
        "backups.read", "backups.manage",
        "orders.delete", "orders.numbering.manage",
        "orders.stages.execute", "orders.stages.assign",
        "orders.lifecycle.manage", "orders.defect.manage",
        "orders.documents.read", "orders.documents.manage",
        "orders.documents.approve", "comments.manage",
        "orders.partner_tasks.read", "orders.partner_tasks.manage",
        "orders.partner_tasks.execute",
        "inquiries.read", "inquiries.write",
        "inquiries.triage", "inquiries.manage_all",
        "workspace.preferences.read", "workspace.preferences.write",
        "notifications.read", "notifications.write"
    };

    private static readonly HashSet<string> AllowedAccessObjectTypes = new(StringComparer.Ordinal)
    {
        "system", "order", "workflow", "comment", "file",
        "version", "upload", "intake", "user", "role",
        "audit", "mail", "backup", "document", "partner_task", "inquiry"
    };
    private static readonly HashSet<string> AllowedObjectTypes = new(StringComparer.Ordinal)
    {
        "system", "order", "workflow", "comment", "file", "version", "upload",
        "intake", "user", "role", "audit", "mail", "backup", "document",
        "partner_task", "inquiry"
    };

    private sealed record SessionUser(Guid Id, string Kind);
    private sealed record OrderMembership(Guid OrderId, Guid UserId, List<string> Kinds, bool Archived);
}

public sealed record AccessCheckRequest(
    string Action,
    string ObjectType,
    Guid? ObjectId,
    Guid? OrderId);

public sealed record DeferredAuditEvent(
    Guid EventId,
    Guid ActorId,
    DateTimeOffset OccurredAt,
    Guid CorrelationId,
    string ObjectType,
    Guid ObjectId,
    string Action,
    string Result);