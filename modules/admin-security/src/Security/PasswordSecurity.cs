using System.Security.Cryptography;

namespace AdminSecurity.Security;

public static class PasswordSecurity
{
    private const int Iterations = 600_000;
    private const int SaltSize = 16;
    private const int HashSize = 32;

    public static string Hash(string password)
    {
        ArgumentException.ThrowIfNullOrEmpty(password);

        var salt = RandomNumberGenerator.GetBytes(SaltSize);
        var hash = Rfc2898DeriveBytes.Pbkdf2(
            password,
            salt,
            Iterations,
            HashAlgorithmName.SHA256,
            HashSize);

        return $"pbkdf2-sha256${Iterations}${Convert.ToBase64String(salt)}${Convert.ToBase64String(hash)}";
    }

    public static bool Verify(string password, string storedHash)
    {
        if (string.IsNullOrEmpty(password) ||
            string.IsNullOrEmpty(storedHash))
            return false;

        try
        {
            var parts = storedHash.Split('$');

            if (parts.Length != 4 ||
                parts[0] != "pbkdf2-sha256" ||
                !int.TryParse(parts[1], out var iterations) ||
                iterations < 100_000 ||
                iterations > 2_000_000)
                return false;

            var salt = Convert.FromBase64String(parts[2]);
            var expectedHash = Convert.FromBase64String(parts[3]);

            if (salt.Length != SaltSize || expectedHash.Length != HashSize)
                return false;

            var actualHash = Rfc2898DeriveBytes.Pbkdf2(
                password,
                salt,
                iterations,
                HashAlgorithmName.SHA256,
                HashSize);

            return CryptographicOperations.FixedTimeEquals(
                actualHash,
                expectedHash);
        }
        catch (FormatException)
        {
            return false;
        }
    }
}

public static class SessionTokenSecurity
{
    public static string CreateToken()
    {
        return Convert.ToBase64String(
                RandomNumberGenerator.GetBytes(32))
            .TrimEnd('=')
            .Replace('+', '-')
            .Replace('/', '_');
    }

    public static byte[] HashToken(string token)
    {
        ArgumentException.ThrowIfNullOrEmpty(token);

        return SHA256.HashData(
            System.Text.Encoding.UTF8.GetBytes(token));
    }
}
