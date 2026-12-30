using Xunit;

public sealed class LoginRateLimiterTests
{
    private sealed class ManualTime : TimeProvider
    {
        public long Ticks { get; set; }
        public override long TimestampFrequency => TimeSpan.TicksPerSecond;
        public override long GetTimestamp() => Ticks;
        public void Advance(TimeSpan span) => Ticks += span.Ticks;
    }

    [Fact]
    public void NormalizedLoginCannotExceedCap_AndWindowExpires()
    {
        var time = new ManualTime();
        var limiter = new LoginRateLimiter(time);
        for (var i = 0; i < LoginRateLimiter.LoginLimit; i++)
            Assert.Equal(0, limiter.Admit(i % 2 == 0 ? " QA " : "qa"));
        Assert.Equal(60, limiter.Admit("Qa"));
        Assert.Equal(0, limiter.Admit("another"));
        time.Advance(TimeSpan.FromSeconds(59.5));
        Assert.Equal(1, limiter.Admit("QA"));
        time.Advance(TimeSpan.FromSeconds(0.5));
        Assert.Equal(0, limiter.Admit("qa"));
    }

    [Fact]
    public void DistinctLoginsCannotBypassGlobalCap_AndExpiredKeysReleaseBudget()
    {
        var time = new ManualTime();
        var limiter = new LoginRateLimiter(time);
        for (var i = 0; i < LoginRateLimiter.GlobalLimit; i++)
            Assert.Equal(0, limiter.Admit($"account-{i}"));
        Assert.Equal(60, limiter.Admit("new-account"));
        time.Advance(TimeSpan.FromMinutes(1));
        Assert.Equal(0, limiter.Admit("new-account"));
    }

    [Fact]
    public void ConcurrentLoginAttemptsAreAtomicallyLimited()
    {
        var time = new ManualTime();
        var limiter = new LoginRateLimiter(time);
        var results = new System.Collections.Concurrent.ConcurrentBag<int>();
        Parallel.For(0, 40, _ => results.Add(limiter.Admit("qa")));
        Assert.Equal(LoginRateLimiter.LoginLimit, results.Count(value => value == 0));
        Assert.Equal(40 - LoginRateLimiter.LoginLimit, results.Count(value => value > 0));
    }
}
