"""Host interface byte counters, sampled independently of ClickHouse."""
import asyncio
import os
import time
from collections import deque
from datetime import datetime, timezone
from threading import Lock
from pathlib import Path
from backend.device_selection import primary_uplink

def parse_netdev(text):
    counters={}
    for line in text.splitlines():
        if ':' not in line:
            continue
        name,values=line.rsplit(':',1)
        fields=values.split()
        if len(fields)!=16:
            continue
        try:
            rx,tx=int(fields[0]),int(fields[8])
        except ValueError:
            continue
        if rx>=0 and tx>=0 and name.strip():
            counters[name.strip()]=(rx,tx)
    return counters

def preferred(counters):
    names=[n for n in counters if n!='lo']
    physical=[n for n in names if not n.startswith(('docker','veth','br-','virbr','tun','tap','wg'))]
    return max(physical or names or list(counters),key=lambda n:sum(counters[n]),default='')

class NetworkSampler:
    def __init__(self,path=None,clock=None,route_path=None,ipv6_route_path=None):
        self.clock=clock or time.monotonic
        self.path=path or os.getenv('HOST_NET_DEV_PATH','/host/proc/1/net/dev')
        self.route_path=Path(route_path or Path(self.path).with_name('route'))
        self.ipv6_route_path=Path(ipv6_route_path or Path(self.path).with_name('ipv6_route'))
        self.lock=Lock()
        self.previous={}
        self.history={}
        self.last_time=None
        self.error='Waiting for host interface counters'
        self.primary=None
        self.primary_source=None
        self.primary_error='Waiting for primary default-route metadata'
        self.primary_history=deque(maxlen=120)
        self.selection_epoch=0
    def sample(self,counters,now,stamp,primary=None,primary_error="Primary default route unavailable",source=None):
        with self.lock:
            elapsed=now-self.last_time if self.last_time is not None else 0
            if elapsed>5 or elapsed<0:
                self.previous={}
                self.history={}
            for name in list(self.history):
                if name not in counters:
                    del self.history[name]
            for name,(rx,tx) in counters.items():
                points=self.history.setdefault(name,deque(maxlen=120))
                prev=self.previous.get(name)
                if prev and elapsed>0:
                    if rx>=prev[0] and tx>=prev[1]:
                        points.append({'ts':stamp,'rx_bps':(rx-prev[0])*8/elapsed,'tx_bps':(tx-prev[1])*8/elapsed})
                    else:
                        # Counter reset or interface replacement: do not draw a false spike.
                        points.clear()
            previous_primary=self.primary
            self.primary,self.primary_error,self.primary_source=primary,primary_error,source
            latest=self.history.get(primary)
            if previous_primary!=primary or not primary or not latest or latest[-1].get('ts')!=stamp:
                if previous_primary!=primary or self.primary_history:
                    self.selection_epoch+=1
                self.primary_history.clear()
            else:
                self.primary_history.append(latest[-1])
            self.previous=counters
            self.last_time=now
            self.error='' if counters else 'No host interfaces found'
    def read(self):
        try:
            with open(self.path,encoding='ascii') as f:
                counters=parse_netdev(f.read())
            def read_route(path):
                try:return path.read_text(encoding='ascii')
                except (OSError,UnicodeError):return None
            primary,error,source=primary_uplink(read_route(self.route_path),read_route(self.ipv6_route_path),counters)
            self.sample(counters,self.clock(),datetime.now(timezone.utc).isoformat(),primary,error,source)
        except (OSError,UnicodeError):
            with self.lock:
                self.error='Host interface counters unavailable'
                self.previous={}
                self.history={}
                self.last_time=None
                self.primary=None
                self.primary_source=None
                self.primary_history.clear()
                self.selection_epoch+=1
    async def run(self):
        while True:
            await asyncio.to_thread(self.read)
            await asyncio.sleep(1)
    def snapshot(self,interface=''):
        with self.lock:
            if self.last_time is not None and self.clock()-self.last_time>5:
                return {'available':False,'error':'Host interface counters stale','interfaces':[],
                        'interface':'','sample_seconds':1,'points':[]}
            selected=interface if interface in self.previous else preferred(self.previous)
            return {'available':not self.error,'error':self.error,'interfaces':sorted(self.previous),
                    'interface':selected,'sample_seconds':1,
                    'points':list(self.history.get(selected,()))}

    def appliance_snapshot(self):
        with self.lock:
            stale=self.last_time is None or not 0<=self.clock()-self.last_time<=5
            available=bool(not stale and not self.error and self.primary)
            return {'available':available,
                    'error':self.error or ('Host interface counters stale' if stale else self.primary_error),
                    'interface':self.primary if available else '',
                    'interfaces':[self.primary] if available else [],
                    'source':self.primary_source if available else None,
                    'scope':'appliance','selection_epoch':self.selection_epoch,
                    'sample_seconds':1,'points':list(self.primary_history) if available else []}
