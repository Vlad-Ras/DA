
using System.Reflection;
using Npgsql;

public sealed class MigrationRunner(
    NpgsqlDataSource dataSource,
    ILogger<MigrationRunner> logger)
{
    public async Task ApplyAsync(
        CancellationToken cancellationToken = default)
    {
        await using var connection =
            await dataSource.OpenConnectionAsync(cancellationToken);

        // Создаём собственную схему и журнал миграций.
        await using (var setup = new NpgsqlCommand("""
            CREATE SCHEMA IF NOT EXISTS admin_security;

            CREATE TABLE IF NOT EXISTS admin_security.schema_migrations (
                name VARCHAR(255) PRIMARY KEY,
                applied_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
            );
            """, connection))
        {
            await setup.ExecuteNonQueryAsync(cancellationToken);
        }

        var assembly = Assembly.GetExecutingAssembly();

        var migrations = assembly
            .GetManifestResourceNames()
            .Where(name => name.Contains(".Data.Migrations.")
                           && name.EndsWith(".sql"))
            .OrderBy(name => name, StringComparer.Ordinal)
            .ToArray();

        foreach (var migrationName in migrations)
        {
            cancellationToken.ThrowIfCancellationRequested();

            await using var transaction =
                await connection.BeginTransactionAsync(cancellationToken);

            // Не допускаем одновременного применения миграций.
            await using (var migrationLock = new NpgsqlCommand(
                "SELECT pg_advisory_xact_lock(73194201);",
                connection,
                transaction))
            {
                await migrationLock.ExecuteNonQueryAsync(cancellationToken);
            }

            await using var check = new NpgsqlCommand(
                """
                SELECT EXISTS (
                    SELECT 1
                    FROM admin_security.schema_migrations
                    WHERE name = @name
                );
                """,
                connection,
                transaction);

            check.Parameters.AddWithValue("name", migrationName);

            var alreadyApplied =
                (bool)(await check.ExecuteScalarAsync(cancellationToken))!;

            if (alreadyApplied)
            {
                await transaction.CommitAsync(cancellationToken);
                continue;
            }

            await using var stream =
                assembly.GetManifestResourceStream(migrationName)
                ?? throw new InvalidOperationException(
                    $"Migration resource not found: {migrationName}");

            using var reader = new StreamReader(stream);
            var sql = await reader.ReadToEndAsync(cancellationToken);

            await using (var command = new NpgsqlCommand(
                sql,
                connection,
                transaction))
            {
                await command.ExecuteNonQueryAsync(cancellationToken);
            }

            await using (var record = new NpgsqlCommand(
                """
                INSERT INTO admin_security.schema_migrations (name)
                VALUES (@name);
                """,
                connection,
                transaction))
            {
                record.Parameters.AddWithValue("name", migrationName);
                await record.ExecuteNonQueryAsync(cancellationToken);
            }

            await transaction.CommitAsync(cancellationToken);

            logger.LogInformation(
                "Applied database migration {MigrationName}",
                migrationName);
        }
    }
}
