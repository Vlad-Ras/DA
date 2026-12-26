using System.Security.Cryptography;
using Npgsql;

public static class MailSettingsEndpoints
{
    public static void MapMailSettingsEndpoints(this WebApplication app)
    {
        app.MapGet("/api/v1/settings/mail", GetAsync);
        app.MapPut("/api/v1/settings/mail", PutAsync);
    }

    private static async Task<IResult> GetAsync(
        HttpContext context,
        NpgsqlDataSource db)
    {
        var authorization = await AuthorizeAsync(context, db);
        if (authorization is not null)
            return authorization;

        await using var connection = await db.OpenConnectionAsync();
        await using var command = connection.CreateCommand();

        command.CommandText = """
            SELECT enabled, host, port, username, mailbox, tls_mode,
                   password_encrypted IS NOT NULL, version
            FROM admin_security.mail_settings
            WHERE id = 1;
            """;

        await using var reader = await command.ExecuteReaderAsync();

        if (!await reader.ReadAsync())
        {
            context.Response.Headers.ETag = "\"0\"";

            return Results.Ok(new MailSettingsView(
                false, null, null, null, "INBOX", null, false));
        }

        var view = new MailSettingsView(
            reader.GetBoolean(0),
            reader.IsDBNull(1) ? null : reader.GetString(1),
            reader.IsDBNull(2) ? null : reader.GetInt32(2),
            reader.IsDBNull(3) ? null : reader.GetString(3),
            reader.GetString(4),
            reader.IsDBNull(5) ? null : reader.GetString(5),
            reader.GetBoolean(6));

        context.Response.Headers.ETag =
            $"\"{reader.GetInt64(7)}\"";

        return Results.Ok(view);
    }

    private static async Task<IResult> PutAsync(
        HttpContext context,
        NpgsqlDataSource db,
        MailSettings input)
    {
        var authorization = await AuthorizeAsync(context, db);
        if (authorization is not null)
            return authorization;

        var ifMatch = context.Request.Headers.IfMatch.ToString();

        if (string.IsNullOrWhiteSpace(ifMatch))
            return Results.StatusCode(428);

        if (!long.TryParse(
                ifMatch.Trim().Trim('"'),
                out var expectedVersion) ||
            expectedVersion < 0 ||
            ifMatch.StartsWith("W/", StringComparison.OrdinalIgnoreCase))
        {
            return Results.BadRequest(new
            {
                error = "Invalid If-Match header."
            });
        }

        if (input.Host?.Length > 253 ||
            input.Username?.Length > 256 ||
            input.Mailbox?.Length > 255 ||
            input.Password?.Length > 4096 ||
            (input.Host is not null && string.IsNullOrWhiteSpace(input.Host)) ||
            (input.Mailbox is not null && string.IsNullOrWhiteSpace(input.Mailbox)) ||
            (input.Port.HasValue &&
                (input.Port.Value < 1 || input.Port.Value > 65535)) ||
            (input.TlsMode is not null &&
                input.TlsMode is not ("implicit_tls" or "starttls")))
        {
            return Results.BadRequest(new
            {
                error = "Invalid mail settings."
            });
        }

        if (input.Password is not null && input.Password.Length == 0)
        {
            return Results.BadRequest(new
            {
                error = "Password cannot be empty."
            });
        }

        byte[]? encryptedPassword = null;

        if (input.Password is not null)
        {
            try
            {
                encryptedPassword = EncryptPassword(input.Password);
            }
            catch (InvalidOperationException exception)
            {
                return Results.Problem(
                    exception.Message,
                    statusCode: 500);
            }
        }

        await using var connection = await db.OpenConnectionAsync();
        await using var transaction =
            await connection.BeginTransactionAsync();

        bool exists;
        long currentVersion;
        byte[]? currentPassword;

        await using (var read = connection.CreateCommand())
        {
            read.Transaction = transaction;
            read.CommandText = """
                SELECT version, password_encrypted
                FROM admin_security.mail_settings
                WHERE id = 1
                FOR UPDATE;
                """;

            await using var reader = await read.ExecuteReaderAsync();

            exists = await reader.ReadAsync();

            currentVersion = exists ? reader.GetInt64(0) : 0;

            currentPassword = exists && !reader.IsDBNull(1)
                ? (byte[])reader[1]
                : null;
        }

        if (currentVersion != expectedVersion)
        {
            await transaction.RollbackAsync();
            return Results.StatusCode(412);
        }

        var passwordToSave = encryptedPassword ?? currentPassword;

        if (input.Enabled)
        {
            if (string.IsNullOrWhiteSpace(input.Host) ||
                !input.Port.HasValue ||
                string.IsNullOrWhiteSpace(input.Username) ||
                string.IsNullOrWhiteSpace(input.Mailbox) ||
                string.IsNullOrWhiteSpace(input.TlsMode) ||
                passwordToSave is null)
            {
                await transaction.RollbackAsync();

                return Results.UnprocessableEntity(new
                {
                    error = "Enabled mail settings require host, port, username, mailbox, TLS mode and configured password."
                });
            }
        }

        var nextVersion = currentVersion + 1;

        await using (var command = connection.CreateCommand())
        {
            command.Transaction = transaction;

            command.CommandText = """
                INSERT INTO admin_security.mail_settings
                    (id, enabled, host, port, username,
                     password_encrypted, mailbox, tls_mode,
                     version, updated_at)
                VALUES
                    (1, @enabled, @host, @port, @username,
                     @password, @mailbox, @tls, @version, NOW())
                ON CONFLICT (id) DO UPDATE SET
                    enabled = EXCLUDED.enabled,
                    host = EXCLUDED.host,
                    port = EXCLUDED.port,
                    username = EXCLUDED.username,
                    password_encrypted = EXCLUDED.password_encrypted,
                    mailbox = EXCLUDED.mailbox,
                    tls_mode = EXCLUDED.tls_mode,
                    version = EXCLUDED.version,
                    updated_at = NOW();
                """;

            command.Parameters.AddWithValue("enabled", input.Enabled);
            command.Parameters.AddWithValue("host", (object?)input.Host ?? DBNull.Value);
            command.Parameters.AddWithValue("port", (object?)input.Port ?? DBNull.Value);
            command.Parameters.AddWithValue("username", (object?)input.Username ?? DBNull.Value);
            command.Parameters.AddWithValue("password", (object?)passwordToSave ?? DBNull.Value);
            command.Parameters.AddWithValue(
                "mailbox",
                string.IsNullOrWhiteSpace(input.Mailbox) ? "INBOX" : input.Mailbox);
            command.Parameters.AddWithValue("tls", (object?)input.TlsMode ?? DBNull.Value);
            command.Parameters.AddWithValue("version", nextVersion);

            await command.ExecuteNonQueryAsync();
        }

        await transaction.CommitAsync();

        context.Response.Headers.ETag = $"\"{nextVersion}\"";

        return Results.Ok(new MailSettingsView(
            input.Enabled,
            input.Host,
            input.Port,
            input.Username,
            string.IsNullOrWhiteSpace(input.Mailbox) ? "INBOX" : input.Mailbox,
            input.TlsMode,
            passwordToSave is not null));
    }

    private static async Task<IResult?> AuthorizeAsync(
        HttpContext context,
        NpgsqlDataSource db)
    {
        var header = context.Request.Headers.Authorization.ToString();

        if (!header.StartsWith("Bearer ", StringComparison.OrdinalIgnoreCase))
            return Results.Unauthorized();

        var token = header["Bearer ".Length..].Trim();

        if (token.Length == 0)
            return Results.Unauthorized();

        var tokenHash = SHA256.HashData(
            System.Text.Encoding.UTF8.GetBytes(token));

        await using var connection = await db.OpenConnectionAsync();
        await using var command = connection.CreateCommand();

        command.CommandText = """
            SELECT EXISTS (
                SELECT 1
                FROM admin_security.sessions s
                JOIN admin_security.users u ON u.id = s.user_id
                JOIN admin_security.user_roles ur ON ur.user_id = u.id
                JOIN admin_security.role_permissions rp ON rp.role_id = ur.role_id
                WHERE s.token_hash = @tokenHash
                  AND s.revoked_at IS NULL
                  AND s.expires_at > NOW()
                  AND u.enabled = TRUE
                  AND u.kind = 'administrator'
                  AND rp.permission_code = 'mail.manage'
            );
            """;

        command.Parameters.AddWithValue("tokenHash", tokenHash);

        var authorized = (bool)(await command.ExecuteScalarAsync() ?? false);

        if (!authorized)
            return Results.Forbid();

        return null;
    }

    private static byte[] EncryptPassword(string password)
    {
        var keyText = Environment.GetEnvironmentVariable(
            "DA_MAIL_SETTINGS_KEY");

        if (string.IsNullOrWhiteSpace(keyText))
        {
            throw new InvalidOperationException(
                "DA_MAIL_SETTINGS_KEY is not configured.");
        }

        byte[] key;

        try
        {
            key = Convert.FromBase64String(keyText);
        }
        catch (FormatException)
        {
            throw new InvalidOperationException(
                "DA_MAIL_SETTINGS_KEY must be valid Base64.");
        }

        if (key.Length != 32)
        {
            throw new InvalidOperationException(
                "DA_MAIL_SETTINGS_KEY must decode to exactly 32 bytes.");
        }

        var nonce = RandomNumberGenerator.GetBytes(12);
        var plaintext = System.Text.Encoding.UTF8.GetBytes(password);
        var ciphertext = new byte[plaintext.Length];
        var tag = new byte[16];

        using var aes = new AesGcm(key, 16);
        aes.Encrypt(nonce, plaintext, ciphertext, tag);

        return [.. nonce, .. tag, .. ciphertext];
    }

    private sealed record MailSettings(
        bool Enabled,
        string? Host,
        int? Port,
        string? Username,
        string? Password,
        string? Mailbox,
        string? TlsMode);

    private sealed record MailSettingsView(
        bool Enabled,
        string? Host,
        int? Port,
        string? Username,
        string? Mailbox,
        string? TlsMode,
        bool PasswordConfigured);
}