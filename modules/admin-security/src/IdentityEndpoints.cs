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
        app.MapPost("/internal/v1/auth/check", CheckAccessAsync);
        app.MapGet("/internal/v1/users/{id:guid}/identity", GetIdentityAsync);
    }

    private static bool ServiceAuthorized(HttpContext context, IConfiguration config, bool allowGeneral)
    {
        if (context.Request.Headers["X-Service-Token"].Count != 1)
            return false;
        var provided = context.Request.Headers["X-Service-Token"].ToString();
        bool Match(string? expected) => !string.IsNullOrWhiteSpace(expected) &&
            CryptographicOperations.FixedTimeEquals(
                System.Text.Encoding.UTF8.GetBytes(provided),
                System.Text.Encoding.UTF8.GetBytes(expected));
        return Match(config["DA_A_TO_D_TOKEN"]) ||
            (allowGeneral && Match(config["DA_INTERNAL_TOKEN"]));
    }

    private static IResult Error(int status, string code, string message) =>
        Results.Json(new { code, message, requestId = Guid.NewGuid() }, statusCode: status);

    private static async Task<IResult> GetIdentityAsync(Guid id, HttpContext context,
        IConfiguration config, NpgsqlDataSource db, CancellationToken ct)
    {
        if (!ServiceAuthorized(context, config, false))
            return Error(403, "FORBIDDEN", "Service access denied.");
        await using var cmd = db.CreateCommand(
            "SELECT id, kind, enabled FROM da_admin.users WHERE id = @id");
        cmd.Parameters.AddWithValue("id", id);
        await using var reader = await cmd.ExecuteReaderAsync(ct);
        if (!await reader.ReadAsync(ct))
            return Error(404, "NOT_FOUND", "User not found.");
        return Results.Ok(new { id = reader.GetGuid(0), kind = reader.GetString(1), enabled = reader.GetBoolean(2) });
    }

    private static readonly HashSet<string> AccessTypes = new(StringComparer.Ordinal)
    { "system", "order", "workflow", "comment", "file", "version", "upload",
      "intake", "user", "role", "audit", "mail", "backup" };

    private static async Task<IResult> CheckAccessAsync(AccessRequest request, HttpContext context,
        IConfiguration config, NpgsqlDataSource db, CancellationToken ct)
    {
        if (!ServiceAuthorized(context, config, true))
            return Error(403, "FORBIDDEN", "Service access denied.");
        if (string.IsNullOrWhiteSpace(request.Action) || !AccessTypes.Contains(request.ObjectType))
            return Error(400, "INVALID_REQUEST", "Invalid access request.");
        var session = await GetSessionAsync(context, db, ct);
        if (session is null)
            return Error(401, "UNAUTHORIZED", "Invalid session.");
        var perms = await GetPermissionsAsync(db, session.Id, session.Kind, ct);
        var allowed = perms.Contains(request.Action, StringComparer.Ordinal);
        // A alone authorizes individual objects. B and D must not infer order membership.
        var orderId = request.OrderId ?? (request.ObjectType == "order" ? request.ObjectId : null);
        if (allowed && orderId.HasValue)
        {
            var url = config["DA_CORE_URL"];
            var token = config["DA_D_TO_A_TOKEN"];
            if (string.IsNullOrWhiteSpace(url) || string.IsNullOrWhiteSpace(token))
                return Error(503, "MODULE_UNAVAILABLE", "Order membership unavailable.");
            try
            {
                using var handler = new HttpClientHandler { AllowAutoRedirect = false };
                using var client = new HttpClient(handler) { Timeout = TimeSpan.FromSeconds(3) };
                using var query = new HttpRequestMessage(HttpMethod.Get,
                    url.TrimEnd('/') + $"/internal/v1/orders/{orderId.Value}/access/{session.Id}");
                query.Headers.Add("X-Service-Token", token);
                using var response = await client.SendAsync(query, ct);
                if (response.StatusCode == System.Net.HttpStatusCode.NotFound) allowed = false;
                else if (response.IsSuccessStatusCode)
                {
                    var membership = await response.Content.ReadFromJsonAsync<OrderMembership>(cancellationToken: ct);
                    if (membership is null || membership.OrderId != orderId.Value ||
                        membership.UserId != session.Id || membership.Kinds is null)
                        return Error(503, "MODULE_UNAVAILABLE", "Order membership unavailable.");
                    var kind = session.Kind == "administrator" ? "employee" : session.Kind;
                    allowed = membership.Kinds.Contains(kind, StringComparer.Ordinal);
                }
                else return Error(503, "MODULE_UNAVAILABLE", "Order membership unavailable.");
            }
            catch (Exception ex) when (ex is HttpRequestException or TaskCanceledException or System.Text.Json.JsonException)
            {
                return Error(503, "MODULE_UNAVAILABLE", "Order membership unavailable.");
            }
        }
        else if (allowed && request.ObjectId.HasValue &&
                 request.ObjectType is "file" or "version" or "upload" or "comment")
            allowed = false;
        return Results.Ok(new { allowed, userId = session.Id });
    }

    public sealed record AccessRequest(string Action, string ObjectType, Guid? ObjectId, Guid? OrderId);
    public sealed record OrderMembership(Guid OrderId, Guid UserId, string[] Kinds, bool Archived);

    private static async Task<IResult> LoginAsync(
        LoginRequest request,
        HttpContext context,
        LoginRateLimiter limiter,
        NpgsqlDataSource db,
        CancellationToken cancellationToken)
    {
        // Limit admitted login attempts before database or password work.
        // Never trust forwarded addresses supplied by the caller.
        var retry = limiter.Admit(request.Login);
        if (retry > 0)
        {
            context.Response.Headers.RetryAfter = retry.ToString(System.Globalization.CultureInfo.InvariantCulture);
            return Error(429, "RATE_LIMITED", "Too many login attempts.");
        }

        if (string.IsNullOrWhiteSpace(request.Login) || request.Login.Trim().Length > 128 ||
            string.IsNullOrEmpty(request.Password) || request.Password.Length > 4096)
            return Error(400, "INVALID_REQUEST", "Invalid login or password.");

        const string sql = """
            SELECT id, login, display_name, password_hash, kind, enabled
            FROM da_admin.users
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
            INSERT INTO da_admin.sessions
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
            UPDATE da_admin.sessions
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
            FROM da_admin.sessions s
            JOIN da_admin.users u ON u.id = s.user_id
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
        if (context.Request.Headers.Authorization.Count != 1) return null;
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
            FROM da_admin.users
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
            FROM da_admin.user_roles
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
            FROM da_admin.user_roles ur
            JOIN da_admin.role_permissions rp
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
