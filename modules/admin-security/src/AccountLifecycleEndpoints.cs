using System.Security.Cryptography;
using System.Text;
using Npgsql;

public static class AccountLifecycleEndpoints
{
    public static void MapAccountLifecycleEndpoints(this WebApplication app)
    {
        app.MapPost("/api/v1/auth/register", RegisterClientAsync);
        app.MapPost("/api/v1/auth/bootstrap", BootstrapAsync);
        app.MapPost("/api/v1/auth/change-password", ChangePasswordAsync);
        app.MapPost("/api/v1/partner-invitations", CreatePartnerInvitationAsync);
        app.MapPost("/api/v1/partner-invitations/redeem", RedeemPartnerInvitationAsync);
    }

    private static async Task<IResult> RegisterClientAsync(
        RegisterClientRequest input, NpgsqlDataSource db, CancellationToken ct)
    {
        if (!ValidLogin(input.Login) || !ValidPassword(input.Password) ||
            string.IsNullOrWhiteSpace(input.DisplayName) || input.DisplayName.Trim().Length > 256 ||
            (input.Email is not null && (input.Email.Length > 320 || !input.Email.Contains('@'))))
            return Results.BadRequest(new { error = "Invalid registration data." });

        var id = Guid.NewGuid();
        try
        {
            await using var cmd = db.CreateCommand("""
                INSERT INTO da_admin.users
                    (id, login, display_name, password_hash, kind, enabled, email)
                VALUES
                    (@id, @login, @display, @password, 'client', TRUE, @email);
                """);
            cmd.Parameters.AddWithValue("id", id);
            cmd.Parameters.AddWithValue("login", input.Login.Trim());
            cmd.Parameters.AddWithValue("display", input.DisplayName.Trim());
            cmd.Parameters.AddWithValue("password", AdminSecurity.Security.PasswordSecurity.Hash(input.Password));
            cmd.Parameters.AddWithValue("email", (object?)input.Email?.Trim() ?? DBNull.Value);
            await cmd.ExecuteNonQueryAsync(ct);
            return Results.Created($"/api/v1/users/{id}", new { id, login = input.Login.Trim(), kind = "client" });
        }
        catch (PostgresException ex) when (ex.SqlState == "23505")
        {
            return Results.Conflict(new { error = "Login or email is already registered." });
        }
    }

    private static async Task<IResult> BootstrapAsync(
        BootstrapRequest input, HttpContext context, NpgsqlDataSource db, IConfiguration config, CancellationToken ct)
    {
        var configuredToken = config["DA_BOOTSTRAP_TOKEN"];
        if (string.IsNullOrWhiteSpace(configuredToken) || !FixedEquals(input.BootstrapToken, configuredToken))
            return Results.Unauthorized();

        if (!ValidLogin(input.Login) || !ValidPassword(input.Password) ||
            string.IsNullOrWhiteSpace(input.DisplayName) || input.DisplayName.Trim().Length > 256)
            return Results.BadRequest(new { error = "Invalid administrator data." });

        await using var connection = await db.OpenConnectionAsync(ct);
        await using var tx = await connection.BeginTransactionAsync(ct);
        await using (var lockCommand = connection.CreateCommand())
        {
            lockCommand.Transaction = tx;
            lockCommand.CommandText = "SELECT pg_advisory_xact_lock(73194203);";
            await lockCommand.ExecuteNonQueryAsync(ct);
        }

        await using (var state = connection.CreateCommand())
        {
            state.Transaction = tx;
            state.CommandText = """
                SELECT completed_at FROM da_admin.bootstrap_state
                WHERE singleton = TRUE FOR UPDATE;
                """;
            var completed = await state.ExecuteScalarAsync(ct);
            if (completed is not null && completed is not DBNull)
            {
                await tx.RollbackAsync(ct);
                return Results.Conflict(new { error = "Initial administrator already exists." });
            }
        }

        await using (var existing = connection.CreateCommand())
        {
            existing.Transaction = tx;
            existing.CommandText = "SELECT EXISTS(SELECT 1 FROM da_admin.users WHERE kind='administrator' AND enabled=TRUE);";
            if ((bool)(await existing.ExecuteScalarAsync(ct) ?? true))
            {
                await tx.RollbackAsync(ct);
                return Results.Conflict(new { error = "An enabled administrator already exists." });
            }
        }

        var id = Guid.NewGuid();
        await using (var create = connection.CreateCommand())
        {
            create.Transaction = tx;
            create.CommandText = """
                INSERT INTO da_admin.users(id, login, display_name, password_hash, kind, enabled)
                VALUES (@id, @login, @display, @password, 'administrator', TRUE);
                """;
            create.Parameters.AddWithValue("id", id);
            create.Parameters.AddWithValue("login", input.Login.Trim());
            create.Parameters.AddWithValue("display", input.DisplayName.Trim());
            create.Parameters.AddWithValue("password", AdminSecurity.Security.PasswordSecurity.Hash(input.Password));
            await create.ExecuteNonQueryAsync(ct);
        }

        var roleId = Guid.NewGuid();
        await using (var role = connection.CreateCommand())
        {
            role.Transaction = tx;
            role.CommandText = """
                INSERT INTO da_admin.roles(id, name, description)
                VALUES (@id, 'Administrator', 'Initial system administrator')
                ON CONFLICT (name) DO UPDATE SET name = EXCLUDED.name
                RETURNING id;
                """;
            role.Parameters.AddWithValue("id", roleId);
            roleId = (Guid)(await role.ExecuteScalarAsync(ct))!;
        }

        await using (var grants = connection.CreateCommand())
        {
            grants.Transaction = tx;
            grants.CommandText = """
                INSERT INTO da_admin.role_permissions(role_id, permission_code)
                SELECT @role, code FROM da_admin.permissions
                ON CONFLICT DO NOTHING;
                INSERT INTO da_admin.user_roles(user_id, role_id) VALUES (@user, @role)
                ON CONFLICT DO NOTHING;
                UPDATE da_admin.bootstrap_state
                SET completed_at = NOW(), administrator_id = @user
                WHERE singleton = TRUE;
                """;
            grants.Parameters.AddWithValue("role", roleId);
            grants.Parameters.AddWithValue("user", id);
            await grants.ExecuteNonQueryAsync(ct);
        }

        await tx.CommitAsync(ct);
        return Results.Created("/api/v1/auth/me", new { id, login = input.Login.Trim(), kind = "administrator" });
    }

    private static async Task<IResult> ChangePasswordAsync(
        ChangePasswordRequest input, HttpContext context, NpgsqlDataSource db, CancellationToken ct)
    {
        if (!ValidPassword(input.NewPassword))
            return Results.BadRequest(new { error = "Password must contain 12–128 characters." });
        var token = GetBearer(context);
        if (token is null) return Results.Unauthorized();
        var hash = AdminSecurity.Security.SessionTokenSecurity.HashToken(token);

        await using var connection = await db.OpenConnectionAsync(ct);
        await using var tx = await connection.BeginTransactionAsync(ct);
        Guid userId;
        string oldHash;
        await using (var read = connection.CreateCommand())
        {
            read.Transaction = tx;
            read.CommandText = """
                SELECT u.id, u.password_hash
                FROM da_admin.sessions s JOIN da_admin.users u ON u.id=s.user_id
                WHERE s.token_hash=@token AND s.revoked_at IS NULL
                  AND s.expires_at>NOW() AND u.enabled=TRUE FOR UPDATE OF u;
                """;
            read.Parameters.AddWithValue("token", hash);
            await using var reader = await read.ExecuteReaderAsync(ct);
            if (!await reader.ReadAsync(ct)) return Results.Unauthorized();
            userId = reader.GetGuid(0);
            oldHash = reader.GetString(1);
        }

        if (!AdminSecurity.Security.PasswordSecurity.Verify(input.CurrentPassword, oldHash))
        {
            await tx.RollbackAsync(ct);
            return Results.Unauthorized();
        }

        await using (var update = connection.CreateCommand())
        {
            update.Transaction = tx;
            update.CommandText = """
                UPDATE da_admin.users
                SET password_hash=@password, must_change_password=FALSE,
                    password_changed_at=NOW(), updated_at=NOW(), version=version+1
                WHERE id=@id;
                UPDATE da_admin.sessions SET revoked_at=NOW()
                WHERE user_id=@id AND token_hash<>@token AND revoked_at IS NULL;
                """;
            update.Parameters.AddWithValue("password", AdminSecurity.Security.PasswordSecurity.Hash(input.NewPassword));
            update.Parameters.AddWithValue("id", userId);
            update.Parameters.AddWithValue("token", hash);
            await update.ExecuteNonQueryAsync(ct);
        }
        await tx.CommitAsync(ct);
        return Results.NoContent();
    }

    private static async Task<IResult> CreatePartnerInvitationAsync(
        PartnerInvitationRequest input, HttpContext context, NpgsqlDataSource db, IConfiguration config, CancellationToken ct)
    {
        var actor = await AuthorizeAdministratorAsync(context, db, ct);
        if (actor is null) return Results.Unauthorized();
        var hours = input.ValidHours is >= 1 and <= 168 ? input.ValidHours : 24;
        var raw = AdminSecurity.Security.SessionTokenSecurity.CreateToken();
        var hash = SHA256.HashData(Encoding.UTF8.GetBytes(raw));
        var id = Guid.NewGuid();
        await using var cmd = db.CreateCommand("""
            INSERT INTO da_admin.partner_invitations(id, invited_by, token_hash, expires_at)
            VALUES (@id, @actor, @hash, NOW() + (@hours * INTERVAL '1 hour'));
            """);
        cmd.Parameters.AddWithValue("id", id);
        cmd.Parameters.AddWithValue("actor", actor.Value);
        cmd.Parameters.AddWithValue("hash", hash);
        cmd.Parameters.AddWithValue("hours", hours);
        await cmd.ExecuteNonQueryAsync(ct);
        return Results.Created($"/api/v1/partner-invitations/{id}", new { id, invitationToken = raw, expiresInHours = hours });
    }

    private static async Task<IResult> RedeemPartnerInvitationAsync(
        RedeemPartnerInvitationRequest input, NpgsqlDataSource db, CancellationToken ct)
    {
        if (string.IsNullOrWhiteSpace(input.InvitationToken) || !ValidLogin(input.Login) ||
            !ValidPassword(input.Password) || string.IsNullOrWhiteSpace(input.DisplayName) ||
            input.DisplayName.Trim().Length > 256)
            return Results.BadRequest(new { error = "Invalid invitation registration data." });

        var hash = SHA256.HashData(Encoding.UTF8.GetBytes(input.InvitationToken));
        await using var connection = await db.OpenConnectionAsync(ct);
        await using var tx = await connection.BeginTransactionAsync(ct);
        Guid invitationId;
        await using (var read = connection.CreateCommand())
        {
            read.Transaction = tx;
            read.CommandText = """
                SELECT id FROM da_admin.partner_invitations
                WHERE token_hash=@hash AND accepted_at IS NULL AND revoked_at IS NULL
                  AND expires_at>NOW() FOR UPDATE;
                """;
            read.Parameters.AddWithValue("hash", hash);
            var result = await read.ExecuteScalarAsync(ct);
            if (result is not Guid id) return Results.Unauthorized();
            invitationId = id;
        }

        var userId = Guid.NewGuid();
        try
        {
            await using var create = connection.CreateCommand();
            create.Transaction = tx;
            create.CommandText = """
                INSERT INTO da_admin.users(id, login, display_name, password_hash, kind, enabled)
                VALUES (@id, @login, @display, @password, 'partner', TRUE);
                UPDATE da_admin.partner_invitations
                SET accepted_at=NOW(), accepted_user_id=@id
                WHERE id=@invitation;
                """;
            create.Parameters.AddWithValue("id", userId);
            create.Parameters.AddWithValue("login", input.Login.Trim());
            create.Parameters.AddWithValue("display", input.DisplayName.Trim());
            create.Parameters.AddWithValue("password", AdminSecurity.Security.PasswordSecurity.Hash(input.Password));
            create.Parameters.AddWithValue("invitation", invitationId);
            await create.ExecuteNonQueryAsync(ct);
            await tx.CommitAsync(ct);
            return Results.Created($"/api/v1/users/{userId}", new { id = userId, kind = "partner" });
        }
        catch (PostgresException ex) when (ex.SqlState == "23505")
        {
            await tx.RollbackAsync(ct);
            return Results.Conflict(new { error = "Login is already registered." });
        }
    }

    private static async Task<Guid?> AuthorizeAdministratorAsync(HttpContext context, NpgsqlDataSource db, CancellationToken ct)
    {
        var token = GetBearer(context);
        if (token is null) return null;
        await using var cmd = db.CreateCommand("""
            SELECT u.id FROM da_admin.sessions s JOIN da_admin.users u ON u.id=s.user_id
            WHERE s.token_hash=@hash AND s.revoked_at IS NULL AND s.expires_at>NOW()
              AND u.enabled=TRUE AND u.kind='administrator'
              AND EXISTS (SELECT 1 FROM da_admin.user_roles ur
                JOIN da_admin.role_permissions rp ON rp.role_id=ur.role_id
                WHERE ur.user_id=u.id AND rp.permission_code='users.manage')
            LIMIT 1;
            """);
        cmd.Parameters.AddWithValue("hash", AdminSecurity.Security.SessionTokenSecurity.HashToken(token));
        var result = await cmd.ExecuteScalarAsync(ct);
        return result is Guid id ? id : null;
    }

    private static string? GetBearer(HttpContext context)
    {
        var value = context.Request.Headers.Authorization.ToString();
        return value.StartsWith("Bearer ", StringComparison.OrdinalIgnoreCase)
            ? value["Bearer ".Length..].Trim() : null;
    }

    private static bool ValidLogin(string? login) =>
        !string.IsNullOrWhiteSpace(login) && login.Trim().Length <= 128;

    private static bool ValidPassword(string? password) =>
        !string.IsNullOrEmpty(password) && password.Length is >= 12 and <= 128;

    private static bool FixedEquals(string? a, string b)
    {
        if (string.IsNullOrEmpty(a)) return false;
        var x = Encoding.UTF8.GetBytes(a);
        var y = Encoding.UTF8.GetBytes(b);
        return x.Length == y.Length && CryptographicOperations.FixedTimeEquals(x, y);
    }
}

public sealed record RegisterClientRequest(string Login, string Password, string DisplayName, string? Email);
public sealed record BootstrapRequest(string BootstrapToken, string Login, string Password, string DisplayName);
public sealed record ChangePasswordRequest(string CurrentPassword, string NewPassword);
public sealed record PartnerInvitationRequest(int? ValidHours);
public sealed record RedeemPartnerInvitationRequest(string InvitationToken, string Login, string Password, string DisplayName);
