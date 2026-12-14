using System.IO;
using System.Runtime.InteropServices;

namespace LancacheManager.Core.Services;

/// <summary>One mounted filesystem's capacity as visible to the manager process.</summary>
public sealed record DatasourceStorageDriveSnapshot(string MountPath, long TotalBytes, long AvailableBytes);

/// <summary>Capacity of the filesystem currently containing a datasource cache root.</summary>
public sealed record DatasourceStorageCapacity(long TotalBytes, long AvailableBytes, long UsedBytes, double UsagePercent);

/// <summary>
/// Read-only health observations for the filesystem containing a datasource cache root.
/// Inode and mount metadata are available on Linux; unsupported platforms report that explicitly.
/// </summary>
public sealed record DatasourceStorageHealth(
    string Status,
    string? MountPath,
    bool? IsMountPoint,
    bool? IsReadOnly,
    ulong? TotalInodes,
    ulong? AvailableInodes,
    double? InodeUsagePercent);

/// <summary>
/// Reads filesystem capacity without treating a configured cache quota as physical disk capacity.
/// The longest matching mount path wins, which matters when a cache directory is a separate bind
/// mount or volume below the container's root filesystem. Values describe the filesystem visible
/// inside this process/container; they do not prove the health of a remote host behind a network mount.
/// </summary>
public static class DatasourceStorageProbe
{
    private const ulong LinuxReadOnlyFlag = 1;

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

    /// <summary>
    /// Reads the health of one datasource path without writing to it. Callers should bound this
    /// operation because statvfs and attribute reads can block on an unhealthy network filesystem.
    /// </summary>
    public static DatasourceStorageHealth ReadHealth(string? datasourcePath, double? storageUsagePercent = null)
    {
        if (string.IsNullOrWhiteSpace(datasourcePath)) return Empty("unknown");

        string fullPath;
        try
        {
            fullPath = NormalizePath(datasourcePath);
            var attributes = File.GetAttributes(fullPath);
            if ((attributes & FileAttributes.Directory) == 0) return Empty("invalidPath");
        }
        catch (FileNotFoundException)
        {
            return Empty("missing");
        }
        catch (DirectoryNotFoundException)
        {
            return Empty("missing");
        }
        catch (UnauthorizedAccessException)
        {
            return Empty("permissionDenied");
        }
        catch (System.Security.SecurityException)
        {
            return Empty("permissionDenied");
        }
        catch (IOException ex)
        {
            return Empty(MapErrno(ex.HResult & 0xFFFF));
        }
        catch (Exception ex) when (ex is ArgumentException or NotSupportedException or System.Security.SecurityException)
        {
            return Empty("unknown");
        }

        if (!OperatingSystem.IsLinux()) return Empty("unsupported");

        LinuxStatVfs stat;
        try
        {
            if (StatVfs(fullPath, out stat) != 0)
                return Empty(MapErrno(Marshal.GetLastPInvokeError()));
        }
        catch (DllNotFoundException)
        {
            return Empty("unsupported");
        }
        catch (EntryPointNotFoundException)
        {
            return Empty("unsupported");
        }

        var mount = FindContainingMount(fullPath);
        var totalInodes = stat.Files > 0 ? stat.Files : (ulong?)null;
        var availableInodes = stat.Files > 0
            ? Math.Min(stat.FilesAvailable, stat.Files)
            : (ulong?)null;
        double? inodeUsagePercent = stat.Files > 0
            ? Math.Round(100d * (stat.Files - Math.Min(stat.FilesFree, stat.Files)) / stat.Files, 1)
            : null;
        var isReadOnly = (stat.Flags & LinuxReadOnlyFlag) != 0 || mount?.IsReadOnly == true;
        var status = GetHealthStatus(storageUsagePercent, inodeUsagePercent, availableInodes, isReadOnly);

        return new DatasourceStorageHealth(
            status,
            mount?.MountPath,
            mount is null ? null : string.Equals(fullPath, mount.MountPath, StringComparison.Ordinal),
            isReadOnly,
            totalInodes,
            availableInodes,
            inodeUsagePercent);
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

    internal static string GetHealthStatus(
        double? diskUsagePercent,
        double? inodeUsagePercent,
        ulong? availableInodes,
        bool isReadOnly)
    {
        if (isReadOnly) return "readOnly";

        var diskUsage = ValidPercent(diskUsagePercent);
        var inodeUsage = ValidPercent(inodeUsagePercent);
        if (availableInodes == 0 || diskUsage >= 90 || inodeUsage >= 90) return "critical";
        if (diskUsage >= 80 || inodeUsage >= 80) return "warning";
        return diskUsage >= 0 || inodeUsage >= 0 ? "healthy" : "unknown";
    }

    internal static string MapErrno(int errorCode) => errorCode switch
    {
        1 or 13 => "permissionDenied", // EPERM / EACCES
        2 or 20 => "missing", // ENOENT / ENOTDIR
        30 => "readOnly", // EROFS
        5 or 107 or 110 or 112 or 113 or 116 or 121 => "stale", // I/O or remote mount failures
        _ => "unknown"
    };

    private static double ValidPercent(double? value) =>
        value.HasValue && double.IsFinite(value.Value) ? Math.Clamp(value.Value, 0, 100) : -1;

    private static DatasourceStorageHealth Empty(string status) =>
        new(status, null, null, null, null, null, null);

    private static LinuxMountSnapshot? FindContainingMount(string fullPath)
    {
        try
        {
            LinuxMountSnapshot? selected = null;
            foreach (var line in File.ReadLines("/proc/self/mountinfo"))
            {
                var separator = line.IndexOf(" - ", StringComparison.Ordinal);
                if (separator < 0) continue;
                var fields = line[..separator].Split(' ', StringSplitOptions.RemoveEmptyEntries);
                if (fields.Length < 6) continue;

                var mountPath = DecodeMountPath(fields[4]);
                if (!IsWithinMount(fullPath, mountPath, StringComparison.Ordinal)) continue;
                if (selected is not null && mountPath.Length <= selected.MountPath.Length) continue;

                var options = fields[5].Split(',');
                selected = new LinuxMountSnapshot(
                    mountPath,
                    options.Contains("ro", StringComparer.Ordinal));
            }

            return selected;
        }
        catch (Exception ex) when (ex is IOException or UnauthorizedAccessException or ArgumentException or NotSupportedException or System.Security.SecurityException)
        {
            return null;
        }
    }

    private static string DecodeMountPath(string encodedPath)
    {
        var decoded = encodedPath
            .Replace("\\040", " ", StringComparison.Ordinal)
            .Replace("\\011", "\t", StringComparison.Ordinal)
            .Replace("\\012", "\n", StringComparison.Ordinal)
            .Replace("\\134", "\\", StringComparison.Ordinal);
        return NormalizePath(decoded);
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

    private sealed record LinuxMountSnapshot(string MountPath, bool IsReadOnly);

    // glibc statvfs layout on the supported 64-bit Linux targets (x64 and arm64).
    // The explicit size includes the six trailing 32-bit spare values in the native structure.
    [StructLayout(LayoutKind.Sequential, Size = 112)]
    private struct LinuxStatVfs
    {
        public ulong BlockSize;
        public ulong FragmentSize;
        public ulong Blocks;
        public ulong BlocksFree;
        public ulong BlocksAvailable;
        public ulong Files;
        public ulong FilesFree;
        public ulong FilesAvailable;
        public ulong FileSystemId;
        public ulong Flags;
        public ulong MaximumNameLength;
    }

    [DllImport("libc", EntryPoint = "statvfs", SetLastError = true)]
    private static extern int StatVfs(
        [MarshalAs(UnmanagedType.LPUTF8Str)] string path,
        out LinuxStatVfs buffer);
}
