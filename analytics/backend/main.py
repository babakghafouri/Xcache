import asyncio
import json
import os
import ipaddress
import logging
import math
from collections import OrderedDict
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Literal
from urllib.parse import urlsplit

from fastapi import Body, FastAPI, Header, HTTPException, Query, WebSocket, WebSocketDisconnect
from starlette.concurrency import run_in_threadpool
from starlette.responses import JSONResponse
from common.db import connect
from backend.geo_local import geo, summarize
from backend.network import NetworkSampler
from backend.resources import ResourceSampler
from backend.storage import StorageSampler
from backend.ip_intelligence import classify_ip, lookup_rdap
from backend.capacity import cache_capacity
from backend.dns_health import inspect_dns_listeners
from backend.collector import collector_status
from backend.appliance import router as appliance_router
from backend.ops_origins import dashboard_write_policy
from backend.alerts import (
    DEFAULT_THRESHOLDS, MAX_RESOURCE_SUSTAINED_SECONDS, PAIRS,
    evaluate_alerts, load_thresholds, load_resource_sustained_seconds,
)
from backend.alert_store import AlertStore
from contextlib import asynccontextmanager

LOG=logging.getLogger('analytics')
DNS_CATALOG_PATH = Path(__file__).resolve().parents[1] / 'dns' / 'default-domains.json'
UTC=timezone.utc
BASE='analytics.traffic FINAL'
EVENTS='ts,event_id,client_ip,subnet,method,path,http_status,bytes,cache_status,host,service,cache_id,country,region,city,asn,isp,request_time,ingest_seq'
UP="cache_status IN ('MISS','BYPASS','EXPIRED')"
HIT="cache_status = 'HIT'"
METRICS=f'''sum(bytes) AS total_bytes, sumIf(bytes,{HIT}) AS hit_bytes,
 sumIf(bytes,{UP}) AS miss_bytes, sumIf(bytes,NOT ({HIT}) AND NOT ({UP})) AS other_bytes,
 count() AS requests, countIf({HIT}) AS hit_requests, countIf({UP}) AS miss_requests,
 if(requests=0,0,100.0*hit_requests/requests) AS request_hit_ratio,
 if(total_bytes=0,0,100.0*hit_bytes/total_bytes) AS byte_hit_ratio'''
RANGES={'1m':60,'15m':900,'1h':3600,'24h':86400,'7d':604800,'30d':2592000}
STATUSES={'HIT','MISS','BYPASS','EXPIRED','STALE','UPDATING','REVALIDATED','UNKNOWN'}
GAMING_SERVICES_SQL="'Steam','Epic Games','Riot Games','PlayStation','Xbox','Blizzard','EA','Ubisoft','GOG','Nintendo'"

def window(period='24h',start=None,end=None):
    now=datetime.now(UTC)
    if period=='custom':
        if start is None or end is None or start.tzinfo is None or end.tzinfo is None:
            raise HTTPException(422,'Custom range requires start/end with timezone')
        start,end=start.astimezone(UTC),end.astimezone(UTC)
    elif period in RANGES:
        end=now; start=end-timedelta(seconds=RANGES[period])
    else: raise HTTPException(422,'Invalid period')
    seconds=(end-start).total_seconds()
    if not 0<seconds<=90*86400 or end>now+timedelta(minutes=5): raise HTTPException(422,'Range must be positive, <=90 days and not in future')
    return start,end,seconds

def fmt(d): return d.strftime('%Y-%m-%d %H:%M:%S.%f')[:-3]

def conditions(period,start,end,ip='',service='',status='',search=''):
    a,b,seconds=window(period,start,end)
    p={'start':fmt(a),'end':fmt(b)}
    w=["ts >= toDateTime64({start:String},3,'UTC')", "ts < toDateTime64({end:String},3,'UTC')"]
    if ip:
        try:
            if '/' in ip:
                network=ipaddress.ip_network(ip,strict=False)
                if network.prefixlen not in ((24,32) if network.version==4 else (64,128)): raise ValueError()
                if network.prefixlen==network.max_prefixlen: p['ip']=str(network.network_address); w.append('client_ip={ip:String}')
                else: p['ip']=str(network); w.append('subnet={ip:String}')
            else: p['ip']=str(ipaddress.ip_address(ip)); w.append('client_ip={ip:String}')
        except ValueError: raise HTTPException(422,'Invalid IP or subnet')
    if service: p['service']=service[:128]; w.append('service={service:String}')
    if status:
        if status not in STATUSES: raise HTTPException(422,'Invalid cache status')
        p['status']=status; w.append('cache_status={status:String}')
    if search:
        p['search']=search[:200]
        w.append('('+' OR '.join(f'positionCaseInsensitiveUTF8({col},{{search:String}})>0' for col in ('client_ip','subnet','host','service','cache_id','country','region','city','isp'))+' OR position(toString(asn),{search:String})>0)')
    return ' AND '.join(w),p,a,b,seconds

def live_cursor_query_sql():
    """Bound the initial cursor scan to the rolling 15-minute event window."""
    return """SELECT max(ingest_seq) AS seq FROM analytics.traffic FINAL
      WHERE ts >= toDateTime64({start:String},3,'UTC')
        AND ts < toDateTime64({end:String},3,'UTC')"""


def live_event_query_sql():
    """Read only new rows in the rolling 15-minute window using the ts primary key."""
    return f"""SELECT {EVENTS} FROM analytics.traffic FINAL
      WHERE ingest_seq>{{cursor:UInt64}}
        AND ts >= toDateTime64({{start:String}},3,'UTC')
        AND ts < toDateTime64({{end:String}},3,'UTC')
      ORDER BY ingest_seq LIMIT 500"""


def _live_matches(rows, params, start, end, seen):
    """Apply validated subscriber filters and suppress duplicate event IDs per socket."""
    matched = []
    for row in rows:
        stamp = row.get("ts")
        if isinstance(stamp, str):
            try:
                stamp = datetime.fromisoformat(stamp.strip().replace("Z", "+00:00"))
            except (TypeError, ValueError, OverflowError):
                continue
        if not isinstance(stamp, datetime):
            continue
        stamp = stamp.replace(tzinfo=UTC) if stamp.tzinfo is None else stamp.astimezone(UTC)
        if not start <= stamp < end:
            continue
        if params.get("ip") and params["ip"] not in (row.get("client_ip"), row.get("subnet")):
            continue
        if params.get("service") and row.get("service") != params["service"]:
            continue
        if params.get("status") and row.get("cache_status") != params["status"]:
            continue
        event_id = row.get("event_id")
        if event_id is not None:
            if event_id in seen:
                continue
            seen[event_id] = None
            if len(seen) > 10000:
                seen.popitem(last=False)
        matched.append(row)
    return matched


def bucket(seconds,peak=False):
    target=seconds/(3600 if peak else 500)
    return next((x for x in (1,5,10,15,30,60,120,300,600,900,1800,3600,7200,14400,86400) if x>=target),86400)

def query(sql,params=None):
    client=None
    try:
        client=connect()
        result=client.query(sql,parameters=params or {},settings={'readonly':1,'max_execution_time':20,'max_threads':4,'max_result_rows':20000,'max_memory_usage':1500000000})
        return [dict(zip(result.column_names,(v.replace(tzinfo=UTC) if isinstance(v,datetime) and v.tzinfo is None else v for v in row))) for row in result.result_rows]
    except Exception as exc:
        LOG.warning('Query failed: %s',type(exc).__name__)
        raise HTTPException(503,'Analytics database unavailable or query limit exceeded') from None
    finally:
        if client: client.close()

network=NetworkSampler()
resources=ResourceSampler()
storage_io=StorageSampler()
alert_store=AlertStore()
_saved_alert_settings=None
_alert_store_ready=False


def effective_alert_settings():
    if _saved_alert_settings is None:
        return load_thresholds(), load_resource_sustained_seconds(), "environment"
    return dict(_saved_alert_settings["thresholds"]), _saved_alert_settings["resource_sustained_seconds"], "database"


def validate_alert_settings(payload):
    current, current_seconds, _ = effective_alert_settings()
    raw = payload.get("thresholds", current)
    if not isinstance(raw, dict):
        raise HTTPException(422, "thresholds must be an object")
    thresholds = {}
    for key in DEFAULT_THRESHOLDS:
        try:
            value = float(raw.get(key, current[key]))
        except (TypeError, ValueError, OverflowError):
            raise HTTPException(422, f"{key} must be a number") from None
        if not math.isfinite(value) or not 0 <= value <= 100:
            raise HTTPException(422, f"{key} must be between 0 and 100")
        thresholds[key] = value
    for warning_key, critical_key in PAIRS:
        if thresholds[warning_key] >= thresholds[critical_key]:
            raise HTTPException(422, f"{warning_key} must be lower than {critical_key}")
    raw_seconds = payload.get("resource_sustained_seconds", current_seconds)
    if isinstance(raw_seconds, bool):
        raise HTTPException(422, "resource_sustained_seconds must be an integer")
    try:
        numeric_seconds = float(raw_seconds)
    except (TypeError, ValueError, OverflowError):
        raise HTTPException(422, "resource_sustained_seconds must be an integer") from None
    if not math.isfinite(numeric_seconds) or not numeric_seconds.is_integer():
        raise HTTPException(422, "resource_sustained_seconds must be an integer")
    seconds = int(numeric_seconds)
    if not 1 <= seconds <= MAX_RESOURCE_SUSTAINED_SECONDS:
        raise HTTPException(422, f"resource_sustained_seconds must be between 1 and {MAX_RESOURCE_SUSTAINED_SECONDS}")
    return thresholds, seconds


async def alert_history_loop():
    try:
        active = await run_in_threadpool(alert_store.load_active)
    except Exception as exc:
        LOG.warning("Alert history state could not be loaded: %s", type(exc).__name__)
        active = {}
    while True:
        try:
            snapshot = await run_in_threadpool(alerts_stats)
            current = {item["id"]: item for item in snapshot["alerts"]}
            transitions = []
            for alert_id, item in current.items():
                previous = active.get(alert_id)
                if previous is None:
                    transition = "opened"
                elif previous.get("severity") != item.get("severity"):
                    transition = "severity_changed"
                else:
                    continue
                transitions.append({**item, "id": alert_id, "transition": transition, "state": "active"})
            for alert_id, previous in active.items():
                if alert_id not in current:
                    transitions.append({
                        "id": alert_id, "transition": "resolved", "state": "resolved",
                        "severity": previous.get("severity", "warning"),
                        "title": previous.get("title", ""),
                        "message": previous.get("message", ""),
                        "metric": previous.get("metric", ""),
                        "value": previous.get("value"),
                        "threshold": previous.get("threshold"),
                    })
            if transitions:
                await run_in_threadpool(alert_store.write_transitions, transitions)
            active = current
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            LOG.warning("Alert history sample failed: %s", type(exc).__name__)
        await asyncio.sleep(10)


@asynccontextmanager
async def lifespan(app):
    global _saved_alert_settings, _alert_store_ready
    try:
        await run_in_threadpool(alert_store.ensure_schema)
        saved = await run_in_threadpool(alert_store.load_settings)
        if saved:
            base = load_thresholds()
            thresholds = {key: float(saved.get(key, value)) for key, value in base.items()}
            for warning_key, critical_key in PAIRS:
                if not (math.isfinite(thresholds[warning_key]) and math.isfinite(thresholds[critical_key])
                        and 0 <= thresholds[warning_key] < thresholds[critical_key] <= 100):
                    thresholds[warning_key] = base[warning_key]
                    thresholds[critical_key] = base[critical_key]
            try:
                seconds = int(saved.get("resource_sustained_seconds", load_resource_sustained_seconds()))
            except (TypeError, ValueError, OverflowError):
                seconds = load_resource_sustained_seconds()
            if not 1 <= seconds <= MAX_RESOURCE_SUSTAINED_SECONDS:
                seconds = load_resource_sustained_seconds()
            _saved_alert_settings = {"thresholds": thresholds, "resource_sustained_seconds": seconds}
        _alert_store_ready = True
    except Exception as exc:
        LOG.warning("Persistent alert storage unavailable; using environment thresholds: %s", type(exc).__name__)
        _alert_store_ready = False
    tasks=[asyncio.create_task(sampler.run()) for sampler in (network,resources,storage_io)]
    if _alert_store_ready:
        tasks.append(asyncio.create_task(alert_history_loop()))
    try:
        yield
    finally:
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks,return_exceptions=True)

app=FastAPI(title='XCache Analytics',version='1.0.0',docs_url=None,redoc_url=None,openapi_url=None,lifespan=lifespan)
app.include_router(appliance_router)


@app.middleware("http")
async def management_write_boundary(request, call_next):
    # Alert settings are the only non-agent mutation. Private HTTP remains
    # read-only, even for an authenticated operator. No forwarded scheme trust.
    if request.method == "PUT" and request.url.path == "/api/settings/alerts":
        try:
            dashboard_write_policy(request.headers, os.getenv("XCACHE_OPS_ORIGIN", ""),
                                   os.getenv("XCACHE_OPS_ORIGINS", ""))
        except ValueError:
            return JSONResponse({"detail": "Secure same-origin management write required"}, status_code=403)
    return await call_next(request)



@app.get('/api/dns/catalog')
def dns_catalog_stats():
    """Expose verified static DNS source metadata without implying a running engine."""
    unavailable = {
        "available": False, "state": "unavailable", "enabled": False,
        "mode": "unknown", "domain_catalog": None, "xcc_profile": {
            "state": "unavailable", "expected_domains": 131, "verified_domains": None,
        },
        "last_sync": None, "last_success": None, "stale": None,
        "upstream": None, "cache_target": None, "last_error": "CatalogSnapshotUnavailable",
        "dry_run_available": False, "apply_allowed": False, "revert_available": False,
    }
    try:
        catalog = json.loads(DNS_CATALOG_PATH.read_text(encoding="utf-8"))
        zones, records = catalog["zones"], catalog["records"]
        zone_names = [item["name"] for item in zones]
        record_names = [item if isinstance(item, str) else item["name"] for item in records]
        source_hash = catalog["source_sha256"]
        if (
            catalog.get("schema_version") != 1
            or catalog.get("zone_count") != 346 or len(zones) != 346
            or len(set(zone_names)) != 346
            or catalog.get("record_count") != 347 or len(records) != 347
            or len(set(record_names)) != 347
            or catalog.get("orphan_records") != ["pdn.sharezilla.ir"]
            or not isinstance(source_hash, str) or len(source_hash) != 64
            or any(ch not in "0123456789abcdef" for ch in source_hash.lower())
        ):
            raise ValueError("DNS source snapshot does not match its verified manifest")
    except (OSError, UnicodeError, ValueError, KeyError, TypeError):
        LOG.warning("DNS catalog snapshot unavailable or invalid")
        return unavailable

    configured_mode = os.getenv("DNS_MODE", "").strip().lower()
    mode = configured_mode if configured_mode in {"internal", "external"} else "unknown"
    return {
        "available": True,
        "state": "not_configured",
        "enabled": False,
        "mode": mode,
        "domain_catalog": {
            "source": "default_unbound_snapshot",
            "source_file": catalog["source_file"],
            "source_sha256": source_hash,
            "unique_local_zones": len(zone_names),
            "unique_local_data": len(record_names),
            "orphan_local_data": catalog["orphan_records"],
        },
        "xcc_profile": {
            "state": "unavailable",
            "expected_domains": 131,
            "verified_domains": None,
        },
        "upstream": None,
        "cache_target": None,
        "last_sync": None,
        "last_success": None,
        "stale": None,
        "last_error": None,
        "dry_run_available": False,
        "apply_allowed": False,
        "revert_available": False,
    }


@app.get('/api/dns/listeners')
def dns_listener_stats():
    """Read-only port-53 snapshot; unavailable procfs remains unknown."""
    return inspect_dns_listeners(os.getenv("DNS_PROC_ROOT", "/host/proc"))

@app.get('/api/network')
def network_stats(interface:str=Query('',max_length=128),scope:Literal['host','appliance']='host'):
    return network.appliance_snapshot() if scope=='appliance' else network.snapshot(interface)

@app.get('/api/resources')
def resource_stats():
    return resources.snapshot()

@app.get('/api/storage-io')
def storage_stats(device:str=Query('',max_length=128),scope:Literal['host','appliance']='host'):
    return storage_io.appliance_snapshot() if scope=='appliance' else storage_io.snapshot(device)

@app.get('/api/cache-capacity')
def cache_capacity_stats():
    return cache_capacity(configured=os.getenv('CACHE_CAPACITY_CONFIGURED','')=='true')

@app.get('/api/collector')
def collector_stats():
    return collector_status()

@app.get('/api/alerts')
def alerts_stats():
    thresholds, sustained_seconds, source = effective_alert_settings()
    result = evaluate_alerts(
        collector=collector_status(),
        cache_capacity=cache_capacity(configured=os.getenv('CACHE_CAPACITY_CONFIGURED','')=='true'),
        storage_capacity=storage_capacity(),
        resources=resources.snapshot(),
        thresholds=thresholds,
        resource_sustained_seconds=sustained_seconds,
    )
    result["settings_source"] = source
    return result


@app.get('/api/settings/alerts')
def get_alert_settings():
    thresholds, sustained_seconds, source = effective_alert_settings()
    return {"thresholds": thresholds, "resource_sustained_seconds": sustained_seconds, "source": source}


@app.put('/api/settings/alerts')
def put_alert_settings(payload: dict = Body(...)):
    global _saved_alert_settings
    thresholds, sustained_seconds = validate_alert_settings(payload)
    if not _alert_store_ready:
        raise HTTPException(503, "Persistent alert settings are unavailable")
    values = {**thresholds, "resource_sustained_seconds": sustained_seconds}
    try:
        alert_store.save_settings(values)
    except Exception as exc:
        LOG.warning("Alert settings could not be saved: %s", type(exc).__name__)
        raise HTTPException(503, "Alert settings could not be saved") from None
    _saved_alert_settings = {"thresholds": thresholds, "resource_sustained_seconds": sustained_seconds}
    return {"thresholds": thresholds, "resource_sustained_seconds": sustained_seconds, "source": "database"}


@app.get('/api/alerts/history')
def alert_history(limit: int = Query(100, ge=1, le=200)):
    if not _alert_store_ready:
        raise HTTPException(503, "Persistent alert history is unavailable")
    try:
        return {"items": alert_store.read_history(limit)}
    except Exception as exc:
        LOG.warning("Alert history could not be read: %s", type(exc).__name__)
        raise HTTPException(503, "Alert history is unavailable") from None

@app.get('/api/storage-capacity')
def storage_capacity():
    scope = 'clickhouse_data_filesystem'
    unavailable = {'available': False, 'scope': scope}
    try:
        # The bundled ClickHouse config uses its local default disk for analytics.
        rows = query("SELECT total_space, free_space FROM system.disks WHERE name = 'default' LIMIT 1")
        if not rows:
            return unavailable
        total, free = rows[0]['total_space'], rows[0]['free_space']
        if not (0 < total < 2**64 - 1 and 0 <= free <= total):
            return unavailable
    except HTTPException as exc:
        if exc.status_code != 503:
            raise
        return unavailable
    used = total - free
    return {'available': True, 'scope': scope, 'total_bytes': total, 'free_bytes': free,
            'used_bytes': used, 'used_pct': 100 * used / total}

@app.get('/health')
def health():
    query('SELECT 1'); return {'status':'ok'}


@app.get('/api/assistant/context')
def assistant_context(period: str = '1h'):
    from backend.assistant import aggregate, config
    if period not in ('15m', '1h', '24h'):
        raise HTTPException(422, 'Invalid assistant range')
    w,p,a,b,_=conditions(period,None,None)
    total=query(f'''SELECT {METRICS}, countIf(http_status>=400 AND http_status<500) AS errors_4xx,
        countIf(http_status>=500 AND http_status<600) AS errors_5xx FROM {BASE} WHERE {w}''',p)[0]
    top=query(f'''SELECT service,{METRICS}, countIf(http_status>=400 AND http_status<500) AS errors_4xx,
        countIf(http_status>=500 AND http_status<600) AS errors_5xx FROM {BASE}
        WHERE {w} GROUP BY service ORDER BY total_bytes DESC LIMIT 15''',p)
    return {'configured':bool(config()[0]), 'context':aggregate(total,top,resources.snapshot(),period,a,b)}

@app.post('/api/assistant/ask')
def assistant_ask(payload: dict = Body(...), x_xcache_ai: str | None = Header(default=None)):
    from backend.assistant import ask, config, validate_question, AssistantError
    if x_xcache_ai != '1' or payload.get('consent') is not True:
        raise HTTPException(403, 'Explicit consent required to send aggregate data to OpenAI')
    if not config()[0]:
        raise HTTPException(503, 'OpenAI API key is not configured')
    try:
        question=validate_question(payload.get('question'))
        context=assistant_context(payload.get('period','1h'))['context']
        return {'answer':ask(question,context), 'period':context['period'],
                'start':context['start'], 'end':context['end']}
    except AssistantError as exc:
        raise HTTPException(400,str(exc)) from None

@app.get('/api/kpi')
def kpi(period:str='24h',start:datetime|None=None,end:datetime|None=None):
    w,p,a,b,s=conditions(period,start,end); step=bucket(s,True)
    p['step']=step
    r=query(f'SELECT {METRICS}, uniqExact(client_ip) AS unique_ips, max(ts) AS last_request_at FROM {BASE} WHERE {w}',p)[0]
    peak=query(f'''SELECT max(rate) AS peak_bps FROM (SELECT intDiv(toUnixTimestamp(ts),{{step:UInt32}}) AS t,
        sum(bytes)*8.0/{{step:UInt32}} AS rate FROM {BASE} WHERE {w} GROUP BY t)''',p)[0]
    return {**r,**peak,'peak_bucket_seconds':step,'start':a,'end':b}

@app.get('/api/timeseries')
def timeseries(period:str='24h',start:datetime|None=None,end:datetime|None=None):
    w,p,a,b,s=conditions(period,start,end); step=bucket(s); p['step']=step
    rows=query(f'''SELECT intDiv(toUnixTimestamp(ts),{{step:UInt32}})*{{step:UInt32}} AS epoch,
        sumIf(bytes,{HIT}) AS hit_bytes,sumIf(bytes,{UP}) AS miss_bytes,
        sumIf(bytes,NOT ({HIT}) AND NOT ({UP})) AS other_bytes FROM {BASE} WHERE {w} GROUP BY epoch ORDER BY epoch''',p)
    by={r['epoch']:r for r in rows}; first=int(a.timestamp())//step*step; last=int((b.timestamp()-0.001)//step)*step
    points=[]
    for t in range(first,last+1,step):
        r=by.get(t,{}); points.append({'ts':datetime.fromtimestamp(t,UTC),**{k:r.get(k,0)*8.0/step for k in ('hit_bytes','miss_bytes','other_bytes')}})
    # Explicit names for rates, not byte totals.
    return {'bucket_seconds':step,'points':[{'ts':r['ts'],'hit_bps':r['hit_bytes'],'miss_bps':r['miss_bytes'],'other_bps':r['other_bytes']} for r in points]}

@app.get('/api/services')
def services(period:str='24h',start:datetime|None=None,end:datetime|None=None):
    w,p,*_=conditions(period,start,end)
    return query(f'SELECT service,{METRICS},uniqExact(client_ip) AS unique_ips,topK(1)(client_ip) AS top_ips FROM {BASE} WHERE {w} GROUP BY service ORDER BY total_bytes DESC LIMIT 200',p)

@app.get('/api/domains')
def domains(period:str='24h',start:datetime|None=None,end:datetime|None=None,service:str=''):
    # Same bounded primary-key time filter and parameterized exact service filter
    # as the rest of the analytics. Return domain groups, never client IPs or paths.
    w,p,*_=conditions(period,start,end,service=service)
    return query(f'''SELECT host,{METRICS} FROM {BASE} WHERE {w}
        GROUP BY host ORDER BY total_bytes DESC,host LIMIT 100''',p)

@app.get('/api/cdns')
def cdns(period:str='24h',start:datetime|None=None,end:datetime|None=None):
    w,p,*_=conditions(period,start,end)
    return query(f'''SELECT service,host,{METRICS},uniqExact(client_ip) AS unique_ips
        FROM {BASE} WHERE {w} AND service IN ({GAMING_SERVICES_SQL})
        GROUP BY service,host ORDER BY total_bytes DESC LIMIT 200''',p)

@app.get('/api/service-series')
def service_series(period:str='24h',start:datetime|None=None,end:datetime|None=None):
    w,p,a,b,s=conditions(period,start,end)
    step=max(1,int(s/60)+1); p['step']=step
    rows=query(f"""SELECT service,intDiv(toUnixTimestamp(ts),{{step:UInt32}}) AS slot,sum(bytes) AS total
        FROM {BASE} WHERE {w} AND service IN
        (SELECT service FROM {BASE} WHERE {w} GROUP BY service ORDER BY sum(bytes) DESC LIMIT 12)
        GROUP BY service,slot ORDER BY slot""",p)
    first=int(a.timestamp())//step; last=int((b.timestamp()-0.001)//step)
    series={}
    for r in rows:
        series.setdefault(r['service'],[0]*(last-first+1))[r['slot']-first]=r['total']
    return {'bucket_seconds':step,'series':series}

@app.get('/api/geography')
def geography(period:str='24h',start:datetime|None=None,end:datetime|None=None):
    w,p,*_=conditions(period,start,end)
    data = query(f'''SELECT client_ip, argMax(country,ts) AS country, argMax(region,ts) AS region,
      argMax(city,ts) AS city, argMax(asn,ts) AS asn, argMax(isp,ts) AS isp, {METRICS}
      FROM {BASE} WHERE {w} GROUP BY client_ip ORDER BY total_bytes DESC LIMIT 15001''',p)
    rows = summarize(data[:15000])
    if rows:
        rows[0]['limited'] = len(data) > 15000
    return rows


@app.get('/api/network-intelligence/sources')
def geo_sources():
    return {'sources': geo.sources, 'external_rdap': os.getenv('XCA_RDAP_ENABLED','false').lower() in ('true','1','yes')}

@app.get('/api/network-intelligence/ip')
async def network_intelligence_ip(ip: str, period: str = '24h', start: datetime | None = None, end: datetime | None = None):
    """Authenticated dashboard detail: classify an IP and summarize only observed cache logs."""
    classification = classify_ip(ip)
    if not classification['valid']:
        raise HTTPException(422, 'Invalid IP address')
    w, p, *_ = conditions(period, start, end, classification['ip'])
    observed = await run_in_threadpool(query, f'''SELECT any(country) AS country, any(region) AS region,
        any(city) AS city, any(asn) AS asn, any(isp) AS isp, {METRICS},
        min(ts) AS first_seen, max(ts) AS last_seen, uniqExact(cache_id) AS cache_nodes
        FROM {BASE} WHERE {w} GROUP BY client_ip LIMIT 1''', p)
    rdap = await run_in_threadpool(lookup_rdap, classification['ip'])
    return {
        'classification': classification,
        'local': geo.lookup(classification['ip']),
        'observed_cache_traffic': observed[0] if observed else None,
        'rdap': rdap,
        'geography_note': 'GeoIP values are approximate and reflect locally enriched cache-log observations only.',
        'privacy_note': 'No client IP is sent to an external service unless RDAP is explicitly enabled by the administrator.',
    }


@app.get('/api/users')
def users(period:str='24h',start:datetime|None=None,end:datetime|None=None,group:str='ip',search:str='',ip:str='',service:str='',status:str='',limit:int=Query(50,ge=1,le=200),offset:int=Query(0,ge=0,le=100000)):
    if group not in ('ip','subnet'): raise HTTPException(422,'Invalid grouping')
    w,p,*_=conditions(period,start,end,ip,service,status,search); p.update(limit=limit+1,offset=offset)
    key='client_ip' if group=='ip' else 'subnet'
    rows=query(f'''SELECT {key} AS user_key,{METRICS},uniqExact(client_ip) AS unique_ips,
        topK(3)(host) AS hosts,topK(3)(service) AS services,topK(3)(cache_id) AS cache_ids,
        topK(3)(concat(country,' / ',region,' / ',city)) AS locations,
        topK(3)(concat(isp,' / AS',toString(asn))) AS providers,max(ts) AS last_seen
        FROM {BASE} WHERE {w} GROUP BY user_key ORDER BY total_bytes DESC,user_key LIMIT {{limit:UInt32}} OFFSET {{offset:UInt32}}''',p)
    return {'items':rows[:limit],'has_more':len(rows)>limit}


@app.get('/api/users/detail')
def detail(ip:str,period:str='24h',start:datetime|None=None,end:datetime|None=None,limit:int=Query(100,ge=1,le=500),offset:int=Query(0,ge=0,le=100000)):
    w,p,*_=conditions(period,start,end,ip); p.update(limit=limit+1,offset=offset)
    rows=query(f'SELECT {EVENTS} FROM {BASE} WHERE {w} ORDER BY ts DESC,event_id DESC LIMIT {{limit:UInt32}} OFFSET {{offset:UInt32}}',p)
    return {'items':rows[:limit],'has_more':len(rows)>limit}

@app.get('/api/users/sessions')
def sessions(ip:str,period:str='24h',start:datetime|None=None,end:datetime|None=None):
    w,p,*_=conditions(period,start,end,ip)
    return query(f'''WITH ordered AS (SELECT client_ip,ts,event_id,bytes,cache_status,
      lagInFrame(ts,1,ts) OVER (PARTITION BY client_ip ORDER BY ts,event_id ROWS BETWEEN UNBOUNDED PRECEDING AND CURRENT ROW) AS prev
      FROM {BASE} WHERE {w}), marked AS (SELECT *,sum(if(dateDiff('second',prev,ts)>1800,1,0)) OVER
      (PARTITION BY client_ip ORDER BY ts,event_id ROWS BETWEEN UNBOUNDED PRECEDING AND CURRENT ROW) AS session_id FROM ordered)
      SELECT client_ip,session_id,min(ts) AS started,max(ts) AS ended,{METRICS} FROM marked
      GROUP BY client_ip,session_id ORDER BY ended DESC LIMIT 200''',p)

@app.websocket('/api/live')
async def live(ws:WebSocket):
    origin=ws.headers.get('origin',''); host=ws.headers.get('host','')
    if not origin or urlsplit(origin).scheme not in ('http','https') or urlsplit(origin).netloc.lower()!=host.lower():
        LOG.warning('Rejected live WebSocket Origin: origin=%r host=%r', origin, host)
        await ws.close(code=1008); return
    ip=ws.query_params.get('ip',''); service=ws.query_params.get('service',''); status=ws.query_params.get('status','')
    try:
        # Reuse validated subscriber filters; the rolling event-time window is refreshed below.
        _,p,*_=conditions('15m',None,None,ip,service,status)
        p.pop('start'); p.pop('end')
        # Refresh the rolling time window on each poll; keep validated filters.
    except HTTPException:
        await ws.close(code=1008); return
    await ws.accept()
    from fastapi.encoders import jsonable_encoder
    try:
        live_start,live_end,_=window('15m')
        range_params={'start':fmt(live_start),'end':fmt(live_end)}
        cursor=(await run_in_threadpool(query,live_cursor_query_sql(),range_params))[0]['seq'] or 0
        seen=OrderedDict()
        await ws.send_json({'type':'ready'})
        while True:
            live_start,live_end,_=window('15m')
            range_params={'start':fmt(live_start),'end':fmt(live_end)}
            rows=await run_in_threadpool(query,live_event_query_sql(),{**range_params,'cursor':cursor})
            if rows:
                cursor=max(r['ingest_seq'] for r in rows)
                matched=_live_matches(rows,p,live_start,live_end,seen)
                if matched: await ws.send_json(jsonable_encoder({'type':'events','items':matched}))
            try:
                message=await asyncio.wait_for(ws.receive(),timeout=.05 if len(rows)==500 else 1)
                if message['type']=='websocket.disconnect': break
            except asyncio.TimeoutError: pass
    except (WebSocketDisconnect,RuntimeError): pass
    except Exception:
        try: await ws.close(code=1011)
        except RuntimeError: pass


def telemetry_payload(interface='', device='', include_history=True, scope='host'):
    """Return one initial history frame or a compact one-second telemetry delta."""
    snapshots = {
        'network': network.appliance_snapshot() if scope in ('appliance','primary-network') else network.snapshot(interface),
        'resources': resources.snapshot(),
        'storage': storage_io.appliance_snapshot() if scope=='appliance' else storage_io.snapshot(device),
    }
    if include_history:
        return snapshots
    compact = {}
    for name, snapshot in snapshots.items():
        points = snapshot.pop('points', [])
        compact[name] = {**snapshot, 'point': points[-1] if points else None}
    return compact


@app.websocket('/api/telemetry')
async def telemetry(ws: WebSocket):
    origin = ws.headers.get('origin', '')
    host = ws.headers.get('host', '')
    if not origin or urlsplit(origin).scheme not in ('http', 'https') or urlsplit(origin).netloc.lower() != host.lower():
        LOG.warning('Rejected telemetry WebSocket Origin: origin=%r host=%r', origin, host)
        await ws.close(code=1008)
        return
    interface = ws.query_params.get('interface', '')[:128]
    device = ws.query_params.get('device', '')[:128]
    scope = ws.query_params.get('scope', 'host')
    if scope not in ('host','appliance','primary-network'):
        await ws.close(code=1008)
        return
    await ws.accept()
    from fastapi.encoders import jsonable_encoder
    try:
        await ws.send_json(jsonable_encoder({'type': 'ready', **telemetry_payload(interface, device, True, scope)}))
        while True:
            await asyncio.sleep(1)
            await ws.send_json(jsonable_encoder({'type': 'sample', **telemetry_payload(interface, device, False, scope)}))
    except (WebSocketDisconnect, RuntimeError):
        pass
