from backend.resources import ResourceSampler,parse_cpu,parse_memory

def test_cpu_guest_not_double_counted():
    assert parse_cpu('cpu 100 0 50 800 50 0 0 0 30 0\ncpu0 1\ncpu1 1')==(1000,850,2)

def test_memory_available_and_no_swap():
    m=parse_memory('MemTotal: 1000 kB\nMemAvailable: 600 kB\nSwapTotal: 0 kB\nSwapFree: 0 kB')
    assert m['ram_used_bytes']==400*1024 and m['ram_pct']==40 and m['swap_pct'] is None

def test_resource_samples(tmp_path):
    (tmp_path/'stat').write_text('cpu 100 0 50 800 50 0 0 0\ncpu0 1')
    (tmp_path/'meminfo').write_text('MemTotal: 1000 kB\nMemAvailable: 500 kB\nSwapTotal: 200 kB\nSwapFree: 100 kB')
    (tmp_path/'loadavg').write_text('1.0 0.5 0.2 1/100 1')
    (tmp_path/'uptime').write_text('123.5 100')
    s=ResourceSampler(tmp_path);s.read()
    assert s.snapshot()['current']['cpu_pct'] is None
    assert s.snapshot()['current']['iowait_pct'] is None
    (tmp_path/'stat').write_text('cpu 120 0 60 870 50 0 0 0\ncpu0 1')
    s.read();d=s.snapshot()
    assert d['available'] and d['current']['cpu_pct']==30
    assert d['current']['iowait_pct']==0
    assert d['current']['swap_pct']==50 and d['current']['uptime_seconds']==123.5
    assert len(d['points'])==2
    (tmp_path/'stat').unlink();s.read()
    assert not s.snapshot()['available'] and not s.snapshot()['points']

def test_iowait_separate_from_cpu_and_reset(tmp_path):
    (tmp_path/'stat').write_text('cpu 100 0 50 800 50 0 0 0\ncpu0 1')
    (tmp_path/'meminfo').write_text('MemTotal: 1000 kB\nMemAvailable: 500 kB\nSwapTotal: 0 kB\nSwapFree: 0 kB')
    (tmp_path/'loadavg').write_text('1.0 0.5 0.2 1/100 1')
    (tmp_path/'uptime').write_text('123.5 100')
    s=ResourceSampler(tmp_path);s.read()
    (tmp_path/'stat').write_text('cpu 120 0 60 850 70 0 0 0\ncpu0 1')
    s.read();p=s.snapshot()['current']
    assert p['cpu_pct']==30 and p['iowait_pct']==20
    (tmp_path/'stat').write_text('cpu 140 0 70 940 60 0 0 0\ncpu0 1')
    s.read();assert s.snapshot()['current']['iowait_pct'] is None
