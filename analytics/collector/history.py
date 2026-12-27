"""Opt-in, bounded, resumable replay of the current log prefix.

Use the live cursor's generation and byte offsets so historical replays
retain the same event IDs. One writer, one queue, one persistent sequence.
"""
import json
import logging
import os
import shutil
import uuid
from pathlib import Path

LOG = logging.getLogger('collector.history')


class History:
    def __init__(self, path, spool, geo, state_dir, min_free_bytes, store_query=False):
        self.path = Path(path)
        self.spool = spool
        self.geo = geo
        self.state_dir = state_dir
        self.min_free_bytes = min_free_bytes
        self.store_query = store_query
        self.db = spool.db
        self.db.execute('''CREATE TABLE IF NOT EXISTS history_replay (
            id INTEGER PRIMARY KEY CHECK(id=1), file_key TEXT NOT NULL,
            generation TEXT NOT NULL, target INTEGER NOT NULL,
            target_anchor BLOB NOT NULL, offset INTEGER NOT NULL,
            anchor BLOB NOT NULL)''')
        self.db.commit()

    def status(self):
        return self.db.execute('SELECT file_key,generation,target,target_anchor,offset,anchor FROM history_replay WHERE id=1').fetchone()

    def _check_clickhouse_space(self, client):
        result = client.query(
            "SELECT total_space, free_space FROM system.disks WHERE name='default' LIMIT 1",
            settings={'readonly': 1, 'max_execution_time': 5, 'max_threads': 1},
        )
        rows = getattr(result, 'result_rows', None)
        if not rows:
            raise ValueError('history paused: ClickHouse default disk capacity unavailable')
        try:
            total, free = (int(value) for value in rows[0])
        except (TypeError, ValueError, IndexError):
            raise ValueError('history paused: ClickHouse default disk capacity invalid') from None
        if total <= 0 or free < 0 or free > total:
            raise ValueError('history paused: ClickHouse default disk capacity invalid')
        if free < self.min_free_bytes:
            raise ValueError(
                f'history paused: ClickHouse volume free-space floor reached '
                f'({free} bytes free; {self.min_free_bytes} required)'
            )

    def _init(self):
        s = self.path.stat()
        key = f'{s.st_dev}:{s.st_ino}'
        saved = self.spool.cursor(key)
        if saved is None:
            return None
        gen, target, anchor = saved
        with self.db:
            self.db.execute('INSERT INTO history_replay VALUES (1,?,?,?,?,?,?)',
                            (key, gen, target, anchor, 0, b''))
        LOG.info('history replay initialized: target_bytes=%s', target)
        return self.status()

    def _open(self, key):
        candidates = [self.path, *self.path.parent.glob(self.path.name+'.*'),
                      *self.path.parent.glob(self.path.name+'-*')]
        for p in candidates:
            if p.suffix in ('.gz','.xz','.zst','.bz2','.zip') or not p.is_file():
                continue
            try:
                f = p.open('rb')
            except FileNotFoundError:
                continue
            s = os.fstat(f.fileno())
            if f'{s.st_dev}:{s.st_ino}' == key:
                return f
            f.close()
        raise ValueError('history source no longer available as an uncompressed file')

    def step(self, limit, clickhouse_client):
        from collector.parser import anchor_at, parse_line
        row = self.status() or self._init()
        if row is None:
            return 0
        key, gen, target, target_anchor, offset, anchor = row
        if offset >= target:
            return 0
        if shutil.disk_usage(self.state_dir).free < self.min_free_bytes:
            raise ValueError('history paused: collector volume free-space floor reached')
        if clickhouse_client is None:
            raise ValueError('history paused: ClickHouse capacity client unavailable')
        self._check_clickhouse_space(clickhouse_client)
        saved = self.spool.cursor(key)
        if not saved or saved[0] != gen:
            raise ValueError('history source generation changed; manual review required')
        with self._open(key) as f:
            if os.fstat(f.fileno()).st_size < target or anchor_at(f,target) != target_anchor or anchor_at(f,offset) != anchor:
                raise ValueError('history source changed; manual review required')
            f.seek(offset)
            events = []
            count = 0
            malformed = 0
            while count < limit and f.tell() < target:
                pos = f.tell()
                raw = f.readline(min(65537,target-pos))
                if not raw:
                    raise ValueError('history source ended before snapshot boundary')
                count += 1
                if not raw.endswith(b'\n'):
                    while f.tell() < target and raw and not raw.endswith(b'\n'):
                        raw = f.readline(min(65537,target-f.tell()))
                    malformed += 1
                    continue
                try:
                    e = parse_line(raw.decode('utf-8','replace'),self.store_query)
                    e.update(self.geo.lookup(e['client_ip']))
                    e['event_id'] = str(uuid.uuid5(uuid.UUID(gen),str(pos)))
                    events.append(e)
                except (ValueError,KeyError,OverflowError):
                    malformed += 1
            new_offset = f.tell()
            new_anchor = anchor_at(f,new_offset)
            # Recheck snapshot before committing a batch.
            if anchor_at(f,target) != target_anchor:
                raise ValueError('history source changed during replay')
        with self.db:
            self.db.executemany('INSERT INTO queue(payload) VALUES (?)',((json.dumps(e),) for e in events))
            self.db.execute('UPDATE history_replay SET offset=?,anchor=? WHERE id=1',(new_offset,new_anchor))
        if malformed:
            LOG.warning('history batch skipped %s malformed or partial records',malformed)
        if new_offset >= target:
            LOG.info('history replay complete: bytes=%s; queued events still need to flush',target)
        return count
