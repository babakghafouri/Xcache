import json
from types import SimpleNamespace

import pytest

from collector.parser import Spool, Tailer
from collector.history import History


def line(size):
    return f'[steam] 192.0.2.10 / - - - [11/Dec/2026:20:00:00 +0000] "GET /a HTTP/1.1" 206 {size} "-" "agent" "HIT" "cache.steamcontent.com" "-"\n'


class Geo:
    def lookup(self, ip):
        return dict(country='Unknown', region='Unknown', city='Unknown', asn=0, isp='Unknown')


class ClickHouse:
    def __init__(self, total=1000, free=1000, rows=True):
        self.total = total
        self.free = free
        self.rows = rows
        self.calls = 0

    def query(self, sql, settings=None):
        assert "system.disks" in sql
        assert settings["readonly"] == 1
        self.calls += 1
        result_rows = [(self.total, self.free)] if self.rows else []
        return SimpleNamespace(result_rows=result_rows)


def events(sp):
    return [json.loads(x[0]) for x in sp.db.execute('SELECT payload FROM queue ORDER BY seq')]


def test_replay_resume_and_event_identity(tmp_path):
    p = tmp_path / 'access.log'
    p.write_text(line(1) + line(2))
    sp = Spool(tmp_path / 'state.sqlite')
    t = Tailer(p, sp, Geo(), start_end=True)
    t.step(10)
    with p.open('a') as f:
        f.write(line(3))
    t.step(10)
    original = events(sp)[0]['event_id']
    h = History(p, sp, Geo(), tmp_path, 0)
    ch = ClickHouse()
    assert h.step(1, ch) == 1
    t.close()
    sp.db.close()

    sp = Spool(tmp_path / 'state.sqlite')
    t = Tailer(p, sp, Geo(), start_end=True)
    t.step(10)
    h = History(p, sp, Geo(), tmp_path, 0)
    assert h.step(10, ch) == 2 and h.step(10, ch) == 0
    e = events(sp)
    assert [x['bytes'] for x in e] == [3, 1, 2, 3]
    assert e[-1]['event_id'] == original
    assert len({x['event_id'] for x in e}) == 3
    assert h.status()[2] == h.status()[4]
    assert ch.calls == 2
    t.close()
    sp.db.close()


def test_replay_rotation_and_collector_disk_floor(tmp_path):
    p = tmp_path / 'access.log'
    p.write_text(line(1) + line(2))
    sp = Spool(tmp_path / 'state.sqlite')
    t = Tailer(p, sp, Geo(), start_end=True)
    t.step(10)
    h = History(p, sp, Geo(), tmp_path, 10**30)
    ch = ClickHouse()
    with pytest.raises(ValueError, match='collector volume free-space'):
        h.step(1, ch)
    assert ch.calls == 0
    h.min_free_bytes = 0
    assert h.step(1, ch) == 1
    p.rename(tmp_path / 'access.log.1')
    p.write_text(line(3))
    t.step(10)
    assert h.step(10, ch) == 1 and h.step(10, ch) == 0
    assert sorted(x['bytes'] for x in events(sp)) == [1, 2, 3]
    t.close()
    sp.db.close()


def test_replay_refuses_changed_generation(tmp_path):
    p = tmp_path / 'access.log'
    p.write_text(line(1) + line(2))
    sp = Spool(tmp_path / 'state.sqlite')
    t = Tailer(p, sp, Geo(), start_end=True)
    t.step(10)
    h = History(p, sp, Geo(), tmp_path, 0)
    ch = ClickHouse()
    assert h.step(1, ch) == 1
    p.write_text(line(99))
    t.step(10)
    with pytest.raises(ValueError, match='generation changed'):
        h.step(10, ch)
    t.close()
    sp.db.close()


def test_replay_pauses_before_reading_when_clickhouse_free_space_is_low(tmp_path):
    p = tmp_path / 'access.log'
    p.write_text(line(1) + line(2))
    sp = Spool(tmp_path / 'state.sqlite')
    t = Tailer(p, sp, Geo(), start_end=True)
    t.step(10)
    h = History(p, sp, Geo(), tmp_path, 100)
    before_queue = sp.count()
    with pytest.raises(ValueError, match='ClickHouse volume free-space floor'):
        h.step(1, ClickHouse(total=1000, free=99))
    assert h.status()[4] == 0
    assert sp.count() == before_queue
    t.close()
    sp.db.close()


@pytest.mark.parametrize('total,free', [(0, 0), (100, -1), (100, 101)])
def test_replay_pauses_on_invalid_clickhouse_capacity(total, free, tmp_path):
    p = tmp_path / 'access.log'
    p.write_text(line(1))
    sp = Spool(tmp_path / 'state.sqlite')
    t = Tailer(p, sp, Geo(), start_end=True)
    t.step(10)
    h = History(p, sp, Geo(), tmp_path, 0)
    with pytest.raises(ValueError, match='capacity invalid'):
        h.step(1, ClickHouse(total=total, free=free))
    assert h.status()[4] == 0
    t.close()
    sp.db.close()


def test_replay_pauses_when_clickhouse_capacity_is_unavailable(tmp_path):
    p = tmp_path / 'access.log'
    p.write_text(line(1))
    sp = Spool(tmp_path / 'state.sqlite')
    t = Tailer(p, sp, Geo(), start_end=True)
    t.step(10)
    h = History(p, sp, Geo(), tmp_path, 0)
    with pytest.raises(ValueError, match='capacity unavailable'):
        h.step(1, ClickHouse(rows=False))
    assert h.status()[4] == 0
    t.close()
    sp.db.close()
