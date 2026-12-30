using System.Security.Cryptography;
using System.Text;
using System.Text.Json;
using Npgsql;

public static class UserEndpoints
{
    public static void MapUserEndpoints(this WebApplication app)
    {
        var group = app.MapGroup("/api/v1/users");

        group.MapGet("/", ListAsync);
        group.MapPost("/", CreateAsync);
        group.MapGet("/{id:guid}", GetAsync);
        group.MapPatch("/{id:guid}", UpdateAsync);
    }

    private static async Task<Guid?> AuthorizeAsync(
        HttpContext context,
        NpgsqlDataSource db,
        string permission,
        CancellationToken ct)
    {
        var header = context.Request.Headers.Authorization.ToString();
        if (!header.StartsWith("Bearer ", StringComparison.OrdinalIgnoreCase))
            return null;

        var token = header["Bearer ".Length..].Trim();
        if (token.Length == 0) return null;

        var hash = AdminSecurity.Security.SessionTokenSecurity.HashToken(token);

        await using var cmd = db.CreateCommand("""
            SELECT u.id,
                   EXISTS (
                       SELECT 1
                       FROM da_admin.user_roles ur
                       JOIN da_admin.role_permissions rp ON rp.role_id = ur.role_id
                       WHERE ur.user_id = u.id
                         AND rp.permission_code = @permission
                   ) AS allowed
            FROM da_admin.sessions s
            JOIN da_admin.users u ON u.id = s.user_id
            WHERE s.token_hash = @hash
              AND s.revoked_at IS NULL
              AND s.expires_at > NOW()
              AND u.enabled = TRUE
              AND u.kind = 'administrator'
            LIMIT 1;
            """);

        cmd.Parameters.AddWithValue("hash", hash);
        cmd.Parameters.AddWithValue("permission", permission);

        await using var reader = await cmd.ExecuteReaderAsync(ct);
        if (!await reader.ReadAsync(ct))
            return null;
        return reader.GetBoolean(1) ? reader.GetGuid(0) : Guid.Empty;
    }

    private static async Task<IResult> ListAsync(
        HttpContext context,
        NpgsqlDataSource db,
        int page = 1,
        int pageSize = 20,
        CancellationToken ct = default)
    {
        var actor = await AuthorizeAsync(context, db, "users.read", ct);
        if (actor is null) return Results.Unauthorized();
        if (actor == Guid.Empty) return Results.Forbid();
        if (actor == Guid.Empty) return Results.Forbid();

        if (page < 1 || pageSize < 1 || pageSize > 100)
            return Results.BadRequest();

        await using var countCmd = db.CreateCommand(
            "SELECT COUNT(*) FROM da_admin.users;");

        var total = Convert.ToInt32(
            await countCmd.ExecuteScalarAsync(ct));

        await using var cmd = db.CreateCommand("""
            SELECT u.id, u.login, u.display_name, u.enabled, u.kind,
                   COALESCE(
                       ARRAY_AGG(ur.role_id) FILTER (WHERE ur.role_id IS NOT NULL),
                       ARRAY[]::uuid[]
                   ) AS role_ids
            FROM da_admin.users u
            LEFT JOIN da_admin.user_roles ur ON ur.user_id = u.id
            GROUP BY u.id
            ORDER BY u.login
            LIMIT @limit OFFSET @offset;
            """);

        cmd.Parameters.AddWithValue("limit", pageSize);
        cmd.Parameters.AddWithValue("offset", (page - 1) * pageSize);

        var users = new List<object>();

        await using var reader = await cmd.ExecuteReaderAsync(ct);
        while (await reader.ReadAsync(ct))
        {
            users.Add(new
            {
                id = reader.GetGuid(0),
                login = reader.GetString(1),
                displayName = reader.GetString(2),
                enabled = reader.GetBoolean(3),
                kind = reader.GetString(4),
                roleIds = reader.GetFieldValue<Guid[]>(5)
            });
        }

        return Results.Ok(new
        {
            data = users,
            totalItems = total,
            page,
            pageSize
        });
    }

    private static async Task<IResult> CreateAsync(
        HttpContext context,
        NpgsqlDataSource db,
        UserInput input,
        CancellationToken ct)
    {
        var actor = await AuthorizeAsync(context, db, "users.manage", ct);
        if (actor is null) return Results.Unauthorized();
        if (actor == Guid.Empty) return Results.Forbid();

        if (string.IsNullOrWhiteSpace(input.Login) ||
            input.Login.Length > 128 ||
            string.IsNullOrWhiteSpace(input.DisplayName) ||
            input.DisplayName.Length > 256 ||
            input.Password is null ||
            input.Password.Length < 12 ||
            input.Password.Length > 128 ||
            !ValidKind(input.Kind) ||
            input.RoleIds is null ||
            input.RoleIds.Distinct().Count() != input.RoleIds.Length)
            return Results.BadRequest();

        var login = input.Login.Trim();
        if (login.Length == 0) return Results.BadRequest();

        await using var connection = await db.OpenConnectionAsync(ct);
        await using var tx = await connection.BeginTransactionAsync(ct);

        try
        {
            await ValidateRolesAsync(db, tx, input.RoleIds, ct);

            var id = Guid.NewGuid();
            var passwordHash =
                AdminSecurity.Security.PasswordSecurity.Hash(input.Password);

            await using var insert = db.CreateCommand("""
                INSERT INTO da_admin.users
                    (id, login, display_name, password_hash, kind, enabled, must_change_password)
                VALUES
                    (@id, @login, @display, @password, @kind, @enabled, @must_change_password);
                """, tx);

            insert.Parameters.AddWithValue("id", id);
            insert.Parameters.AddWithValue("login", login);
            insert.Parameters.AddWithValue("display", input.DisplayName.Trim());
            insert.Parameters.AddWithValue("password", passwordHash);
            insert.Parameters.AddWithValue("kind", input.Kind);
            insert.Parameters.AddWithValue("enabled", input.Enabled ?? true);
            insert.Parameters.AddWithValue("must_change_password", input.Kind == "employee");

            await insert.ExecuteNonQueryAsync(ct);
            await SetRolesAsync(db, tx, id, input.RoleIds, ct);
            await tx.CommitAsync(ct);

            var user = await ReadUserAsync(db, id, ct);
            context.Response.Headers.Location = $"/api/v1/users/{id}";
            context.Response.Headers.ETag = "\"1\"";

            return Results.Json(user, statusCode: 201);
        }
        catch (ArgumentException)
        {
            await tx.RollbackAsync(ct);
            return Results.BadRequest(new { error = "One or more role IDs do not exist." });
        }
        catch (PostgresException ex) when (ex.SqlState == "23505")
        {
            await tx.RollbackAsync(ct);
            return Results.Conflict();
        }
    }

    private static async Task<IResult> GetAsync(
        Guid id,
        HttpContext context,
        NpgsqlDataSource db,
        CancellationToken ct)
    {
        var actor = await AuthorizeAsync(context, db, "users.read", ct);
        if (actor is null) return Results.Unauthorized();
        if (actor == Guid.Empty) return Results.Forbid();

        var user = await ReadUserAsync(db, id, ct);
        if (user is null) return Results.NotFound();

        var version = await GetVersionAsync(db, id, ct);
        context.Response.Headers.ETag = $"\"{version}\"";

        return Results.Ok(user);
    }

    private static async Task<IResult> UpdateAsync(
        Guid id,
        HttpContext context,
        NpgsqlDataSource db,
        UserPatch input,
        CancellationToken ct)
    {
        var actor = await AuthorizeAsync(context, db, "users.manage", ct);
        if (actor is null) return Results.Unauthorized();
        if (actor == Guid.Empty) return Results.Forbid();

        if (input.IsEmpty ||
            (input.Login is not null &&
             (string.IsNullOrWhiteSpace(input.Login) || input.Login.Length > 128)) ||
            (input.DisplayName is not null &&
             (string.IsNullOrWhiteSpace(input.DisplayName) || input.DisplayName.Length > 256)) ||
            (input.Password is not null &&
             (input.Password.Length < 12 || input.Password.Length > 128)) ||
            (input.Kind is not null && !ValidKind(input.Kind)) ||
            (input.RoleIds is not null &&
             input.RoleIds.Distinct().Count() != input.RoleIds.Length))
            return Results.BadRequest();

        var ifMatch = context.Request.Headers.IfMatch.ToString();
        if (string.IsNullOrWhiteSpace(ifMatch))
            return Results.StatusCode(428);

        if (!long.TryParse(ifMatch.Trim('"'), out var expectedVersion))
            return Results.StatusCode(412);

        await using var connection = await db.OpenConnectionAsync(ct);
        await using var tx = await connection.BeginTransactionAsync(ct);

        try
        {
            await using var current = db.CreateCommand("""
                SELECT version, enabled, kind, login
                FROM da_admin.users
                WHERE id = @id
                FOR UPDATE;
                """, tx);

            current.Parameters.AddWithValue("id", id);

            await using var reader = await current.ExecuteReaderAsync(ct);
            if (!await reader.ReadAsync(ct))
            {
                await reader.CloseAsync();
                await tx.RollbackAsync(ct);
                return Results.NotFound();
            }

            var version = reader.GetInt64(0);
            var oldEnabled = reader.GetBoolean(1);
            var oldKind = reader.GetString(2);
            var oldLogin = reader.GetString(3);
            await reader.CloseAsync();

            if (version != expectedVersion)
            {
                await tx.RollbackAsync(ct);
                return Results.StatusCode(412);
            }

            if (input.RoleIds is not null)
                await ValidateRolesAsync(db, tx, input.RoleIds, ct);

            var newEnabled = input.Enabled ?? oldEnabled;
            var newKind = input.Kind ?? oldKind;

            if (oldEnabled && oldKind == "administrator" &&
                (!newEnabled || newKind != "administrator"))
            {
                await using var adminLock = db.CreateCommand(
                    "SELECT pg_advisory_xact_lock(73194202);", tx);
                await adminLock.ExecuteNonQueryAsync(ct);

                await using var remainingAdmins = db.CreateCommand("""
                    SELECT COUNT(*)
                    FROM da_admin.users
                    WHERE enabled = TRUE
                      AND kind = 'administrator'
                      AND id <> @id;
                    """, tx);
                remainingAdmins.Parameters.AddWithValue("id", id);

                var count = Convert.ToInt32(
                    await remainingAdmins.ExecuteScalarAsync(ct));
                if (count == 0)
                {
                    await tx.RollbackAsync(ct);
                    return Results.Conflict(new {
                        error = "The last enabled administrator cannot be disabled or demoted."
                    });
                }
            }

            var revokeSessions =
                (oldEnabled && !newEnabled) ||
                input.Password is not null ||
                newKind != oldKind;

            await using var update = db.CreateCommand("""
                UPDATE da_admin.users
                SET login = COALESCE(@login, login),
                    display_name = COALESCE(@display, display_name),
                    password_hash = COALESCE(@password, password_hash),
                    must_change_password = CASE
                        WHEN @password IS NOT NULL THEN TRUE
                        ELSE must_change_password
                    END,
                    enabled = COALESCE(@enabled, enabled),
                    kind = COALESCE(@kind, kind),
                    version = version + 1,
                    updated_at = NOW()
                WHERE id = @id;
                """, tx);

            update.Parameters.AddWithValue("id", id);
            update.Parameters.AddWithValue("login", (object?)input.Login?.Trim() ?? DBNull.Value);
            update.Parameters.AddWithValue("display", (object?)input.DisplayName?.Trim() ?? DBNull.Value);
            update.Parameters.AddWithValue("password",
                (object?)(input.Password is null ? null :
                    AdminSecurity.Security.PasswordSecurity.Hash(input.Password))
                ?? DBNull.Value);
            update.Parameters.AddWithValue("enabled", (object?)input.Enabled ?? DBNull.Value);
            update.Parameters.AddWithValue("kind", (object?)input.Kind ?? DBNull.Value);

            await update.ExecuteNonQueryAsync(ct);

            if (input.RoleIds is not null)
                await SetRolesAsync(db, tx, id, input.RoleIds, ct);

            if (!oldEnabled && newEnabled)
            {
                var loginKey = Convert.ToHexString(SHA256.HashData(
                    Encoding.UTF8.GetBytes(oldLogin.Trim().ToUpperInvariant())));
                await using var resetLockout = db.CreateCommand("""
                    DELETE FROM da_admin.login_attempts WHERE login_key = @key;
                    """, tx);
                resetLockout.Parameters.AddWithValue("key", loginKey);
                await resetLockout.ExecuteNonQueryAsync(ct);
            }

            if (revokeSessions)
            {
                await using var revoke = db.CreateCommand("""
                    UPDATE da_admin.sessions
                    SET revoked_at = NOW()
                    WHERE user_id = @id AND revoked_at IS NULL;
                    """, tx);

                revoke.Parameters.AddWithValue("id", id);
                await revoke.ExecuteNonQueryAsync(ct);
            }

            await tx.CommitAsync(ct);
        }
        catch (ArgumentException)
        {
            await tx.RollbackAsync(ct);
            return Results.BadRequest(new { error = "One or more role IDs do not exist." });
        }
        catch (ArgumentException)
        {
            await tx.RollbackAsync(ct);
            return Results.BadRequest(new { error = "One or more role IDs do not exist." });
        }
        catch (PostgresException ex) when (ex.SqlState == "23505")
        {
            await tx.RollbackAsync(ct);
            return Results.Conflict();
        }

        var updated = await ReadUserAsync(db, id, ct);
        var newVersion = await GetVersionAsync(db, id, ct);
        context.Response.Headers.ETag = $"\"{newVersion}\"";

        return Results.Ok(updated);
    }

    private static bool ValidKind(string? kind) =>
        kind is "administrator" or "employee" or "client" or "partner";

    private static async Task ValidateRolesAsync(
        NpgsqlDataSource db,
        NpgsqlTransaction tx,
        Guid[] roleIds,
        CancellationToken ct)
    {
        if (roleIds.Length == 0) return;

        await using var cmd = db.CreateCommand("""
            SELECT COUNT(*) FROM da_admin.roles
            WHERE id = ANY(@ids);
            """, tx);

        cmd.Parameters.AddWithValue("ids", roleIds);
        var count = Convert.ToInt32(await cmd.ExecuteScalarAsync(ct));

        if (count != roleIds.Length)
            throw new ArgumentException("One or more roles do not exist.");
    }

    private static async Task SetRolesAsync(
        NpgsqlDataSource db,
        NpgsqlTransaction tx,
        Guid userId,
        Guid[] roleIds,
        CancellationToken ct)
    {
        await using (var delete = db.CreateCommand(
            "DELETE FROM da_admin.user_roles WHERE user_id = @id;", tx))
        {
            delete.Parameters.AddWithValue("id", userId);
            await delete.ExecuteNonQueryAsync(ct);
        }

        foreach (var roleId in roleIds)
        {
            await using var insert = db.CreateCommand("""
                INSERT INTO da_admin.user_roles(user_id, role_id)
                VALUES (@user, @role);
                """, tx);

            insert.Parameters.AddWithValue("user", userId);
            insert.Parameters.AddWithValue("role", roleId);
            await insert.ExecuteNonQueryAsync(ct);
        }
    }

    private static async Task<object?> ReadUserAsync(
        NpgsqlDataSource db,
        Guid id,
        CancellationToken ct)
    {
        await using var cmd = db.CreateCommand("""
            SELECT u.id, u.login, u.display_name, u.enabled, u.kind,
                   COALESCE(
                       ARRAY_AGG(ur.role_id) FILTER (WHERE ur.role_id IS NOT NULL),
                       ARRAY[]::uuid[]
                   )
            FROM da_admin.users u
            LEFT JOIN da_admin.user_roles ur ON ur.user_id = u.id
            WHERE u.id = @id
            GROUP BY u.id;
            """);

        cmd.Parameters.AddWithValue("id", id);

        await using var reader = await cmd.ExecuteReaderAsync(ct);
        if (!await reader.ReadAsync(ct)) return null;

        return new
        {
            id = reader.GetGuid(0),
            login = reader.GetString(1),
            displayName = reader.GetString(2),
            enabled = reader.GetBoolean(3),
            kind = reader.GetString(4),
            roleIds = reader.GetFieldValue<Guid[]>(5)
        };
    }

    private static async Task<long> GetVersionAsync(
        NpgsqlDataSource db,
        Guid id,
        CancellationToken ct)
    {
        await using var cmd = db.CreateCommand(
            "SELECT version FROM da_admin.users WHERE id = @id;");

        cmd.Parameters.AddWithValue("id", id);
        return Convert.ToInt64(await cmd.ExecuteScalarAsync(ct));
    }
}

public sealed record UserInput(
    string Login,
    string DisplayName,
    string Password,
    Guid[] RoleIds,
    string Kind,
    bool? Enabled);

public sealed class UserPatch
{
    public string? Login { get; set; }
    public string? DisplayName { get; set; }
    public string? Password { get; set; }
    public Guid[]? RoleIds { get; set; }
    public bool? Enabled { get; set; }
    public string? Kind { get; set; }

    public bool IsEmpty =>
        Login is null && DisplayName is null && Password is null &&
        RoleIds is null && Enabled is null && Kind is null;
}


public static class NpgsqlTransactionCommandExtensions
{
    public static NpgsqlCommand CreateCommand(
        this NpgsqlDataSource dataSource,
        string commandText,
        NpgsqlTransaction transaction)
    {
        var connection = transaction.Connection as NpgsqlConnection
            ?? throw new InvalidOperationException("Transaction connection is unavailable.");

        var command = connection.CreateCommand();
        command.CommandText = commandText;
        command.Transaction = transaction;
        return command;
    }
}
