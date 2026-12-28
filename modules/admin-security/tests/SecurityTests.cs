using AdminSecurity.Security;
using Xunit;

public class SecurityTests
{
    [Fact]
    public void PasswordHash_VerifiesCorrectPassword()
    {
        const string password = "StrongPassword123!";

        var hash = PasswordSecurity.Hash(password);

        Assert.NotEqual(password, hash);
        Assert.True(PasswordSecurity.Verify(password, hash));
    }

    [Fact]
    public void PasswordHash_RejectsWrongPassword()
    {
        var hash = PasswordSecurity.Hash("StrongPassword123!");

        Assert.False(PasswordSecurity.Verify("WrongPassword123!", hash));
    }

    [Fact]
    public void PasswordHash_UsesUniqueSalt()
    {
        const string password = "StrongPassword123!";

        var first = PasswordSecurity.Hash(password);
        var second = PasswordSecurity.Hash(password);

        Assert.NotEqual(first, second);
        Assert.True(PasswordSecurity.Verify(password, first));
        Assert.True(PasswordSecurity.Verify(password, second));
    }

    [Fact]
    public void SessionToken_IsRandomAndHashIsStable()
    {
        var first = SessionTokenSecurity.CreateToken();
        var second = SessionTokenSecurity.CreateToken();

        Assert.NotEqual(first, second);
        Assert.Equal(
            SessionTokenSecurity.HashToken(first),
            SessionTokenSecurity.HashToken(first));
        Assert.NotEqual(
            SessionTokenSecurity.HashToken(first),
            SessionTokenSecurity.HashToken(second));
    }
}
