from backend.capacity import cache_capacity

def test_capacity(tmp_path):
    assert not cache_capacity(tmp_path)['available']
    x=cache_capacity(tmp_path,True)
    assert x['available'] and x['scope']=='cache_filesystem'
    assert x['used_bytes']+x['free_bytes']+x['reserved_bytes']==x['total_bytes']>0
    assert 0<=x['used_pct']<=100 and ':' in x['device']

def test_missing_capacity(tmp_path):
    assert not cache_capacity(tmp_path/'missing',True)['available']


def test_reserved_capacity_and_invalid_counters(monkeypatch, tmp_path):
    from types import SimpleNamespace
    import backend.capacity as capacity

    counters = SimpleNamespace(f_frsize=4096, f_bsize=8192,
                               f_blocks=100, f_bfree=40, f_bavail=30)
    monkeypatch.setattr(capacity.os, 'statvfs', lambda path: counters)
    result = cache_capacity(tmp_path, True)
    assert result['total_bytes'] == 100 * 4096
    assert result['used_bytes'] == 60 * 4096
    assert result['free_bytes'] == 30 * 4096
    assert result['reserved_bytes'] == 10 * 4096
    assert result['used_pct'] == 60

    for blocks, free, available in [(0, 0, 0), (100, 101, 30),
                                    (100, 40, 41), (100, 40, -1)]:
        counters.f_blocks, counters.f_bfree, counters.f_bavail = blocks, free, available
        result = cache_capacity(tmp_path, True)
        assert result['available'] is False
        assert 'used_bytes' not in result
        assert 'free_bytes' not in result
