using System.Security.Cryptography;
using Npgsql;

public static class IdentityEndpoints
{
    private static readonly TimeSpan SessionLifetime = TimeSpan.FromHours(8);

    public static void MapIdentityEndpoints(this WebApplication app)
    {
        var group = app.MapGroup("/api/v1/auth");

        group.MapPost("/login", LoginAsync);
        group.MapPost("/logout", LogoutAsync);
        group.MapGet("/me", MeAsync);
    }

    private static async Task<IResult> LoginAsync(
        LoginRequest request,
        NpgsqlDataSource db,
        CancellationToken cancellationToken)
    {
        if (string.IsNullOrWhiteSpace(request.Login) ||
            string.IsNullOrEmpty(request.Password))
            return Results.BadRequest();

        const string sql = """
            SELECT id, login, display_name, password_hash, kind, enabled
            FROM admin_security.users
            WHERE LOWER(login) = LOWER(@login)
            LIMIT 1;
            """;

        await using var command = db.CreateCommand(sql);
        command.Parameters.AddWithValue("login", request.Login.Trim());

        await using var reader =
            await command.ExecuteReaderAsync(cancellationToken);

        if (!await reader.ReadAsync(cancellationToken))
            return Results.Unauthorized();

        var user = new UserData(
            reader.GetGuid(0),
            reader.GetString(1),
            reader.GetString(2),
            reader.GetString(3),
            reader.GetString(4),
            reader.GetBoolean(5));

        await reader.CloseAsync();

        if (!user.Enabled ||
            !AdminSecurity.Security.PasswordSecurity.Verify(
                request.Password, user.PasswordHash))
            return Results.Unauthorized();

        var token = AdminSecurity.Security.SessionTokenSecurity.CreateToken();
        var tokenHash =
            AdminSecurity.Security.SessionTokenSecurity.HashToken(token);
        var expiresAt = DateTimeOffset.UtcNow.Add(SessionLifetime);

        await using var insert = db.CreateCommand("""
            INSERT INTO admin_security.sessions
                (user_id, token_hash, expires_at)
            VALUES
                (@user_id, @token_hash, @expires_at);
            """);

        insert.Parameters.AddWithValue("user_id", user.Id);
        insert.Parameters.AddWithValue("token_hash", tokenHash);
        insert.Parameters.AddWithValue("expires_at", expiresAt);

        await insert.ExecuteNonQueryAsync(cancellationToken);

        var publicUser = await GetPublicUserAsync(db, user.Id, cancellationToken);
        var permissions = await GetPermissionsAsync(
            db, user.Id, user.Kind, cancellationToken);

        return Results.Json(new
        {
            accessToken = token,
            expiresAt,
            user = publicUser,
            permissions
        }, statusCode: StatusCodes.Status200OK);
    }

    private static async Task<IResult> LogoutAsync(
        HttpContext context,
        NpgsqlDataSource db,
        CancellationToken cancellationToken)
    {
        var token = GetBearerToken(context);

        if (token is null)
            return Results.Unauthorized();

        var hash =
            AdminSecurity.Security.SessionTokenSecurity.HashToken(token);

        await using var command = db.CreateCommand("""
            UPDATE admin_security.sessions
            SET revoked_at = NOW()
            WHERE token_hash = @token_hash
              AND revoked_at IS NULL
              AND expires_at > NOW();
            """);

        command.Parameters.AddWithValue("token_hash", hash);

        var affected = await command.ExecuteNonQueryAsync(cancellationToken);

        return affected == 0
            ? Results.Unauthorized()
            : Results.NoContent();
    }

    private static async Task<IResult> MeAsync(
        HttpContext context,
        NpgsqlDataSource db,
        CancellationToken cancellationToken)
    {
        var session = await GetSessionAsync(
            context, db, cancellationToken);

        if (session is null)
            return Results.Unauthorized();

        var user = await GetPublicUserAsync(
            db, session.Id, cancellationToken);

        var permissions = await GetPermissionsAsync(
            db, session.Id, session.Kind, cancellationToken);

        return Results.Ok(new { user, permissions });
    }

    private static async Task<UserData?> GetSessionAsync(
        HttpContext context,
        NpgsqlDataSource db,
        CancellationToken cancellationToken)
    {
        var token = GetBearerToken(context);

        if (token is null)
            return null;

        var hash =
            AdminSecurity.Security.SessionTokenSecurity.HashToken(token);

        await using var command = db.CreateCommand("""
            SELECT u.id, u.login, u.display_name,
                   u.password_hash, u.kind, u.enabled
            FROM admin_security.sessions s
            JOIN admin_security.users u ON u.id = s.user_id
            WHERE s.token_hash = @token_hash
              AND s.revoked_at IS NULL
              AND s.expires_at > NOW()
              AND u.enabled = TRUE
            LIMIT 1;
            """);

        command.Parameters.AddWithValue("token_hash", hash);

        await using var reader =
            await command.ExecuteReaderAsync(cancellationToken);

        if (!await reader.ReadAsync(cancellationToken))
            return null;

        return new UserData(
            reader.GetGuid(0),
            reader.GetString(1),
            reader.GetString(2),
            reader.GetString(3),
            reader.GetString(4),
            reader.GetBoolean(5));
    }

    private static string? GetBearerToken(HttpContext context)
    {
        var header = context.Request.Headers.Authorization.ToString();

        if (!header.StartsWith("Bearer ", StringComparison.OrdinalIgnoreCase))
            return null;

        var token = header["Bearer ".Length..].Trim();

        return string.IsNullOrWhiteSpace(token) ? null : token;
    }

    private static async Task<object> GetPublicUserAsync(
        NpgsqlDataSource db,
        Guid userId,
        CancellationToken cancellationToken)
    {
        await using var command = db.CreateCommand("""
            SELECT id, login, display_name, enabled, kind
            FROM admin_security.users
            WHERE id = @id;
            """);

        command.Parameters.AddWithValue("id", userId);

        await using var reader =
            await command.ExecuteReaderAsync(cancellationToken);

        if (!await reader.ReadAsync(cancellationToken))
            throw new InvalidOperationException("User not found.");

        var id = reader.GetGuid(0);
        var login = reader.GetString(1);
        var displayName = reader.GetString(2);
        var enabled = reader.GetBoolean(3);
        var kind = reader.GetString(4);

        await reader.CloseAsync();

        var roleIds = new List<Guid>();

        await using var roles = db.CreateCommand("""
            SELECT role_id
            FROM admin_security.user_roles
            WHERE user_id = @id
            ORDER BY role_id;
            """);

        roles.Parameters.AddWithValue("id", userId);

        await using var roleReader =
            await roles.ExecuteReaderAsync(cancellationToken);

        while (await roleReader.ReadAsync(cancellationToken))
            roleIds.Add(roleReader.GetGuid(0));

        return new
        {
            id,
            login,
            displayName,
            roleIds,
            enabled,
            kind
        };
    }

    private static async Task<List<string>> GetPermissionsAsync(
        NpgsqlDataSource db,
        Guid userId,
        string kind,
        CancellationToken cancellationToken)
    {
        await using var command = db.CreateCommand("""
            SELECT DISTINCT rp.permission_code
            FROM admin_security.user_roles ur
            JOIN admin_security.role_permissions rp
              ON rp.role_id = ur.role_id
            WHERE ur.user_id = @id
            ORDER BY rp.permission_code;
            """);

        command.Parameters.AddWithValue("id", userId);

        var permissions = new List<string>();

        await using var reader =
            await command.ExecuteReaderAsync(cancellationToken);

        while (await reader.ReadAsync(cancellationToken))
        {
            var permission = reader.GetString(0);

            if (kind is "client" or "partner" &&
                (permission.StartsWith("users.") ||
                 permission.StartsWith("roles.") ||
                 permission.StartsWith("audit.") ||
                 permission.StartsWith("mail.") ||
                 permission.StartsWith("backups.") ||
                 permission.StartsWith("intake.") ||
                 permission.StartsWith("workflows.")))
                continue;

            permissions.Add(permission);
        }

        return permissions;
    }

    private sealed record UserData(
        Guid Id,
        string Login,
        string DisplayName,
        string PasswordHash,
        string Kind,
        bool Enabled);
}

public sealed record LoginRequest(string Login, string Password);
