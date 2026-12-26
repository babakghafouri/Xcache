import React,{useCallback,useEffect,useState} from 'react';
import {get} from './api';
import './control-center.css';

const resources=[
  {id:'resources',title:'Host resources',description:'CPU, memory and system load.'},
  {id:'network',title:'Network interfaces',description:'Measured host interface throughput.'},
  {id:'storage-io',title:'Storage I/O',description:'Read/write throughput and IOPS for one block device.'},
  {id:'cache-capacity',title:'Cache filesystem',description:'Verified capacity of the configured LANCache volume.'},
  {id:'storage-capacity',title:'Analytics filesystem',description:'ClickHouse data filesystem; separate from LANCache.'},
  {id:'collector',title:'Log collector',description:'Heartbeat, spool queue and historical replay.'},
  {id:'alerts',title:'Active alerts',description:'Current alert evaluation from observed telemetry.'},
];
const endpoints=Object.fromEntries(resources.map(item=>[item.id,item.id]));
const bytes=value=>{
  if(!Number.isFinite(Number(value)))return '—';
  const units=['B','KiB','MiB','GiB','TiB'];let n=Number(value),i=0;
  while(Math.abs(n)>=1024&&i<units.length-1){n/=1024;i++;}
  return n.toFixed(i?1:0)+' '+units[i];
};
const rate=value=>Number.isFinite(Number(value))?bytes(value)+'/s':'—';
const bitrate=value=>{if(!Number.isFinite(Number(value)))return '—';const units=['bit/s','Kbit/s','Mbit/s','Gbit/s','Tbit/s'];let n=Number(value),i=0;while(Math.abs(n)>=1000&&i<units.length-1){n/=1000;i++;}return n.toFixed(i?1:0)+' '+units[i];};
const pct=value=>Number.isFinite(Number(value))?Number(value).toFixed(1)+'%':'—';
const number=value=>Number.isFinite(Number(value))?Number(value).toLocaleString():'—';
const statusLabel=value=>({healthy:'HEALTHY',warning:'WARNING',stale:'STALE',degraded:'DEGRADED',unknown:'UNKNOWN',unavailable:'UNAVAILABLE',critical:'CRITICAL',ok:'HEALTHY'}[value]||String(value||'UNKNOWN').toUpperCase());
function Metric({label,value,detail}){return <div className="xcc-metric"><span>{label}</span><strong>{value??'—'}</strong>{detail&&<small>{detail}</small>}</div>}
function State({value}){const normalized=value==='ok'?'ok':(['healthy','available','connected'].includes(value)?'ok':(['critical','stale','degraded','warning','unavailable'].includes(value)?'bad':'unknown'));return <span className={'xcc-control-state '+normalized}>{statusLabel(value)}</span>}
function ResourceCard({item,value,error,loading}){
  const received=value!==undefined&&value!==null;
  const state=error?'unknown':!received?'unknown':value.available===false?'unavailable':value.status||'ok';
  let metrics=[];
  if(item.id==='resources'){
    const c=value?.current||{};
    metrics=[['CPU',pct(c.cpu_pct)],['RAM',pct(c.ram_pct),bytes(c.ram_used_bytes)+' / '+bytes(c.ram_total_bytes)],['Swap',pct(c.swap_pct)],['Logical CPUs',number(c.logical_cpus)],['Load 1 / 5 / 15', [c.load_1,c.load_5,c.load_15].every(Number.isFinite)?[c.load_1,c.load_5,c.load_15].map(v=>v.toFixed(2)).join(' / '):'—']];
  }else if(item.id==='network'){
    const p=value?.points?.at(-1)||{};
    metrics=[['Interface',value?.interface||'—'],['RX',bitrate(p.rx_bps)],['TX',bitrate(p.tx_bps)],['Interfaces',number(value?.interfaces?.length)]];
  }else if(item.id==='storage-io'){
    const c=value?.current||{};
    metrics=[['Device',value?.device||'—'],['Read',rate(c.read_bps)],['Write',rate(c.write_bps)],['Read / Write IOPS',Number.isFinite(c.read_iops)&&Number.isFinite(c.write_iops)?number(c.read_iops.toFixed(1))+' / '+number(c.write_iops.toFixed(1)):'—']];
  }else if(item.id==='cache-capacity'||item.id==='storage-capacity'){
    metrics=[['Used',pct(value?.used_pct)],['Total',bytes(value?.total_bytes)],['Used space',bytes(value?.used_bytes)],['Free space',bytes(value?.free_bytes)]];
  }else if(item.id==='collector'){
    metrics=[['Heartbeat age',value?.heartbeat_age_seconds==null?'—':number(value.heartbeat_age_seconds)+' s'],['Queue',value?.queue_rows==null?'—':number(value.queue_rows)+' / '+number(value.queue_limit_rows)],['Queue usage',pct(value?.queue_utilization_pct)],['Replay',value?.replay?.state||'—']];
  }else if(item.id==='alerts'){
    metrics=[['Active',number(value?.active_count)],['Critical',number(value?.critical_count)],['Warnings',number(value?.warning_count)],['Evaluated',value?.generated_at?new Date(value.generated_at).toLocaleTimeString():'—']];
  }
  const alertItems=item.id==='alerts'&&Array.isArray(value?.alerts)?value.alerts:[];
  const warnings=item.id==='collector'&&Array.isArray(value?.warnings)?value.warnings:[];
  return <section className="md-card xcc-control-card">
    <header className="md-card-header"><div><h2 className="card-title">{item.title}</h2><p className="xcc-control-sub">{item.description}</p></div><State value={state}/></header>
    <div className="md-card-body">
      {loading&&!received?<p className="dash-note">Loading…</p>:error?<p className="dash-note" role="status">{error}</p>:<>
        <div className="xcc-metrics">{metrics.map(([label,val,detail])=><Metric key={label} label={label} value={val} detail={detail}/>)}</div>
        {value?.error&&<p className="xcc-inline-warning">{value.error}</p>}
        {warnings.map((warning,i)=><p className="xcc-inline-warning" key={i}>{warning}</p>)}
        {alertItems.map(alert=><div className={'xcc-alert '+alert.severity} key={alert.id}><strong>{alert.title}</strong><span>{alert.message}</span></div>)}
        {item.id==='alerts'&&!alertItems.length&&value?.status==='ok'&&<p className="xcc-healthy-note">No active alerts in the latest evaluation.</p>}
        <details className="xcc-raw"><summary>Raw API response</summary><pre className="xcc-control-json">{JSON.stringify(value,null,2)}</pre></details>
      </>}
    </div>
  </section>;
}
export function ControlCenter(){
  const [data,setData]=useState({}),[errors,setErrors]=useState({}),[loading,setLoading]=useState(true),[refresh,setRefresh]=useState(0),[updatedAt,setUpdatedAt]=useState(null);
  const load=useCallback(async(signal)=>{
    const entries=await Promise.all(resources.map(async item=>{
      try{return [item.id,await get(endpoints[item.id],{},signal),null];}
      catch(e){return [item.id,undefined,e.name==='AbortError'?'':(e.message||'Resource unavailable.')];}
    }));
    if(signal.aborted)return;
    const next={},failed={};
    for(const [id,value,error] of entries){if(value!==undefined)next[id]=value;if(error)failed[id]=error;}
    setData(next);setErrors(failed);setLoading(false);setUpdatedAt(new Date());
  },[]);
  useEffect(()=>{
    let stopped=false,timer,controller;
    const poll=async()=>{
      controller=new AbortController();
      await load(controller.signal);
      if(!stopped)timer=setTimeout(poll,5000);
    };
    setLoading(true);poll();
    return()=>{stopped=true;clearTimeout(timer);controller?.abort();};
  },[load,refresh]);
  const responding=Object.values(data).some(value=>value!==undefined);
  return <div className="xcc-control-page">
    <section className="md-card xcc-control-hero">
      <header className="md-card-header"><div><span className="xcc-eyebrow">XCC / LOCAL CONTROL PLANE</span><h1 className="card-title">XCache Control Center</h1><p className="xcc-control-sub">Live, read-only telemetry from this XCache instance.</p></div><button type="button" onClick={()=>{setLoading(true);setRefresh(v=>v+1)}} disabled={loading}>↻ Refresh</button></header>
      <div className="md-card-body">
        <div className="xcc-control-connection"><span className={'xcc-control-dot '+(responding?'connected':'')}/><strong>{loading?'Refreshing telemetry…':responding?'Local XCache API responding':'Local XCache API unavailable'}</strong><span className="xcc-control-mode">AUTO REFRESH · 5s</span>{updatedAt&&<span className="xcc-control-updated">Updated {updatedAt.toLocaleTimeString()}</span>}</div>
        <p className="xcc-control-warning">All controls on this page are observational. Cache capacity is reported only when its mount has been explicitly configured and verified. ClickHouse storage is shown separately and must not be confused with the LANCache content volume.</p>
      </div>
    </section>
    <div className="xcc-control-grid">{resources.map(item=><ResourceCard key={item.id} item={item} value={data[item.id]} error={errors[item.id]} loading={loading}/>)}</div>
  </div>;
}
