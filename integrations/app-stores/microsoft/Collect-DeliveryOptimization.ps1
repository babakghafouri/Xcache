# Read-only Microsoft Delivery Optimization telemetry collector.
# No policy, cache, or Windows Update settings are changed.
[CmdletBinding()]
param(
    [string]$ApiBase = $env:XCACHE_API_BASE,
    [string]$AgentId = $(if ($env:XCACHE_AGENT_ID) { $env:XCACHE_AGENT_ID } else { "windows-do-client" }),
    [switch]$Upload,
    [string]$Output = ".\xcache-microsoft-do.json"
)

$ErrorActionPreference = "Stop"
if (-not (Get-Command Get-DeliveryOptimizationPerfSnapThisMonth -ErrorAction SilentlyContinue)) {
    throw "Delivery Optimization PowerShell cmdlets are unavailable on this Windows host."
}

$snapshot = Get-DeliveryOptimizationPerfSnapThisMonth
$metrics = @{}
$mapping = @{
    DownloadLanBytes = "download_lan_bytes"
    DownloadHttpBytes = "download_http_bytes"
    DownloadInternetBytes = "download_internet_bytes"
    UploadLanBytes = "upload_lan_bytes"
    CacheSizeBytes = "cache_size_bytes"
    Files = "files_in_cache"
}
foreach ($sourceName in $mapping.Keys) {
    $property = $snapshot.PSObject.Properties[$sourceName]
    if ($null -ne $property -and $null -ne $property.Value) {
        $number = 0L
        if ([Int64]::TryParse([string]$property.Value, [ref]$number) -and $number -ge 0) {
            $metrics[$mapping[$sourceName]] = $number
        }
    }
}

$report = [ordered]@{
    provider_id = "microsoft-store"
    agent_id = $AgentId
    observed_at = [DateTime]::UtcNow.ToString("o")
    collector = "DeliveryOptimization-read-only"
    metrics = $metrics
    raw_snapshot = $snapshot
    payload_cache_enabled_in_xcache = $false
    note = "Delivery Optimization counters are device-wide Windows metrics and may include Windows Update and other DO-managed content; they are not Microsoft Store-specific and do not prove XCache LANCache served a Store payload."
}
$json = $report | ConvertTo-Json -Depth 8
$json | Set-Content -Path $Output -Encoding UTF8
Write-Output $json

if ($Upload) {
    if (-not $ApiBase.StartsWith("https://", [StringComparison]::OrdinalIgnoreCase)) {
        throw "ApiBase must use HTTPS."
    }
    if ([string]::IsNullOrWhiteSpace($env:XCACHE_API_TOKEN)) {
        throw "XCACHE_API_TOKEN is required."
    }
    if ($metrics.Count -eq 0) {
        throw "No supported numeric Delivery Optimization counters were found; local evidence was preserved and upload skipped."
    }
    $payload = @{
        provider_id = $report.provider_id
        agent_id = $report.agent_id
        observed_at = $report.observed_at
        metrics = $metrics
    } | ConvertTo-Json -Depth 5
    Invoke-RestMethod -Method Post -Uri ($ApiBase.TrimEnd("/") + "/api/v1/integrations/app-stores/telemetry") -Headers @{ Authorization = "Bearer $env:XCACHE_API_TOKEN" } -ContentType "application/json" -Body $payload
}
