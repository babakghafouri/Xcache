using LancacheManager.Core.Services;
using Microsoft.Extensions.Configuration;
using Microsoft.Extensions.Logging.Abstractions;

namespace LancacheManager.Tests;

/// <summary>
/// The live log monitor lists each datasource's log files at its start and on every run of its schedule. On a
/// stalled log mount each run must end, so the monitor does not show running for as long as the mount stays
/// stalled.
/// </summary>
public sealed class StalledLogMountLiveMonitorTests
{
    private static readonly TimeSpan AnswerWindow = TimeSpan.FromSeconds(15);

    private static readonly (string What, Func<MonitorRuns, CancellationToken, Task> Run)[] Runs =
    [
        ("the monitor's start", (monitor, token) => monitor.RunStartupAsync(token)),
        ("a run of the monitor's schedule", (monitor, token) => monitor.RunAsync(token))
    ];

    [Fact]
    public async Task EveryMonitorRunOnAStalledLogMountEndsAsync()
    {
        var problems = new List<string>();
        foreach (var (what, send) in Runs)
        {
            using var fixture = new LogsControllerRustFileOperationsTests.ControllerFixture();
            fixture.State.SetSetupCompleted(true);
            var monitor = new MonitorRuns(fixture);
            using var mountAnswers = new ManualResetEventSlim();
            using var stopping = new CancellationTokenSource();
            var stalledListing = StalledLogMountRouteTests.HoldRefreshLock(
                fixture.Datasources.GetDatasource("alpha")!,
                mountAnswers);
            var run = Task.Run(() => send(monitor, stopping.Token));
            try
            {
                if (await Task.WhenAny(run, Task.Delay(AnswerWindow)) != run)
                {
                    problems.Add($"{what} was still waiting on the stalled log mount 15 s after it began, so the monitor"
                        + " shows running for as long as the mount stays stalled");
                }
            }
            finally
            {
                mountAnswers.Set();
                stalledListing.Join();

                // Do not dispose the fixture while a monitor continuation can still touch its
                // temporary state directory. Cancellation is observed by the mount wait.
                stopping.Cancel();
                try
                {
                    await run.WaitAsync(TimeSpan.FromSeconds(30));
                }
                catch (LancacheManager.Middleware.ServiceUnavailableException ex)
                {
                    if (ex.StageKey != "errors.logs.mountNotAnswering")
                    {
                        problems.Add($"{what} ended with an unexpected service error: {ex.StageKey ?? ex.Message}");
                    }
                    // Startup surfaces the bounded mount failure; the scheduled run logs and ends it.
                }
                catch (OperationCanceledException)
                {
                    // Expected when cancellation releases a monitor blocked on the mount.
                }
                catch (TimeoutException)
                {
                    problems.Add($"{what} did not stop after the stalled mount was released");
                }
            }
        }

        Assert.True(problems.Count == 0, string.Join("\n", problems));
    }

    /// <summary>Runs the monitor's start and one tick of its schedule, the way the host does.</summary>
    private sealed class MonitorRuns(LogsControllerRustFileOperationsTests.ControllerFixture fixture)
        : LiveLogMonitorService(
            NullLogger<LiveLogMonitorService>.Instance,
            new ConfigurationBuilder().Build(),
            fixture.Processor,
            fixture.State,
            fixture.Datasources,
            fixture.Checker,
            fixture.RustHelper,
            fixture.RepairOwner)
    {
        public Task RunAsync(CancellationToken cancellationToken) => ExecuteWorkAsync(cancellationToken);

        public Task RunStartupAsync(CancellationToken cancellationToken) => OnStartupAsync(cancellationToken);
    }
}
