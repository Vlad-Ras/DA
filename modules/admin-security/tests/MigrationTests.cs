using System.Text.RegularExpressions;
using Xunit;

public class MigrationTests
{
    [Fact]
    public void InitialMigration_ContainsAllContractPermissions()
    {
        var assembly = typeof(MigrationRunner).Assembly;

        var resourceName = assembly
            .GetManifestResourceNames()
            .Single(name => name.EndsWith(
                ".Data.Migrations.001_initial.sql",
                StringComparison.Ordinal));

        using var stream = assembly.GetManifestResourceStream(resourceName)!;
        using var reader = new StreamReader(stream);

        var sql = reader.ReadToEnd();

        var actual = Regex.Matches(
                sql,
                @"^\s*\('([^']+)'\)",
                RegexOptions.Multiline)
            .Select(match => match.Groups[1].Value)
            .OrderBy(code => code)
            .ToArray();

        var expected = new[]
        {
            "orders.read",
            "orders.write",
            "orders.archive",
            "workflows.read",
            "workflows.write",
            "comments.read",
            "comments.write",
            "orders.history.read",
            "orders.participants.manage",
            "orders.internal.read",
            "orders.stages.manage",
            "files.read",
            "files.upload",
            "files.manage",
            "intake.read",
            "intake.manage",
            "users.read",
            "users.manage",
            "roles.read",
            "roles.manage",
            "audit.read",
            "mail.manage",
            "backups.read",
            "backups.manage"
        }.OrderBy(code => code).ToArray();

        Assert.Equal(expected, actual);
    }

    [Fact]
    public void InitialMigration_IsSafeToApplyMoreThanOnce()
    {
        var assembly = typeof(MigrationRunner).Assembly;

        var resourceName = assembly
            .GetManifestResourceNames()
            .Single(name => name.EndsWith(
                ".Data.Migrations.001_initial.sql",
                StringComparison.Ordinal));

        using var stream = assembly.GetManifestResourceStream(resourceName)!;
        using var reader = new StreamReader(stream);

        var sql = reader.ReadToEnd();

        Assert.DoesNotContain("CREATE SCHEMA IF NOT EXISTS", sql);
        Assert.Contains("CREATE TABLE IF NOT EXISTS", sql);
        Assert.Contains("ON CONFLICT (code) DO NOTHING", sql);
    }
}
