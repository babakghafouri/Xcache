from types import SimpleNamespace

from backend.capacity import cache_capacity


def mountinfo(path, device="8:1", readonly=True, filesystem="ext4"):
    options = "ro,nosuid,nodev" if readonly else "rw,nosuid,nodev"
    return f"42 1 {device} / {path} {path} {options} - {filesystem} /dev/test {options}\n"


def install_probe(monkeypatch, tmp_path, readonly=True, counters=None):
    import backend.capacity as capacity

    device = f"{capacity.os.major(tmp_path.stat().st_dev)}:{capacity.os.minor(tmp_path.stat().st_dev)}"
    counters = counters or SimpleNamespace(
        f_frsize=4096, f_bsize=4096, f_blocks=100, f_bfree=40,
        f_bavail=30, f_files=1000, f_ffree=400, f_favail=300,
        f_flag=getattr(capacity.os, "ST_RDONLY", 1) if readonly else 0,
    )
    monkeypatch.setattr(capacity.os, "statvfs", lambda path: counters)
    info = tmp_path / "mountinfo"
    info.write_text(mountinfo(str(tmp_path), device, readonly), encoding="utf-8")
    return counters, info


def test_capacity_requires_explicit_configuration(tmp_path):
    result = cache_capacity(tmp_path, configured=False)
    assert result == {
        "available": False,
        "scope": "cache_filesystem",
        "error": "Cache capacity path not configured",
    }


def test_capacity_reports_verified_mount_and_inode_availability(monkeypatch, tmp_path):
    _, info = install_probe(monkeypatch, tmp_path)
    result = cache_capacity(tmp_path, True, str(info))
    assert result["available"] is True
    assert result["mount_verified"] is True
    assert result["filesystem"] == "ext4"
    assert result["read_only"] is True
    assert result["total_bytes"] == 100 * 4096
    assert result["used_bytes"] == 60 * 4096
    assert result["free_bytes"] == 40 * 4096
    assert result["available_bytes"] == 30 * 4096
    assert result["reserved_bytes"] == 10 * 4096
    assert result["total_inodes"] == 1000
    assert result["free_inodes"] == 400
    assert result["available_inodes"] == 300


def test_missing_mount_identity_is_unavailable(tmp_path):
    result = cache_capacity(tmp_path, True, str(tmp_path / "missing-mountinfo"))
    assert result["available"] is False
    assert "total_bytes" not in result


def test_parent_mount_does_not_count_as_cache_mount(monkeypatch, tmp_path):
    import backend.capacity as capacity
    info = tmp_path / "mountinfo"
    parent = tmp_path.parent
    device = f"{capacity.os.major(tmp_path.stat().st_dev)}:{capacity.os.minor(tmp_path.stat().st_dev)}"
    info.write_text(mountinfo(str(parent), device), encoding="utf-8")
    result = cache_capacity(tmp_path, True, str(info))
    assert result["available"] is False


def test_mount_device_mismatch_is_unavailable(monkeypatch, tmp_path):
    import backend.capacity as capacity
    info = tmp_path / "mountinfo"
    info.write_text(mountinfo(str(tmp_path), "8:999"), encoding="utf-8")
    result = cache_capacity(tmp_path, True, str(info))
    assert result["available"] is False


def test_read_only_mount_flag_must_match_statvfs(monkeypatch, tmp_path):
    counters, info = install_probe(monkeypatch, tmp_path, readonly=True)
    counters.f_flag = 0
    result = cache_capacity(tmp_path, True, str(info))
    assert result["available"] is False


def test_invalid_capacity_counters_are_unavailable(monkeypatch, tmp_path):
    counters, info = install_probe(monkeypatch, tmp_path)
    for blocks, free, available in [(0, 0, 0), (100, 101, 30),
                                    (100, 40, 41), (100, 40, -1)]:
        counters.f_blocks, counters.f_bfree, counters.f_bavail = blocks, free, available
        result = cache_capacity(tmp_path, True, str(info))
        assert result["available"] is False
        assert "used_bytes" not in result


def test_invalid_inode_counters_are_unavailable(monkeypatch, tmp_path):
    counters, info = install_probe(monkeypatch, tmp_path)
    counters.f_files, counters.f_ffree, counters.f_favail = 100, 20, 21
    result = cache_capacity(tmp_path, True, str(info))
    assert result["available"] is False

def test_permission_denied_statvfs_is_unavailable(monkeypatch, tmp_path):
    import backend.capacity as capacity

    _, info = install_probe(monkeypatch, tmp_path)

    def denied(_path):
        raise PermissionError("permission denied")

    monkeypatch.setattr(capacity.os, "statvfs", denied)
    result = cache_capacity(tmp_path, True, str(info))
    assert result["available"] is False
    assert result["scope"] == "cache_filesystem"
    assert "total_bytes" not in result
    assert result["error"] == "Cache filesystem capacity or mount identity unavailable"


def test_permission_denied_mountinfo_is_unavailable(monkeypatch, tmp_path):
    import builtins

    def denied_open(*_args, **_kwargs):
        raise PermissionError("permission denied")

    monkeypatch.setattr(builtins, "open", denied_open)
    result = cache_capacity(tmp_path, True, str(tmp_path / "mountinfo"))
    assert result["available"] is False
    assert result["scope"] == "cache_filesystem"
    assert "total_bytes" not in result
    assert result["error"] == "Cache filesystem capacity or mount identity unavailable"
