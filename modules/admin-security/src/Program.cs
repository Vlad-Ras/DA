using Npgsql;

var isHealthCommand = args.Length == 1 && args[0] == "health";
var isMigrateCommand =
    args.Length == 2 && args[0] == "migrate" && args[1] == "apply";

if (args.Length > 0 && !isHealthCommand && !isMigrateCommand)
{
    throw new ArgumentException(
        "Supported commands: health, migrate apply.");
}

var builder = WebApplication.CreateBuilder(
    isHealthCommand || isMigrateCommand
        ? Array.Empty<string>()
        : args);

builder.Services.AddEndpointsApiExplorer();
builder.Services.AddHttpClient();
builder.Services.AddSwaggerGen();

var isDevelopment = builder.Environment.IsDevelopment();

string GetDatabaseSetting(string name, string? developmentDefault = null)
{
    var value = builder.Configuration[name];

    if (!string.IsNullOrWhiteSpace(value))
        return value;

    if (isDevelopment && developmentDefault is not null)
        return developmentDefault;

    throw new InvalidOperationException(
        $"Required database setting '{name}' is missing.");
}

var portValue = GetDatabaseSetting("DA_DB_PORT", "5432");

if (!int.TryParse(portValue, out var port) || port is < 1 or > 65535)
{
    throw new InvalidOperationException("DA_DB_PORT must be a valid port.");
}

var connectionString = new NpgsqlConnectionStringBuilder
{
    Host = GetDatabaseSetting("DA_DB_HOST", "localhost"),
    Port = port,
    Database = GetDatabaseSetting("DA_DB_NAME", "da"),
    Username = GetDatabaseSetting("DA_DB_USER", "da"),
    Password = GetDatabaseSetting("DA_DB_PASSWORD"),
    SearchPath = GetDatabaseSetting("DA_DB_SCHEMA", "da_admin"),
    Timeout = 3,
    CommandTimeout = 3
}.ConnectionString;

var dataSource = NpgsqlDataSource.Create(connectionString);

builder.Services.AddSingleton(dataSource);
builder.Services.AddSingleton<DatabaseHealthCheck>();
builder.Services.AddSingleton<MigrationRunner>();

var app = builder.Build();

app.Use(async (context, next) =>
{
    var path = context.Request.Path;
    if (path.StartsWithSegments("/api/v1/auth") ||
        path.StartsWithSegments("/internal/v1"))
    {
        context.Response.Headers.CacheControl = "no-store";
        context.Response.Headers.Pragma = "no-cache";
    }
    await next();
});

app.MapIdentityEndpoints();
app.MapAccountLifecycleEndpoints();
app.MapInternalSecurityEndpoints();
app.MapUserEndpoints();
app.MapRoleEndpoints();
app.MapAuditEndpoints();
app.MapMailSettingsEndpoints();
app.MapBackupEndpoints();

if (isHealthCommand)
{
    var healthCheck =
        app.Services.GetRequiredService<DatabaseHealthCheck>();

    var isReady = await healthCheck.IsReadyAsync();

    return isReady ? 0 : 1;
}

if (isMigrateCommand)
{
    var migrationRunner =
        app.Services.GetRequiredService<MigrationRunner>();

    await migrationRunner.ApplyAsync();

    return 0;
}

if (app.Environment.IsDevelopment())
{
    app.UseSwagger();
    app.UseSwaggerUI();
}

app.MapGet("/health", async (
    DatabaseHealthCheck databaseHealthCheck,
    CancellationToken cancellationToken) =>
{
    var isReady = await databaseHealthCheck.IsReadyAsync(cancellationToken);

    if (!isReady)
    {
        return Results.Json(
            new { status = "unavailable" },
            statusCode: StatusCodes.Status503ServiceUnavailable);
    }

    return Results.Ok(new { status = "ok" });
});

await app.RunAsync();

return 0;
