using System.Security.Cryptography;
using System.Text;

public sealed class LoginRateLimiter(TimeProvider time)
{
    private static readonly TimeSpan Window = TimeSpan.FromMinutes(1);
    public const int GlobalLimit = 60;
    public const int LoginLimit = 5;

    private readonly object gate = new();
    private readonly Queue<long> admitted = new();
    private readonly Dictionary<string, Queue<long>> perLogin = new(StringComparer.Ordinal);

    // Nonzero is Retry-After seconds. No raw login or untrusted network identity
    // retained; the global cap bounds the number of active keys and password work.
    public int Admit(string? login)
    {
        var trimmed = login?.Trim();
        var key = trimmed is { Length: > 0 and <= 128 }
            ? Convert.ToHexString(SHA256.HashData(Encoding.UTF8.GetBytes(trimmed.ToUpperInvariant())))
            : "invalid";
        lock (gate)
        {
            var now = time.GetTimestamp();
            Expire(admitted, now);
            foreach (var oldKey in perLogin.Keys.ToArray())
            {
                Expire(perLogin[oldKey], now);
                if (perLogin[oldKey].Count == 0) perLogin.Remove(oldKey);
            }
            perLogin.TryGetValue(key, out var queue);
            int retry = 0;
            if (admitted.Count >= GlobalLimit)
                retry = Wait(admitted.Peek(), now);
            if (queue?.Count >= LoginLimit)
                retry = Math.Max(retry, Wait(queue.Peek(), now));
            if (retry > 0) return retry;

            if (queue is null)
                perLogin[key] = queue = new Queue<long>();
            queue.Enqueue(now);
            admitted.Enqueue(now);
            return 0;
        }
    }

    private void Expire(Queue<long> queue, long now)
    {
        while (queue.TryPeek(out var first) && time.GetElapsedTime(first, now) >= Window)
            queue.Dequeue();
    }

    private int Wait(long first, long now) =>
        Math.Max(1, (int)Math.Ceiling((Window - time.GetElapsedTime(first, now)).TotalSeconds));
}
