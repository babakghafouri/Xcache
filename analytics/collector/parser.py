"""Durable, single-writer LANCache tailer. SQLite commits events and file offsets together."""
import ipaddress
import json
import logging
import os
import re
import signal
import sqlite3
import threading
import time
import uuid
from datetime import datetime, timezone
from functools import lru_cache
from pathlib import Path
from urllib.parse import urlsplit

LOG = logging.getLogger('collector')
Q = r'"([^"\r\n]*)"'
PATTERN = re.compile(r'^\[([^\]]*)\]\s+(\S+)\s+(?:/\s+.*?)?\s*-\s+\S+\s+\[([^\]]+)\]\s+' + Q + r'\s+(\d{3})\s+(\d+)\s+' + Q + r'\s+' + Q + r'\s+' + Q + r'\s+' + Q + r'(?:\s+' + Q + r')?(?:\s+' + Q + r')?\s*$')
MONTHS = {m:i for i,m in enumerate('Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec'.split(),1)}
SERVICES = {
    'Steam': ('steam','steamcache','steampowered.com','steamcontent.com','steamstatic.com','steamserver.net'),
    'Epic Games': ('epic','epicgames','epicgames.com','epicgamescdn.com','unrealengine.com'),
    'Riot Games': ('riot','riotgames','riotgames.com','riotcdn.net','leagueoflegends.com'),
    'PlayStation': ('sony','psn','playstation','playstation.net','playstation.com','sonyentertainmentnetwork.com'),
    'Xbox': ('xbox','xboxlive.com','xbox.com'),
    'Blizzard': ('blizzard','battlenet','battle.net','blizzard.com','blzddist1-a.akamaihd.net'),
    'Windows Update': ('windows','windowsupdate','wsus','microsoft','windowsupdate.com','update.microsoft.com','delivery.mp.microsoft.com'),
    'EA': ('origin','ea','ea.com','origin.com'),
    'Ubisoft': ('uplay','ubisoft','ubi.com','ubisoft.com'),
    'GOG': ('gog','gog.com','gog-statics.com'),
    'Nintendo': ('nintendo','nintendo.net','nintendo.com'),
}
KNOWN = {'HIT','MISS','BYPASS','EXPIRED','STALE','UPDATING','REVALIDATED'}

def flag(name, default=False):
    return os.getenv(name, str(default)).lower() in ('true','1','yes')

def service_for(cache, host):
    cache, host = cache.lower(), host.lower().rstrip('.')
    for name, aliases in SERVICES.items():
        if cache in aliases: return name
    for name, aliases in SERVICES.items():
        if any('.' in a and (host == a or host.endswith('.'+a)) for a in aliases): return name
    return cache if cache not in ('','-','generic','default','unknown') else 'Other'

def timestamp(value):
    day, month, rest = value.split('/',2)
    return datetime.strptime(f'{day}/{MONTHS[month]:02d}/{rest}', '%d/%m/%Y:%H:%M:%S %z').astimezone(timezone.utc)

def parse_line(line, store_query=False):
    m = PATTERN.fullmatch(line.rstrip('\r\n'))
    if not m: raise ValueError('unsupported log format')
    cache, ip, date, request, status, size, _, _, cs, host, _, duration = m.groups()
    addr = ipaddress.ip_address(ip)
    if isinstance(addr, ipaddress.IPv6Address) and addr.ipv4_mapped: addr = addr.ipv4_mapped
    network = ipaddress.ip_network(f'{addr}/{24 if addr.version == 4 else 64}', strict=False)
    parts = request.split(' ',2)
    method, path = (parts[0],parts[1]) if len(parts) >= 2 else ('-', '-')
    if path.startswith(('http://','https://')):
        u = urlsplit(path); path = u.path or '/'; path += ('?'+u.query) if u.query else ''
    if not store_query: path = path.split('?',1)[0]
    if int(size)>2**64-1: raise ValueError('invalid byte count')
    host = host.lower().rstrip('.')[:253]
    cs = cs.upper()
    rt = None if duration in (None,'','-') else float(duration)
    if rt is not None and not 0 <= rt < 1e9: rt = None
    return dict(ts=timestamp(date).isoformat(), cache_id=cache[:128], client_ip=str(addr), subnet=str(network),
        method=method[:16], path=path[:4096], http_status=int(status), bytes=int(size),
        cache_status=cs if cs in KNOWN else 'UNKNOWN', host=host, service=service_for(cache,host)[:128], request_time=rt)

class Geo:
    def __init__(self, directory):
        import geoip2.database
        self.readers = {}
        for kind in ('City','ASN'):
            try: self.readers[kind] = geoip2.database.Reader(str(Path(directory)/f'GeoLite2-{kind}.mmdb'))
            except (OSError, ValueError): LOG.warning('GeoLite2 %s unavailable; using Unknown',kind)

    @lru_cache(maxsize=100000)
    def lookup(self, ip):
        from geoip2.errors import AddressNotFoundError
        out = dict(country='Unknown',region='Unknown',city='Unknown',asn=0,isp='Unknown')
        if not ipaddress.ip_address(ip).is_global: return out
        try:
            if 'City' in self.readers:
                x=self.readers['City'].city(ip)
                out.update(country=x.country.iso_code or 'Unknown',region=x.subdivisions.most_specific.name or 'Unknown',city=x.city.name or 'Unknown')
        except AddressNotFoundError: pass
        try:
            if 'ASN' in self.readers:
                x=self.readers['ASN'].asn(ip); out.update(asn=x.autonomous_system_number or 0,isp=x.autonomous_system_organization or 'Unknown')
        except AddressNotFoundError: pass
        return out

    def close(self):
        self.lookup.cache_clear()
        for r in self.readers.values(): r.close()

class Spool:
    def __init__(self, path):
        self.db = sqlite3.connect(path)
        self.db.execute('PRAGMA journal_mode=WAL')
        self.db.execute('PRAGMA synchronous=FULL')
        self.db.executescript('''CREATE TABLE IF NOT EXISTS cursors (key TEXT PRIMARY KEY, generation TEXT, offset INTEGER, anchor BLOB);
        CREATE TABLE IF NOT EXISTS queue (seq INTEGER PRIMARY KEY AUTOINCREMENT, payload TEXT NOT NULL);''')
    def cursor(self,key):
        return self.db.execute('SELECT generation,offset,anchor FROM cursors WHERE key=?',(key,)).fetchone()
    def count(self): return self.db.execute('SELECT count(*) FROM queue').fetchone()[0]
    def save(self,key,gen,offset,anchor,events):
        with self.db:
            self.db.executemany('INSERT INTO queue(payload) VALUES (?)',((json.dumps(e),) for e in events))
            self.db.execute('INSERT OR REPLACE INTO cursors VALUES (?,?,?,?)',(key,gen,offset,anchor))
    def flush(self,client,limit):
        from common.db import COLUMNS
        rows=self.db.execute('SELECT seq,payload FROM queue ORDER BY seq LIMIT ?',(limit,)).fetchall()
        if not rows: return 0
        data=[]
        for seq,payload in rows:
            e=json.loads(payload); e['ts']=datetime.fromisoformat(e['ts']); e['ingest_seq']=seq; e['event_id']=uuid.UUID(e['event_id'])
            data.append([e[c] for c in COLUMNS])
        token=f'{data[0][1]}:{data[-1][1]}'
        client.insert('traffic',data,column_names=COLUMNS,settings={'insert_deduplication_token':token})
        with self.db: self.db.execute('DELETE FROM queue WHERE seq<=?',(rows[-1][0],))
        return len(rows)

def anchor_at(f,offset):
    f.seek(max(0,offset-64)); data=f.read(min(64,offset)); f.seek(offset); return data

class Tailer:
    def __init__(self,path,spool,geo,start_end=False,backfill=False,grace=60,store_query=False):
        self.path=Path(path); self.spool=spool; self.geo=geo; self.start_end=start_end
        self.backfill=backfill; self.grace=grace; self.store_query=store_query; self.files={}; self.retired={}; self.first=True
    def discover(self):
        current=None
        try:
            s=self.path.stat(); current=f'{s.st_dev}:{s.st_ino}'
        except FileNotFoundError: pass
        paths=sorted([*self.path.parent.glob(self.path.name+'.*'),*self.path.parent.glob(self.path.name+'-*')],key=lambda p:p.name,reverse=True)+[self.path]
        for p in paths:
            if p.suffix in ('.gz','.xz','.zst','.bz2','.zip') or not p.is_file(): continue
            try:
                f=p.open('rb'); s=os.fstat(f.fileno()); key=f'{s.st_dev}:{s.st_ino}'
            except FileNotFoundError: continue
            if key in self.files: f.close(); continue
            signature=(s.st_size,s.st_mtime_ns)
            if key!=current and self.retired.get(key)==signature: f.close(); continue
            self.retired.pop(key,None)
            saved=self.spool.cursor(key)
            if key != current and not saved and not (self.first and self.backfill): f.close(); continue
            gen,offset,anchor=saved or (str(uuid.uuid4()),s.st_size if self.first and self.start_end and key==current else 0,b'')
            if offset>s.st_size or (saved and anchor_at(f,offset)!=anchor): gen,offset=str(uuid.uuid4()),0
            anchor=anchor_at(f,offset)
            self.spool.save(key,gen,offset,anchor,[])
            self.files[key]=[f,gen,offset,anchor,time.monotonic()]
        if current is not None: self.first=False
        return current
    def step(self,limit):
        current=self.discover(); count=0
        for key,state in list(self.files.items()):
            if count>=limit: break
            f,gen,offset,anchor,last=state
            if os.fstat(f.fileno()).st_size<offset or anchor_at(f,offset)!=anchor:
                LOG.warning('Log truncation or replacement detected'); gen,offset,anchor=str(uuid.uuid4()),0,b''
            f.seek(offset); events=[]; start=offset
            while count<limit:
                pos=f.tell(); raw=f.readline(65537)
                if not raw: break
                if not raw.endswith(b'\n'):
                    if len(raw)<=65536: f.seek(pos); break
                    # Discard an oversized line only after its newline arrives.
                    while raw and not raw.endswith(b'\n'): raw=f.readline(65537)
                    if not raw: f.seek(pos); break
                    LOG.warning('Oversized log record skipped'); count+=1; continue
                count+=1
                try:
                    e=parse_line(raw.decode('utf-8','replace'),self.store_query)
                    e.update(self.geo.lookup(e['client_ip']))
                    e['event_id']=str(uuid.uuid5(uuid.UUID(gen),str(pos)))
                    events.append(e)
                except (ValueError,KeyError,OverflowError): LOG.warning('Malformed log record skipped at offset %s',pos)
            offset=f.tell(); anchor=anchor_at(f,offset)
            if offset!=start or gen!=state[1]: self.spool.save(key,gen,offset,anchor,events); last=time.monotonic()
            state[:]=[f,gen,offset,anchor,last]
            if key!=current and time.monotonic()-last>self.grace:
                s=os.fstat(f.fileno()); self.retired[key]=(s.st_size,s.st_mtime_ns)
                f.close(); del self.files[key]
        return count
    def close(self):
        for f,*_ in self.files.values(): f.close()

def main():
    from watchdog.observers import Observer
    from watchdog.events import FileSystemEventHandler
    from common.db import connect
    logging.basicConfig(level=logging.INFO,format='%(asctime)s %(levelname)s %(message)s')
    stop=threading.Event(); wake=threading.Event()
    def halt(*_): stop.set(); wake.set()
    signal.signal(signal.SIGTERM,halt); signal.signal(signal.SIGINT,halt)
    class Handler(FileSystemEventHandler):
        def on_any_event(self,event):
            if event.event_type in ('modified','created','moved','deleted'): wake.set()
    path=Path(os.getenv('LOG_PATH','/var/log/lancache/access.log'))
    state=Path('/state'); spool=Spool(state/'spool.sqlite'); geo=Geo(os.getenv('GEOIP_DIR','/geoip'))
    tail=Tailer(path,spool,geo,flag('START_AT_END'),flag('BACKFILL_ROTATED'),float(os.getenv('ROTATION_GRACE_SECONDS','60')),flag('STORE_QUERY_STRING'))
    batch=max(1,int(os.getenv('BATCH_SIZE','2000'))); cap=max(batch,int(os.getenv('SPOOL_MAX_ROWS','200000'))); interval=max(.1,float(os.getenv('FLUSH_SECONDS','1')))
    history=None; next_history=0.; history_report=0.
    if flag('REPLAY_CURRENT_LOG'):
        from collector.history import History
        history=History(path,spool,geo,state,max(1,int(os.getenv('REPLAY_MIN_FREE_GB','20')))*1024**3,flag('STORE_QUERY_STRING'))
    history_rate=max(1,min(10000,int(os.getenv('REPLAY_ROWS_PER_SECOND','1000'))))
    obs=Observer(); obs.schedule(Handler(),str(path.parent),recursive=False); obs.start()
    client=None; retry=0.; last_flush=0.; last_report=0.
    try:
        while not stop.is_set():
            pending=spool.count(); n=tail.step(min(batch,max(0,cap-pending))) if pending<cap else 0
            now=time.monotonic(); pending=spool.count()
            if pending and now>=retry and (pending>=batch or now-last_flush>=interval):
                try:
                    if client is None: client=connect()
                    spool.flush(client,batch); last_flush=now
                except Exception as exc:
                    LOG.error('ClickHouse insert failed (%s); durable queue retained',type(exc).__name__)
                    if client: client.close()
                    client=None; retry=now+5
            # Live tail always has priority; replay is bounded and uses the same durable queue.
            pending=spool.count()
            if history and n<batch and pending<cap-batch and now>=retry and now>=next_history:
                next_history=now+1
                try:
                    if client is None: client=connect()
                    history.step(min(history_rate,cap-pending-batch),client)
                    if now-history_report>=60:
                        row=history.status()
                        if row: LOG.info('history progress bytes=%s/%s',row[4],row[2])
                        history_report=now
                except (OSError,ValueError) as exc:
                    LOG.warning('History replay paused: %s',type(exc).__name__ if isinstance(exc,OSError) else str(exc))
                    next_history=now+30
                except Exception as exc:
                    LOG.warning('History replay paused: ClickHouse capacity check unavailable (%s)',type(exc).__name__)
                    next_history=now+30
            if path.exists() and pending<cap and (not pending or now>=retry): (state/'heartbeat').touch()
            if now-last_report>60:
                LOG.info('queue=%s active_files=%s',pending,len(tail.files)); last_report=now
            if n<batch: wake.wait(min(interval,.5)); wake.clear()
    finally:
        obs.stop(); obs.join(); tail.close(); geo.close()
        if client: client.close()
        spool.db.close()

if __name__=='__main__': main()
