from backend.storage import StorageSampler, parse_diskstats


def row(name="sda", minor=0, reads=16, rsectors=90, writes=33, wsectors=120, read_ms=0,write_ms=0,busy_ms=0):
    return f"8 {minor} {name} {reads} 0 {rsectors} {read_ms} {writes} 0 {wsectors} {write_ms} 0 {busy_ms} 0"


def test_parse_keeps_device_id_and_never_aggregates_layers():
    data = "\n".join([row(), row("sda1", 1), row("dm-0", 2),
                      row("loop0", 3), row("ram0", 4), "invalid", row(reads=-1)])
    assert parse_diskstats(data) == {
        "sda": ((8, 0), (16, 90, 33, 120, 0, 0, 0)),
        "sda1": ((8, 1), (16, 90, 33, 120, 0, 0, 0)),
        "dm-0": ((8, 2), (16, 90, 33, 120, 0, 0, 0)),
    }


def test_delta_rates_use_elapsed_time_and_512_byte_sectors():
    sampler = StorageSampler()
    sampler.sample(parse_diskstats(row()), 10, "first")
    assert sampler.snapshot()["current"] is None
    sampler.sample(parse_diskstats(row(reads=20, rsectors=98, writes=35, wsectors=128)), 12, "second")
    result = sampler.snapshot()
    assert result["device"] == "sda"
    assert result["devices"] == [{"name": "sda", "major": 8, "minor": 0}]
    assert result["current"] == {
        "timestamp": "second", "read_bps": 2048, "write_bps": 2048,
        "read_iops": 2, "write_iops": 1,
        "busy_pct": 0, "read_await_ms": 0, "write_await_ms": 0,
    }
    assert sampler.snapshot("absent")["current"] is None
    assert not sampler.snapshot("absent")["available"]


def test_reset_replacement_gap_and_disappearance_do_not_show_old_data():
    sampler = StorageSampler()
    for now, line in enumerate([row(), row(rsectors=100), row(rsectors=1)], 10):
        sampler.sample(parse_diskstats(line), now, str(now))
    assert sampler.snapshot()["points"] == []
    sampler.sample(parse_diskstats(row(rsectors=2)), 13, "after-reset")
    assert sampler.snapshot()["current"]["read_bps"] == 512
    sampler.sample(parse_diskstats(row(minor=1)), 14, "replacement")
    assert sampler.snapshot()["points"] == []
    sampler.sample(parse_diskstats(row(minor=1, rsectors=99)), 20, "gap")
    assert sampler.snapshot()["points"] == []
    sampler.sample({}, 21, "unplug")
    assert not sampler.snapshot()["available"]
    assert sampler.snapshot()["devices"] == []


def test_missing_proc_file_is_not_reported_as_idle(tmp_path):
    sampler = StorageSampler(tmp_path / "diskstats")
    sampler.read()
    assert not sampler.snapshot()["available"]
    assert sampler.snapshot()["error"] == "Host block device counters unavailable"


def test_snapshot_expires_and_recovers_without_reusing_old_rates():
    now = 10.0
    sampler = StorageSampler(clock=lambda: now)
    sampler.sample(parse_diskstats(row()), now, "first")
    now = 11.0
    sampler.sample(parse_diskstats(row(rsectors=100)), now, "second")
    now = 16.0
    assert sampler.snapshot()["available"]
    assert sampler.snapshot()["current"]["read_bps"] == 5120
    now = 16.001
    stale = sampler.snapshot()
    assert not stale["available"]
    assert stale["error"] == "Host block device counters stale"
    assert stale["current"] is None
    assert stale["points"] == []
    now = 17.0
    sampler.sample(parse_diskstats(row(rsectors=200)), now, "recovery")
    warming = sampler.snapshot()
    assert warming["available"]
    assert warming["current"] is None
    assert warming["points"] == []
    now = 18.0
    sampler.sample(parse_diskstats(row(rsectors=204)), now, "fresh")
    fresh = sampler.snapshot()
    assert fresh["available"]
    assert fresh["current"]["read_bps"] == 2048
    assert fresh["current"]["timestamp"] == "fresh"
    assert fresh["points"] == [fresh["current"]]

def test_block_busy_and_latency_observations():
    s=StorageSampler()
    s.sample(parse_diskstats(row()),10,"first")
    s.sample(parse_diskstats(row(reads=20,writes=35,read_ms=24,write_ms=40,busy_ms=1800)),12,"second")
    p=s.snapshot()["current"]
    assert p["busy_pct"]==90 and p["read_await_ms"]==6 and p["write_await_ms"]==20
    # No completed I/Os -> no average latency, and impossible busy counters remain unknown.
    s.sample(parse_diskstats(row(reads=20,writes=35,read_ms=24,write_ms=40,busy_ms=5000)),13,"third")
    p=s.snapshot()["current"]
    assert p["busy_pct"] is None and p["read_await_ms"] is None and p["write_await_ms"] is None
