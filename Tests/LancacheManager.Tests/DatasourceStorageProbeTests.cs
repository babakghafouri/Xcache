using LancacheManager.Core.Services;

namespace LancacheManager.Tests;

public sealed class DatasourceStorageProbeTests
{
    [Fact]
    public void Resolve_UsesTheMostSpecificContainingMount()
    {
        var parent = Path.Combine(Path.GetTempPath(), "xcache-storage-" + Guid.NewGuid().ToString("N"));
        var cachePath = Path.Combine(parent, "cache");
        var root = Path.GetPathRoot(cachePath)!;
        var drives = new[]
        {
            new DatasourceStorageDriveSnapshot(root, 1_000, 800),
            new DatasourceStorageDriveSnapshot(parent, 2_000, 500)
        };
        var capacity = DatasourceStorageProbe.Resolve(cachePath, drives);
        Assert.NotNull(capacity);
        Assert.Equal(2_000, capacity.TotalBytes);
        Assert.Equal(500, capacity.AvailableBytes);
        Assert.Equal(1_500, capacity.UsedBytes);
        Assert.Equal(75d, capacity.UsagePercent);
    }

    [Fact]
    public void Resolve_DoesNotTreatASiblingPathAsInsideAMount()
    {
        var mount = Path.Combine(Path.GetTempPath(), "xcache-volume");
        var sibling = mount + "-other";
        var root = Path.GetPathRoot(sibling)!;
        var drives = new[]
        {
            new DatasourceStorageDriveSnapshot(mount, 9_000, 100),
            new DatasourceStorageDriveSnapshot(root, 1_000, 500)
        };
        var capacity = DatasourceStorageProbe.Resolve(sibling, drives);
        Assert.NotNull(capacity);
        Assert.Equal(1_000, capacity.TotalBytes);
        Assert.Equal(500, capacity.AvailableBytes);
    }

    [Fact]
    public void Resolve_ReturnsNullWhenNoMountContainsTheDatasource()
    {
        var path = Path.Combine(Path.GetTempPath(), "xcache-target");
        var drives = new[]
        {
            new DatasourceStorageDriveSnapshot(Path.Combine(Path.GetTempPath(), "xcache-other"), 1_000, 500)
        };
        Assert.Null(DatasourceStorageProbe.Resolve(path, drives));
    }

    [Fact]
    public void Resolve_ClampsUnavailableSpaceToTheFilesystemBounds()
    {
        var path = Path.Combine(Path.GetTempPath(), "xcache-target");
        var root = Path.GetPathRoot(path)!;
        var drives = new[] { new DatasourceStorageDriveSnapshot(root, 1_000, -100) };
        var capacity = DatasourceStorageProbe.Resolve(path, drives);
        Assert.NotNull(capacity);
        Assert.Equal(0, capacity.AvailableBytes);
        Assert.Equal(1_000, capacity.UsedBytes);
        Assert.Equal(100d, capacity.UsagePercent);
    }

    [Theory]
    [InlineData(90d, null, null, false, "critical")]
    [InlineData(80d, null, null, false, "warning")]
    [InlineData(null, 90d, 10UL, false, "critical")]
    [InlineData(null, 80d, 10UL, false, "warning")]
    [InlineData(null, null, 0UL, false, "critical")]
    [InlineData(20d, 20d, 100UL, true, "readOnly")]
    [InlineData(null, null, null, false, "unknown")]
    public void GetHealthStatus_UsesDiskInodeAndReadOnlySignals(
        double? diskUsage,
        double? inodeUsage,
        ulong? availableInodes,
        bool readOnly,
        string expected)
    {
        Assert.Equal(expected, DatasourceStorageProbe.GetHealthStatus(
            diskUsage, inodeUsage, availableInodes, readOnly));
    }

    [Theory]
    [InlineData(1, "permissionDenied")]
    [InlineData(13, "permissionDenied")]
    [InlineData(2, "missing")]
    [InlineData(20, "missing")]
    [InlineData(30, "readOnly")]
    [InlineData(5, "stale")]
    [InlineData(107, "stale")]
    [InlineData(110, "stale")]
    [InlineData(116, "stale")]
    [InlineData(121, "stale")]
    [InlineData(22, "unknown")]
    public void MapErrno_ClassifiesExpectedFilesystemFailures(int errorCode, string expected)
    {
        Assert.Equal(expected, DatasourceStorageProbe.MapErrno(errorCode));
    }

    [Fact]
    public void ReadHealth_ReturnsMissingForAnAbsentPath()
    {
        var path = Path.Combine(Path.GetTempPath(), "xcache-missing-" + Guid.NewGuid().ToString("N"));
        Assert.Equal("missing", DatasourceStorageProbe.ReadHealth(path).Status);
    }

    [Fact]
    public void ReadHealth_OnLinuxReportsContainingMountAndInodes()
    {
        if (!OperatingSystem.IsLinux()) return;

        var health = DatasourceStorageProbe.ReadHealth(Path.GetTempPath(), 25);
        Assert.NotNull(health.MountPath);
        Assert.True(health.TotalInodes.HasValue && health.TotalInodes.Value > 0);
        Assert.True(health.AvailableInodes.HasValue);
        Assert.NotNull(health.IsReadOnly);
        Assert.NotNull(health.IsMountPoint);
        Assert.NotEqual("unknown", health.Status);
    }
    [Fact]
    public void ReadHealth_OnLinuxHandlesUtf8DatasourcePaths()
    {
        if (!OperatingSystem.IsLinux()) return;

        var path = Path.Combine(Path.GetTempPath(), "xcache-ذخیره-" + Guid.NewGuid().ToString("N"));
        Directory.CreateDirectory(path);
        try
        {
            var health = DatasourceStorageProbe.ReadHealth(path, 1);
            Assert.NotNull(health.MountPath);
            Assert.NotNull(health.IsReadOnly);
            Assert.NotEqual("missing", health.Status);
            Assert.NotEqual("unknown", health.Status);
        }
        finally
        {
            Directory.Delete(path);
        }
    }

}
