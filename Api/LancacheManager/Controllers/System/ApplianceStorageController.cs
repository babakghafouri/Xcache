using System.Net.Sockets;
using System.Text;
using System.Text.Json;
using System.Text.RegularExpressions;
using Microsoft.AspNetCore.Authorization;
using Microsoft.AspNetCore.Mvc;

namespace LancacheManager.Controllers;

/// <summary>
/// Authenticated LAN appliance storage API. The browser never receives privileged host access:
/// every request is brokered through the root-owned, fixed-operation Unix socket agent.
/// </summary>
[ApiController]
[Route("api/appliance/storage")]
[Authorize(Policy = "AccountHolder")]
public sealed class ApplianceStorageController : ControllerBase
{
    private const string DefaultSocketPath = "/run/xcache-appliance/storage.sock";
    private const int MaxResponseBytes = 1_048_576;
    private static readonly Regex _filesystemUuid = new("^[A-Fa-f0-9-]{8,64}$", RegexOptions.Compiled | RegexOptions.CultureInvariant);
    private readonly ILogger<ApplianceStorageController> _logger;
    private readonly string _socketPath;

    public ApplianceStorageController(ILogger<ApplianceStorageController> logger, IConfiguration configuration)
    {
        _logger = logger;
        _socketPath = configuration["XCACHE_STORAGE_SOCKET_PATH"] ?? DefaultSocketPath;
    }

    /// <summary>Returns a read-only inventory of host block devices.</summary>
    [HttpGet("disks")]
    [ProducesResponseType(typeof(JsonElement), StatusCodes.Status200OK)]
    [ProducesResponseType(StatusCodes.Status503ServiceUnavailable)]
    public async Task<IActionResult> GetDisksAsync(CancellationToken cancellationToken)
    {
        var result = await SendToAgentAsync(new { action = "inventory" }, cancellationToken);
        return result.Ok ? Ok(result.Data) : StatusCode(StatusCodes.Status503ServiceUnavailable, new { error = result.Error });
    }

    /// <summary>Mounts one explicitly selected existing XFS/ext4 partition without formatting it.</summary>
    [HttpPost("mount")]
    [ProducesResponseType(typeof(JsonElement), StatusCodes.Status200OK)]
    public Task<IActionResult> MountAsync([FromBody] StorageVolumeRequest request, CancellationToken cancellationToken) =>
        ChangeMountStateAsync("mount", request, cancellationToken);

    /// <summary>Unmounts a managed cache partition only when the host helper confirms it is unused.</summary>
    [HttpPost("unmount")]
    [ProducesResponseType(typeof(JsonElement), StatusCodes.Status200OK)]
    public Task<IActionResult> UnmountAsync([FromBody] StorageVolumeRequest request, CancellationToken cancellationToken) =>
        ChangeMountStateAsync("unmount", request, cancellationToken);

    private async Task<IActionResult> ChangeMountStateAsync(string action, StorageVolumeRequest request, CancellationToken cancellationToken)
    {
        if (request is null ||
            string.IsNullOrWhiteSpace(request.Uuid) ||
            !_filesystemUuid.IsMatch(request.Uuid.Trim()) ||
            string.IsNullOrWhiteSpace(request.ExpectedId) ||
            !request.ExpectedId.StartsWith("/dev/disk/by-id/", StringComparison.Ordinal) ||
            request.ExpectedId.Length > 512 ||
            request.ExpectedId.Contains("..", StringComparison.Ordinal))
        {
            return BadRequest(new { error = "A valid filesystem UUID and /dev/disk/by-id device identity are required." });
        }

        var result = await SendToAgentAsync(new
        {
            action,
            uuid = request.Uuid.Trim(),
            expectedId = request.ExpectedId
        }, cancellationToken);

        var actor = User.Identity?.Name ?? User.FindFirst("sub")?.Value ?? "authenticated-account-holder";
        if (result.Ok)
        {
            _logger.LogWarning("Appliance storage action {Action} succeeded for UUID {Uuid}, device {DeviceId}, actor {Actor}",
                action, request.Uuid, request.ExpectedId, actor);
            return Ok(result.Data);
        }

        _logger.LogWarning("Appliance storage action {Action} failed for UUID {Uuid}, device {DeviceId}, actor {Actor}: {Reason}",
            action, request.Uuid, request.ExpectedId, actor, result.Error);
        return Conflict(new { error = result.Error ?? "Storage operation was rejected by the host agent." });
    }

    private async Task<AgentResponse> SendToAgentAsync(object payload, CancellationToken cancellationToken)
    {
        try
        {
            using var socket = new Socket(AddressFamily.Unix, SocketType.Stream, ProtocolType.Unspecified);
            using var timeout = CancellationTokenSource.CreateLinkedTokenSource(cancellationToken);
            timeout.CancelAfter(TimeSpan.FromSeconds(125));
            await socket.ConnectAsync(new UnixDomainSocketEndPoint(_socketPath), timeout.Token);

            await using var stream = new NetworkStream(socket, ownsSocket: false);
            var requestBytes = Encoding.UTF8.GetBytes(JsonSerializer.Serialize(payload) + "\n");
            await stream.WriteAsync(requestBytes, timeout.Token);
            await stream.FlushAsync(timeout.Token);

            using var response = new MemoryStream();
            var buffer = new byte[4096];
            while (response.Length <= MaxResponseBytes)
            {
                var count = await stream.ReadAsync(buffer, timeout.Token);
                if (count == 0) break;
                var newline = Array.IndexOf(buffer, (byte)'\n', 0, count);
                response.Write(buffer, 0, newline >= 0 ? newline : count);
                if (newline >= 0) break;
            }

            if (response.Length == 0 || response.Length > MaxResponseBytes)
                return AgentResponse.Failure("Host storage agent returned an empty or oversized response.");

            using var document = JsonDocument.Parse(response.ToArray());
            var root = document.RootElement;
            var ok = root.TryGetProperty("ok", out var okValue) && okValue.ValueKind == JsonValueKind.True;
            if (!ok)
            {
                var error = root.TryGetProperty("error", out var errorValue) ? errorValue.GetString() : null;
                return AgentResponse.Failure(error ?? "Host storage agent rejected the request.");
            }

            var data = root.TryGetProperty("data", out var dataValue) ? dataValue.Clone() : JsonDocument.Parse("{}").RootElement.Clone();
            return AgentResponse.Success(data);
        }
        catch (OperationCanceledException) when (!cancellationToken.IsCancellationRequested)
        {
            _logger.LogError("Timed out communicating with the XCache host storage agent at {SocketPath}", _socketPath);
            return AgentResponse.Failure("Host storage agent timed out.");
        }
        catch (Exception exception) when (exception is SocketException or IOException or JsonException or UnauthorizedAccessException)
        {
            _logger.LogError(exception, "Could not communicate with the XCache host storage agent at {SocketPath}", _socketPath);
            return AgentResponse.Failure("Host storage agent is unavailable. Check appliance services and socket permissions.");
        }
    }

    public sealed class StorageVolumeRequest
    {
        public string Uuid { get; init; } = string.Empty;
        public string ExpectedId { get; init; } = string.Empty;
    }

    private sealed record AgentResponse(bool Ok, JsonElement Data, string? Error)
    {
        public static AgentResponse Success(JsonElement data) => new(true, data, null);
        public static AgentResponse Failure(string error) => new(false, default, error);
    }
}
