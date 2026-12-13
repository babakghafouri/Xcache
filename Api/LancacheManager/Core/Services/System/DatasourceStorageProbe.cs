using System.IO;

namespace LancacheManager.Core.Services;

/// <summary>One mounted filesystem's capacity as visible to the manager process.</summary>
public sealed record DatasourceStorageDriveSnapshot(string MountPath, long TotalBytes, long AvailableBytes);

/// <summary>Capacity of the filesystem currently containing a datasource cache root.</summary>
public sealed record DatasourceStorageCapacity(long TotalBytes, long AvailableBytes, long UsedBytes, double UsagePercent);

/// <summary>
/// Reads filesystem capacity without treating a configured cache quota as physical disk capacity.
/// The longest matching mount path wins, which matters when a cache directory is a separate bind
/// mount or volume below the container's root filesystem. Values describe the filesystem visible
/// inside this process/container; they do not prove the health of a remote host behind a network mount.
/// </summary>
public static class DatasourceStorageProbe
{
    public static IReadOnlyList<DatasourceStorageDriveSnapshot> ReadAvailableDrives()
    {
        try
        {
            return DriveInfo.GetDrives()
                .Select(TryReadDrive)
                .Where(snapshot => snapshot is not null)
                .Cast<DatasourceStorageDriveSnapshot>()
                .ToArray();
        }
        catch (Exception ex) when (IsExpectedStorageException(ex))
        {
            return Array.Empty<DatasourceStorageDriveSnapshot>();
        }
    }

    /// <summary>Resolves the most-specific containing mount using an injectable snapshot list.</summary>
    public static DatasourceStorageCapacity? Resolve(string? datasourcePath, IEnumerable<DatasourceStorageDriveSnapshot> drives)
    {
        if (string.IsNullOrWhiteSpace(datasourcePath)) return null;

        string fullPath;
        try { fullPath = NormalizePath(datasourcePath); }
        catch (Exception ex) when (IsExpectedStorageException(ex)) { return null; }

        var comparison = OperatingSystem.IsWindows() ? StringComparison.OrdinalIgnoreCase : StringComparison.Ordinal;
        DatasourceStorageDriveSnapshot? selected = null;
        var selectedMountLength = -1;

        foreach (var drive in drives)
        {
            if (drive.TotalBytes <= 0) continue;
            string mountPath;
            try { mountPath = NormalizePath(drive.MountPath); }
            catch (Exception ex) when (IsExpectedStorageException(ex)) { continue; }

            if (!IsWithinMount(fullPath, mountPath, comparison) || mountPath.Length <= selectedMountLength) continue;
            selected = drive;
            selectedMountLength = mountPath.Length;
        }

        if (selected is null) return null;
        var available = Math.Clamp(selected.AvailableBytes, 0, selected.TotalBytes);
        var used = selected.TotalBytes - available;
        return new DatasourceStorageCapacity(selected.TotalBytes, available, used, Math.Round(100d * used / selected.TotalBytes, 1));
    }

    private static DatasourceStorageDriveSnapshot? TryReadDrive(DriveInfo drive)
    {
        try
        {
            if (!drive.IsReady) return null;
            return new DatasourceStorageDriveSnapshot(drive.Name, drive.TotalSize, drive.AvailableFreeSpace);
        }
        catch (Exception ex) when (IsExpectedStorageException(ex)) { return null; }
    }

    private static string NormalizePath(string path) => Path.TrimEndingDirectorySeparator(Path.GetFullPath(path));

    private static bool IsWithinMount(string path, string mountPath, StringComparison comparison)
    {
        if (string.Equals(path, mountPath, comparison)) return true;
        var prefix = Path.EndsInDirectorySeparator(mountPath) ? mountPath : mountPath + Path.DirectorySeparatorChar;
        return path.StartsWith(prefix, comparison);
    }

    private static bool IsExpectedStorageException(Exception exception) =>
        exception is IOException or UnauthorizedAccessException or ArgumentException or NotSupportedException or System.Security.SecurityException;
}
