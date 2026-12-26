using System.Security.Cryptography;
using System.Text;
using Npgsql;
using NpgsqlTypes;

public static class RoleEndpoints
{
    public static void MapRoleEndpoints(this WebApplication app)
    {
        var group = app.MapGroup("/api/v1/roles");

        group.MapGet("/", ListAsync);
        group.MapPost("/", CreateAsync);
        group.MapGet("/{id:guid}", GetAsync);
        group.MapPatch("/{id:guid}", UpdateAsync);

        app.MapGet("/api/v1/permissions", ListPermissionsAsync);
    }

    private sealed record AuthResult(Guid ActorId, bool Authenticated, bool Allowed);

    private static async Task<AuthResult> AuthorizeAsync(
        HttpContext context,
        NpgsqlDataSource db,
        string permission,
        CancellationToken ct)
    {
        var header = context.Request.Headers.Authorization.ToString();

        if (!header.StartsWith("Bearer ", StringComparison.OrdinalIgnoreCase))
            return new(Guid.Empty, false, false);

        var token = header["Bearer ".Length..].Trim();

        if (token.Length == 0)
            return new(Guid.Empty, false, false);

        var hash = AdminSecurity.Security.SessionTokenSecurity.HashToken(token);

        await using var cmd = db.CreateCommand("""
            SELECT
                u.id,
                (
                    u.kind = 'administrator'
                    AND EXISTS (
                        SELECT 1
                        FROM admin_security.user_roles ur
                        JOIN admin_security.role_permissions rp
                            ON rp.role_id = ur.role_id
                        WHERE ur.user_id = u.id
                          AND rp.permission_code = @permission
                    )
                ) AS allowed
            FROM admin_security.sessions s
            JOIN admin_security.users u ON u.id = s.user_id
            WHERE s.token_hash = @hash
              AND s.revoked_at IS NULL
              AND s.expires_at > NOW()
              AND u.enabled = TRUE
            LIMIT 1;
            """);

        cmd.Parameters.AddWithValue("hash", hash);
        cmd.Parameters.AddWithValue("permission", permission);

        await using var reader = await cmd.ExecuteReaderAsync(ct);

        if (!await reader.ReadAsync(ct))
            return new(Guid.Empty, false, false);

        return new(
            reader.GetGuid(0),
            true,
            reader.GetBoolean(1)
        );
    }

    private static async Task<IResult?> CheckAccessAsync(
        HttpContext context,
        NpgsqlDataSource db,
        string permission,
        CancellationToken ct)
    {
        var auth = await AuthorizeAsync(context, db, permission, ct);

        if (!auth.Authenticated)
            return Results.Unauthorized();

        if (!auth.Allowed)
            return Results.StatusCode(403);

        return null;
    }

    private static async Task<IResult> ListAsync(
        HttpContext context,
        NpgsqlDataSource db,
        int page = 1,
        int pageSize = 20,
        CancellationToken ct = default)
    {
        var access = await CheckAccessAsync(
            context, db, "roles.read", ct);

        if (access is not null)
            return access;

        if (page < 1 || pageSize < 1 || pageSize > 100)
            return Results.BadRequest();

        await using var countCmd =
            db.CreateCommand("SELECT COUNT(*) FROM admin_security.roles;");

        var total = Convert.ToInt64(
            await countCmd.ExecuteScalarAsync(ct));

        await using var cmd = db.CreateCommand("""
            SELECT id, name, version
            FROM admin_security.roles
            ORDER BY name
            LIMIT @limit OFFSET @offset;
            """);

        cmd.Parameters.AddWithValue("limit", pageSize);
        cmd.Parameters.AddWithValue("offset", (page - 1) * pageSize);

        var roles = new List<object>();

        await using var reader = await cmd.ExecuteReaderAsync(ct);

        var rows = new List<(Guid Id, string Name, long Version)>();

        while (await reader.ReadAsync(ct))
            rows.Add((reader.GetGuid(0), reader.GetString(1), reader.GetInt64(2)));

        await reader.DisposeAsync();

        foreach (var role in rows)
        {
            var permissions = await GetRolePermissionsAsync(
                db, role.Id, ct);

            roles.Add(new
            {
                id = role.Id,
                name = role.Name,
                permissions
            });
        }

        return Results.Ok(new
        {
            data = roles,
            totalItems = total,
            page,
            pageSize
        });
    }

    private static async Task<IResult> GetAsync(
    Guid id,
    HttpContext context,
    NpgsqlDataSource db,
    CancellationToken ct)
    {
        var access = await CheckAccessAsync(
            context, db, "roles.read", ct);

        if (access is not null)
            return access;

        var role = await GetRoleAsync(db, id, ct);

        if (role is null)
            return Results.NotFound();

        var permissions = await GetRolePermissionsAsync(db, id, ct);

        context.Response.Headers.ETag = $"\"{role.Value.Version}\"";

        return Results.Ok(new
        {
            id,
            name = role.Value.Name,
            permissions
        });
    }

    private static async Task<IResult> CreateAsync(
        RoleInput input,
        HttpContext context,
        NpgsqlDataSource db,
        CancellationToken ct)
    {
        var auth = await AuthorizeAsync(
            context, db, "roles.manage", ct);

        if (!auth.Authenticated)
            return Results.Unauthorized();

        if (!auth.Allowed)
            return Results.StatusCode(403);

        var name = input.Name?.Trim();

        if (string.IsNullOrWhiteSpace(name) || name.Length > 128)
            return Results.BadRequest();

        var permissions = input.Permissions ?? [];

        if (permissions.Distinct().Count() != permissions.Length)
            return Results.BadRequest();

        if (!await ValidatePermissionsAsync(db, permissions, ct))
            return Results.UnprocessableEntity();

        await using var connection = await db.OpenConnectionAsync(ct);
        await using var transaction =
            await connection.BeginTransactionAsync(ct);

        var id = Guid.NewGuid();

        try
        {
            await using var cmd = connection.CreateCommand();
            cmd.Transaction = transaction;
            cmd.CommandText = """
                INSERT INTO admin_security.roles (id, name)
                VALUES (@id, @name);
                """;

            cmd.Parameters.AddWithValue("id", id);
            cmd.Parameters.AddWithValue("name", name);

            await cmd.ExecuteNonQueryAsync(ct);

            await ReplacePermissionsAsync(
                connection, transaction, id, permissions, ct);

            await WriteAuditAsync(
                connection, transaction, auth.ActorId,
                id, "role.created", ct);

            await transaction.CommitAsync(ct);
        }
        catch (PostgresException ex) when (ex.SqlState == "23505")
        {
            return Results.Conflict();
        }

        context.Response.Headers.ETag = "\"1\"";

        return Results.Created(
            $"/api/v1/roles/{id}",
            new
            {
                id,
                name,
                permissions
            });
    }

    private static async Task<IResult> UpdateAsync(
        Guid id,
        RolePatch patch,
        HttpContext context,
        NpgsqlDataSource db,
        CancellationToken ct)
    {
        var auth = await AuthorizeAsync(
            context, db, "roles.manage", ct);

        if (!auth.Authenticated)
            return Results.Unauthorized();

        if (!auth.Allowed)
            return Results.StatusCode(403);

        if (patch.Name is null && patch.Permissions is null)
            return Results.BadRequest();

        if (patch.Name is not null &&
            (string.IsNullOrWhiteSpace(patch.Name) ||
             patch.Name.Trim().Length > 128))
            return Results.BadRequest();

        if (patch.Permissions is not null)
        {
            if (patch.Permissions.Distinct().Count() !=
                patch.Permissions.Length)
                return Results.BadRequest();

            if (!await ValidatePermissionsAsync(
                db, patch.Permissions, ct))
                return Results.UnprocessableEntity();
        }

        var ifMatch = context.Request.Headers.IfMatch.ToString();

        if (string.IsNullOrWhiteSpace(ifMatch))
            return Results.StatusCode(428);

        if (!long.TryParse(
            ifMatch.Trim().Trim('"'), out var expectedVersion))
            return Results.StatusCode(412);

        await using var connection = await db.OpenConnectionAsync(ct);
        await using var transaction =
            await connection.BeginTransactionAsync(ct);

        try
        {
            await using var check = connection.CreateCommand();
            check.Transaction = transaction;
            check.CommandText = """
                SELECT name, version
                FROM admin_security.roles
                WHERE id = @id
                FOR UPDATE;
                """;

            check.Parameters.AddWithValue("id", id);

            string currentName;
            long currentVersion;

            await using (var reader = await check.ExecuteReaderAsync(ct))
            {
                if (!await reader.ReadAsync(ct))
                    return Results.NotFound();

                currentName = reader.GetString(0);
                currentVersion = reader.GetInt64(1);
            }

            if (currentVersion != expectedVersion)
                return Results.StatusCode(412);

            var newName = patch.Name?.Trim() ?? currentName;
            var newVersion = currentVersion + 1;

            await using var update = connection.CreateCommand();
            update.Transaction = transaction;
            update.CommandText = """
                UPDATE admin_security.roles
                SET name = @name,
                    version = @version
                WHERE id = @id;
                """;

            update.Parameters.AddWithValue("name", newName);
            update.Parameters.AddWithValue("version", newVersion);
            update.Parameters.AddWithValue("id", id);

            await update.ExecuteNonQueryAsync(ct);

            if (patch.Permissions is not null)
            {
                await ReplacePermissionsAsync(
                    connection,
                    transaction,
                    id,
                    patch.Permissions,
                    ct);
            }

            await WriteAuditAsync(
                connection, transaction, auth.ActorId,
                id, "role.updated", ct);

            await transaction.CommitAsync(ct);

            var permissions = await GetRolePermissionsAsync(
                db, id, ct);

            context.Response.Headers.ETag = $"\"{newVersion}\"";

            return Results.Ok(new
            {
                id,
                name = newName,
                permissions
            });
        }
        catch (PostgresException ex) when (ex.SqlState == "23505")
        {
            return Results.Conflict();
        }
    }

    private static async Task<IResult> ListPermissionsAsync(
        HttpContext context,
        NpgsqlDataSource db,
        int page = 1,
        int pageSize = 20,
        CancellationToken ct = default)
    {
        var access = await CheckAccessAsync(
            context, db, "roles.read", ct);

        if (access is not null)
            return access;

        if (page < 1 || pageSize < 1 || pageSize > 100)
            return Results.BadRequest();

        await using var countCmd =
            db.CreateCommand("SELECT COUNT(*) FROM admin_security.permissions;");

        var total = Convert.ToInt64(
            await countCmd.ExecuteScalarAsync(ct));

        await using var cmd = db.CreateCommand("""
            SELECT code
            FROM admin_security.permissions
            ORDER BY code
            LIMIT @limit OFFSET @offset;
            """);

        cmd.Parameters.AddWithValue("limit", pageSize);
        cmd.Parameters.AddWithValue("offset", (page - 1) * pageSize);

        var data = new List<string>();

        await using var reader = await cmd.ExecuteReaderAsync(ct);

        while (await reader.ReadAsync(ct))
            data.Add(reader.GetString(0));

        return Results.Ok(new
        {
            data,
            totalItems = total,
            page,
            pageSize
        });
    }

    private static async Task<(string Name, long Version)?> GetRoleAsync(
        NpgsqlDataSource db,
        Guid id,
        CancellationToken ct)
    {
        await using var cmd = db.CreateCommand("""
            SELECT name, version
            FROM admin_security.roles
            WHERE id = @id;
            """);

        cmd.Parameters.AddWithValue("id", id);

        await using var reader = await cmd.ExecuteReaderAsync(ct);

        if (!await reader.ReadAsync(ct))
            return null;

        return (reader.GetString(0), reader.GetInt64(1));
    }

    private static async Task<string[]> GetRolePermissionsAsync(
        NpgsqlDataSource db,
        Guid roleId,
        CancellationToken ct)
    {
        await using var cmd = db.CreateCommand("""
            SELECT permission_code
            FROM admin_security.role_permissions
            WHERE role_id = @id
            ORDER BY permission_code;
            """);

        cmd.Parameters.AddWithValue("id", roleId);

        var result = new List<string>();

        await using var reader = await cmd.ExecuteReaderAsync(ct);

        while (await reader.ReadAsync(ct))
            result.Add(reader.GetString(0));

        return result.ToArray();
    }

    private static async Task<bool> ValidatePermissionsAsync(
        NpgsqlDataSource db,
        string[] permissions,
        CancellationToken ct)
    {
        if (permissions.Length == 0)
            return true;

        await using var cmd = db.CreateCommand("""
            SELECT COUNT(*)
            FROM admin_security.permissions
            WHERE code = ANY(@codes);
            """);

        cmd.Parameters.AddWithValue("codes", permissions);

        var count = Convert.ToInt32(
            await cmd.ExecuteScalarAsync(ct));

        return count == permissions.Length;
    }

    private static async Task ReplacePermissionsAsync(
        NpgsqlConnection connection,
        NpgsqlTransaction transaction,
        Guid roleId,
        string[] permissions,
        CancellationToken ct)
    {
        await using (var delete = connection.CreateCommand())
        {
            delete.Transaction = transaction;
            delete.CommandText = """
                DELETE FROM admin_security.role_permissions
                WHERE role_id = @id;
                """;

            delete.Parameters.AddWithValue("id", roleId);
            await delete.ExecuteNonQueryAsync(ct);
        }

        foreach (var permission in permissions)
        {
            await using var insert = connection.CreateCommand();
            insert.Transaction = transaction;
            insert.CommandText = """
                INSERT INTO admin_security.role_permissions
                    (role_id, permission_code)
                VALUES (@role, @permission);
                """;

            insert.Parameters.AddWithValue("role", roleId);
            insert.Parameters.AddWithValue("permission", permission);

            await insert.ExecuteNonQueryAsync(ct);
        }
    }

    private static async Task WriteAuditAsync(
        NpgsqlConnection connection,
        NpgsqlTransaction transaction,
        Guid actorId,
        Guid roleId,
        string action,
        CancellationToken ct)
    {
        var eventId = Guid.NewGuid();
        var correlationId = Guid.NewGuid();

        var payloadHash = SHA256.HashData(
            Encoding.UTF8.GetBytes($"{action}:{roleId}:{actorId}"));

        await using var cmd = connection.CreateCommand();
        cmd.Transaction = transaction;
        cmd.CommandText = """
            INSERT INTO admin_security.audit_events
                (service, event_id, actor_id, occurred_at,
                 correlation_id, object_type, object_id,
                 action, result, payload_hash)
            VALUES
                ('admin-security', @event, @actor, NOW(),
                 @correlation, 'role', @object,
                 @action, 'success', @hash);
            """;

        cmd.Parameters.AddWithValue("event", eventId);
        cmd.Parameters.AddWithValue("actor", actorId);
        cmd.Parameters.AddWithValue("correlation", correlationId);
        cmd.Parameters.AddWithValue("object", roleId);
        cmd.Parameters.AddWithValue("action", action);
        cmd.Parameters.AddWithValue("hash", payloadHash);

        await cmd.ExecuteNonQueryAsync(ct);
    }

    public sealed record RoleInput(
        string Name,
        string[] Permissions);

    public sealed class RolePatch
    {
        public string? Name { get; set; }
        public string[]? Permissions { get; set; }
    }
}