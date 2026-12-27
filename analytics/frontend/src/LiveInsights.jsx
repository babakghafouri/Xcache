import React,{useEffect,useState} from 'react';
import {useData} from './ui';
import {Metric} from './Shell';
import {useNetworkTelemetry,useResourcesTelemetry,useStorageTelemetry} from './Telemetry';
import {deliveredSavings,trafficNodes,pressure,freshPoint,observedRates,capacityStatus,finite} from './insightsModel';

const nf=new Intl.NumberFormat('en-US',{maximumFractionDigits:1});
const format=(v,units)=>{if(!finite(v))return '—';let i=0;while(v>=1000&&i<units.length-1){v/=1000;i++}return nf.format(v)+' '+units[i]};
const bytes=v=>format(v,['B','KB','MB','GB','TB','PB']);
const rate=v=>format(v,['bps','Kbps','Mbps','Gbps','Tbps']);
const diskRate=v=>format(v,['B/s','KB/s','MB/s','GB/s']);
const pct=v=>finite(v)?nf.format(v)+'%':'—';
const ms=v=>finite(v)?nf.format(v)+' ms':'—';
const count=v=>finite(v)?nf.format(v):'—';
const cacheKinds=[['hit','HIT','--accent-tx'],['miss','MISS+','--accent-rx'],['other','Other','--accent-alt']];

function StateChip({tone,label}){
 return <span className={'ops-state ops-tone-'+tone}><span aria-hidden="true">{tone==='neutral'?'?':tone==='transition'?'◷':tone==='danger'?'!':'●'}</span> {label}</span>;
}
function Notice({state,empty,label}){
 if(state.error)return <p className="au-note" role="alert">{label} unavailable. Retry with Refresh.</p>;
 if(state.loading||state.data==null)return <p className="au-empty" role="status">Reading {label.toLowerCase()}…</p>;
 return empty?<p role="status" className="au-empty">No recorded traffic in this selection.</p>:null;
}
function SplitBar({row}){
 if(!row||row.total<=0||row.hit===null)return null;
 return <div className="insight-split" role="img" aria-label={cacheKinds.map(([k,label])=>label+' '+bytes(row[k])).join(', ')}>
  {cacheKinds.map(([k,label,color])=><span key={k} style={{width:100*row[k]/row.total+'%',background:'var('+color+')'}}/>)}
 </div>;
}
function TrafficRing({totals}){
 const radius=72,circ=2*Math.PI*radius;
 let offset=0;
 return <div className="insight-traffic-ring">
  <svg viewBox="0 0 180 180" role="img" aria-label={totals?.hit===null||!totals?'Response byte distribution unavailable':cacheKinds.map(([k,label])=>label+' '+bytes(totals[k])).join(', ')}>
   <circle cx="90" cy="90" r={radius} fill="none" stroke="var(--border)" strokeWidth="17"/>
   {totals?.total>0&&totals.hit!==null&&cacheKinds.map(([key,label,color])=>{
    const len=circ*totals[key]/totals.total,start=offset;offset+=len;
    return len>0?<circle key={key} cx="90" cy="90" r={radius} fill="none" stroke={'var('+color+')'} strokeWidth="17" strokeDasharray={len+' '+circ} strokeDashoffset={-start} transform="rotate(-90 90 90)"/>:null;
   })}
  </svg>
  <div className="insight-ring-caption"><strong>{pct(totals?.hitShare)}</strong><small>Byte HIT ratio</small></div>
 </div>;
}
function TrafficNode({row,peak,selected,onPick}){
 const body=<><div className="insight-node-header"><strong>{row.name}</strong><b>{bytes(row.total)}</b></div>
  <span className="insight-node-track"><span style={{width:(peak?100*row.total/peak:0)+'%'}}/></span>
  <SplitBar row={row}/>
  <div className="insight-node-values"><span className="au-tx">HIT {bytes(row.hit)}</span><span className="au-rx">MISS+ {bytes(row.miss)}</span><span>Other {bytes(row.other)}</span></div></>;
 return onPick?<button className={'insight-node '+(selected?'is-selected':'')} type="button" aria-pressed={selected} onClick={onPick}>{body}</button>:<article className="insight-node">{body}</article>;
}
function DomainNodes({params,refresh,poll,service}){
 const state=useData('domains',{...params,service:service??''},refresh,true,poll);
 const nodes=!state.error?trafficNodes(state.data,'host'):[],peak=nodes[0]?.total;
 return <><Notice state={state} label="Domain analytics" empty={!nodes.length}/><div className="insight-node-grid">
  {nodes.map(row=><TrafficNode key={row.rawName} row={row} peak={peak}/>)}
 </div><p className="dash-note">Top 12 of up to 100 HTTP hostname groups, not a DNS inventory. No client addresses or URL paths are displayed.</p></>;
}
function PressureCard({title,state,threshold,detail,foot}){
 return <article className={'insight-pressure-card ops-tone-'+state.tone}><header><h3>{title}</h3><StateChip {...state}/></header>
  <strong className="insight-pressure-value">{pct(state.value)}</strong>
  {state.value!==null&&<div className="proto-track" role="meter" aria-label={title} aria-valuemin={0} aria-valuemax={100} aria-valuenow={Math.min(100,state.value)}><span className="proto-fill" style={{width:Math.min(100,state.value)+'%',background:'var(--ops-tone)'}}/></div>}
  <p>{detail}</p><small>{threshold}</small>{foot&&<small>{foot}</small>}
 </article>;
}
function HostPressure({auto,refresh}){
 const cpu=useResourcesTelemetry(),storage=useStorageTelemetry(),network=useNetworkTelemetry();
 const [now,setNow]=useState(Date.now());
 useEffect(()=>{setNow(Date.now());if(!auto)return;const timer=setInterval(()=>setNow(Date.now()),2000);return()=>clearInterval(timer)},[auto]);
 const clock=Math.max(now,Date.now());
 const cache=useData('cache-capacity',{},refresh,true,auto?5000:0);
 const system=freshPoint(cpu,clock,auto),disk=freshPoint(storage,clock,auto);
 const net=observedRates(network,['rx_bps','tx_bps'],clock,auto),io=observedRates(storage,['read_bps','write_bps'],clock,auto);
 const selectedDisk=storage.data?.device||'',selectedNet=network.data?.interface||'';
 const diskPressure=pressure(storage,'busy_pct',85,clock,auto);
 const cacheState=auto?capacityStatus(cache):{label:"Paused",tone:"neutral",value:null};
 return <section className="md-card insight-panel"><header className="md-card-header"><h2 className="card-title">Bottleneck diagnostics</h2><span className="md-range-note">{auto?'Host samples · independent of selected HTTP range':'Host sampling paused'}</span></header>
  <div className="md-card-body">
   <p className="dash-note">Screening indicators, not proof of a performance bottleneck. A high sample becomes sustained pressure only after 10 contiguous seconds above the shown threshold. These diagnostic thresholds do not replace configured alerts.</p>
   <div className="insight-pressure-grid">
    <PressureCard title="CPU execution" state={pressure(cpu,'cpu_pct',85,clock,auto)} threshold="Screening threshold: 85%" detail="CPU time excluding idle and I/O wait" foot={'Logical CPUs: '+count(system?.logical_cpus)}/>
    <PressureCard title="Memory pressure" state={pressure(cpu,'ram_pct',90,clock,auto)} threshold="Screening threshold: 90%" detail={'RAM used: '+bytes(system?.ram_used_bytes)+' / '+bytes(system?.ram_total_bytes)} foot={'Available: '+bytes(system?.ram_available_bytes)+' · Linux reclaimable cache remains available'}/>
    <PressureCard title="I/O wait" state={pressure(cpu,'iowait_pct',10,clock,auto)} threshold="Screening threshold: 10%" detail="CPU accounting time waiting on I/O" foot="High wait can indicate I/O pressure, not a specific disk fault."/>
    <PressureCard title={'Block-device busy'+(selectedDisk?' · '+selectedDisk:'')} state={diskPressure} threshold="Screening threshold: 85%" detail={'Read '+diskRate(io.values[0])+' · Write '+diskRate(io.values[1])} foot={'Average completed I/O: read '+ms(disk?.read_await_ms)+' / write '+ms(disk?.write_await_ms)+'; busy time is not throughput capacity.'}/>
    <article className={'insight-pressure-card ops-tone-'+net.tone}><header><h3>Network interface</h3><StateChip {...net}/></header>
     <label className="field"><span>Observed interface</span><select value={network.interface||''} onChange={e=>network.setInterface(e.target.value)}>
      <option value="">Automatic{selectedNet?' · '+selectedNet:''}</option>{network.interface&&!(network.data?.interfaces||[]).includes(network.interface)&&<option value={network.interface}>{network.interface} · unavailable</option>}{(network.data?.interfaces||[]).map(name=><option key={name}>{name}</option>)}
     </select></label><div className="insight-rate-pair"><span>↓ RX <strong>{rate(net.values[0])}</strong></span><span>↑ TX <strong>{rate(net.values[1])}</strong></span></div>
     {selectedNet&&<small>Actually sampled: {selectedNet}</small>}<small>Link speed/utilization unknown; rates are measured host-interface counters, not ISP link capacity.</small>
    </article>
    <PressureCard title="Cache filesystem capacity" state={cacheState} threshold="Space threshold: 85% · low free space: 95%" detail={'Available '+bytes(cache.data?.available&&!cache.error?cache.data.free_bytes:null)+' of '+bytes(cache.data?.available&&!cache.error?cache.data.total_bytes:null)} foot={auto?'Capacity snapshots every 5s; includes all files on the mounted filesystem.':'Last capacity snapshot; host sampling paused.'}/>
   </div>
   <label className="field insight-device"><span>Observed block device (select the actual cache disk)</span><select value={storage.device||''} onChange={e=>storage.setDevice(e.target.value)}>
    <option value="">Automatic{selectedDisk?' · '+selectedDisk:''}</option>{storage.device&&!(storage.data?.devices||[]).some(d=>d.name===storage.device)&&<option value={storage.device}>{storage.device} · unavailable</option>}{(storage.data?.devices||[]).map(d=><option key={d.name} value={d.name}>{d.name} ({d.major}:{d.minor})</option>)}
   </select></label>
   <p className="dash-note">Selected device and interface are samples of the Linux host, not necessarily the cache's dedicated physical disk or NIC. Missing, stale, paused or reset counters are Unknown; no link saturation is inferred.</p>
  </div></section>;
}
export function LiveInsights({params,refresh,poll,auto,onNavigate}){
 // Grouped FINAL queries are deliberately slower than the 1s host stream and
 // increasingly conservative over long historical intervals.
 const insightPoll=poll?Math.max(poll,['7d','30d'].includes(params.period)?60000:params.period==='24h'?30000:15000):0;
 const kpi=useData('kpi',params,refresh,true,insightPoll),services=useData('services',params,refresh,true,insightPoll);
 const [selected,setSelected]=useState(null);
 const totals=!kpi.error?deliveredSavings(kpi.data):null;
 const nodes=!services.error?trafficNodes(services.data,'service'):[],peak=nodes[0]?.total;
 const usableSelection=selected&&nodes.some(n=>n.rawName===selected)?selected:null;
 return <div className="md-main apps-page live-insights">
  <section className="md-card insight-panel"><header className="md-card-header"><div className="md-heading"><h2 className="card-title">XCache Live Map</h2><span className="md-range-note">{insightPoll?'Refreshing every '+insightPoll/1000+'s':'Snapshot'}</span></div><div className="md-actions"><button onClick={()=>onNavigate('apps')}>Apps Usage</button><button onClick={()=>onNavigate('live')}>Live logs</button></div></header>
   <div className="md-card-body"><Notice state={kpi} label="HTTP analytics" empty={totals?.total===0}/>
    <div className="insight-flow"><div className="insight-flow-start"><span>HTTP requests logged</span><strong>{count(totals?.requests)}</strong><small>Not all ISP traffic</small></div><span className="insight-arrow" aria-hidden="true">→</span>
     <TrafficRing totals={totals}/>
     <div className="insight-flow-results">{cacheKinds.map(([key,label,color])=><article key={key} style={{'--insight-kind':'var('+color+')'}}><span>{label}</span><strong>{bytes(totals?.[key])}</strong><small>{key==='hit'?'Served from cache':key==='miss'?'MISS / BYPASS / EXPIRED':'Remaining cache states'}</small></article>)}</div>
    </div>
    <div className="insight-node-head"><h3 className="dash-subtitle">Service map · delivered bytes</h3><button type="button" aria-pressed={usableSelection===null} onClick={()=>setSelected(null)}>All domains</button></div>
    <Notice state={services} label="Service analytics" empty={!nodes.length}/>
    <div className="insight-node-grid">{nodes.map(row=><TrafficNode key={row.rawName} row={row} peak={peak} selected={usableSelection===row.rawName} onPick={row.rawName?()=>setSelected(v=>v===row.rawName?null:row.rawName):null}/>)}</div>
    <p className="dash-note">Top 12 service groups, ranked by recorded delivered bytes. Tile bar lengths compare the displayed services; color bars show HIT / MISS+ / Other composition. Select a service to filter hostname groups.</p>
    <h3 className="dash-subtitle">Domain map · {usableSelection??'All services'}</h3>
    <DomainNodes key={usableSelection===null?'all':'service:'+usableSelection} params={params} refresh={refresh} poll={insightPoll} service={usableSelection}/>
   </div>
  </section>
  <section className="md-card insight-panel"><header className="md-card-header"><h2 className="card-title">Bandwidth-saving insight</h2><span className="md-range-note">Measured HTTP response bytes</span></header><div className="md-card-body">
   <div className="tool-cards insight-savings">
    <Metric label="Served locally · HIT" value={bytes(totals?.hit)}>Potential origin response transfers avoided</Metric>
    <Metric label="Average local delivery" value={rate(totals?.averageHitBps)}>HIT bytes × 8 / entire selected interval</Metric>
    <Metric label="Byte HIT ratio" value={pct(totals?.hitShare)}>HIT / XCache HTTP response bytes only</Metric>
    <Metric label="Total delivered" value={bytes(totals?.total)}>Recorded HIT, MISS+ and other responses</Metric>
   </div>
   <p className="dash-note">{totals?.duration?('Exact measurement interval: '+new Date(totals.start).toLocaleString()+' – '+new Date(totals.end).toLocaleString()+'. '):''}This is not measured ISP upstream savings or a percentage of ISP bandwidth; those need independent upstream/router counters. No future saving forecast is claimed because coverage and representativeness of historical traffic are not established.</p>
  </div></section>
  <HostPressure auto={auto} refresh={refresh}/>
 </div>;
}
