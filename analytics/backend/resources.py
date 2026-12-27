"""Read-only Linux host resource metrics; no Docker socket or database queries."""
import asyncio
from collections import deque
from datetime import datetime, timezone
from pathlib import Path
from threading import Lock

def parse_cpu_detail(text):
    rows=text.splitlines()
    fields=next(line.split()[1:] for line in rows if line.startswith('cpu '))
    values=[int(v) for v in fields[:8]]
    if len(values)<4 or any(v<0 for v in values):
        raise ValueError('Invalid CPU counters')
    idle=values[3]+(values[4] if len(values)>4 else 0)
    return sum(values),idle,sum(1 for line in rows if line.split() and line.split()[0].startswith('cpu') and line.split()[0][3:].isdigit()),values[4] if len(values)>4 else None

def parse_cpu(text):
    return parse_cpu_detail(text)[:3]

def parse_memory(text):
    values={}
    for line in text.splitlines():
        key,sep,rest=line.partition(':')
        if sep and key in ('MemTotal','MemAvailable','SwapTotal','SwapFree'):
            fields=rest.split()
            if len(fields)!=2 or fields[1]!='kB':
                raise ValueError('Invalid memory unit')
            values[key]=int(fields[0])*1024
    total=values['MemTotal']
    available=values['MemAvailable']
    swap=values['SwapTotal']
    swap_free=values['SwapFree']
    if total<=0 or not 0<=available<=total or not 0<=swap_free<=swap:
        raise ValueError('Invalid memory counters')
    return {'ram_total_bytes':total,'ram_available_bytes':available,'ram_used_bytes':total-available,
            'ram_pct':100*(total-available)/total,'swap_total_bytes':swap,
            'swap_used_bytes':swap-swap_free,'swap_pct':100*(swap-swap_free)/swap if swap else None}

class ResourceSampler:
    def __init__(self,root='/host/proc'):
        self.root=Path(root)
        self.lock=Lock()
        self.previous=None
        self.points=deque(maxlen=120)
        self.current={}
        self.error='Waiting for host resource samples'
    def read(self):
        try:
            total,idle,cores,iowait=parse_cpu_detail((self.root/'stat').read_text())
            mem=parse_memory((self.root/'meminfo').read_text())
            load=[float(v) for v in (self.root/'loadavg').read_text().split()[:3]]
            uptime=float((self.root/'uptime').read_text().split()[0])
            if len(load)!=3 or not all(0<=v<float('inf') for v in load+[uptime]):
                raise ValueError('Invalid host counters')
            stamp=datetime.now(timezone.utc).isoformat()
            with self.lock:
                cpu=wait=None
                if self.previous:
                    dt=total-self.previous[0]
                    di=idle-self.previous[1]
                    if dt>0 and 0<=di<=dt:
                        cpu=100*(dt-di)/dt
                        if iowait is not None and self.previous[2] is not None and 0<=iowait-self.previous[2]<=dt:
                            wait=100*(iowait-self.previous[2])/dt
                self.previous=(total,idle,iowait)
                self.current={**mem,'cpu_pct':cpu,'iowait_pct':wait,'logical_cpus':cores,'load_1':load[0],
                              'load_5':load[1],'load_15':load[2],'uptime_seconds':uptime,'ts':stamp}
                self.points.append({'ts':stamp,'cpu_pct':cpu,'iowait_pct':wait,'ram_pct':mem['ram_pct'],'swap_pct':mem['swap_pct']})
                self.error=''
        except (OSError,ValueError,KeyError,IndexError,StopIteration):
            with self.lock:
                self.previous=None
                self.current={}
                self.points.clear()
                self.error='Host resource counters unavailable'
    async def run(self):
        while True:
            await asyncio.to_thread(self.read)
            await asyncio.sleep(1)
    def snapshot(self):
        with self.lock:
            return {'available':not self.error,'error':self.error,'sample_seconds':1,
                    'current':dict(self.current),'points':list(self.points)}
