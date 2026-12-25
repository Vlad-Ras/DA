using Npgsql;

public sealed class DatabaseHealthCheck(
    NpgsqlDataSource dataSource,
    ILogger<DatabaseHealthCheck> logger)
{
    public async Task<bool> IsReadyAsync(
        CancellationToken cancellationToken = default)
    {
        try
        {
            await using var connection =
                await dataSource.OpenConnectionAsync(cancellationToken);

            await using var command =
                new NpgsqlCommand("SELECT 1", connection);

            var result = await command.ExecuteScalarAsync(cancellationToken);

            return result is int value && value == 1;
        }
        catch (OperationCanceledException) when (cancellationToken.IsCancellationRequested)
        {
            throw;
        }
        catch (Exception exception)
        {
            logger.LogWarning(exception, "Database health check failed.");
            return false;
        }
    }
}
