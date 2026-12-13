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
}
