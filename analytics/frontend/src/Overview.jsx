import {World} from './World';
import {IranGeography} from './IranGeography';
import {provinceFor} from './iranGeography';
import React,{createContext,useContext,useState} from 'react';
import { num, size, pct, date, brandAlertText } from './format';
import { Panel, Feedback, Table, useData } from './ui';
import {RealtimeChart} from './RealtimeChart';
import {useNetworkTelemetry,useResourcesTelemetry,useStorageTelemetry} from './Telemetry';
import {Badge as AppBadge,decorate,Ring,Share,palette} from './AppVisuals';
import {Metric} from './Shell';
import {DashboardLayout} from './DashboardLayout';
import {summarizeAsn} from './dashboardData.js';
function IpIntelligenceLookup(){
 const [ip,setIp]=useState(''),[data,setData]=useState(null),[error,setError]=useState(''),[loading,setLoading]=useState(false);
 async function submit(e){e.preventDefault();setError('');setData(null);setLoading(true);try{const response=await fetch('/api/network-intelligence/ip?ip='+encodeURIComponent(ip.trim())+'&period=24h',{headers:{Accept:'application/json'}});const body=await response.json();if(!response.ok)throw new Error(body.detail||'Lookup failed');setData(body)}catch(err){setError(err.message||'Lookup unavailable')}finally{setLoading(false)}}
 const observed=data?.observed_cache_traffic,local=data?.local,rdap=data?.rdap?.data;
 return <section className="md-card geo-ip-lookup"><header className="md-card-header"><h2 className="card-title">IP intelligence lookup</h2><span className="dash-note">Authenticated · cache observations</span></header><form className="md-card-body" onSubmit={submit}><label htmlFor="geo-ip-input">IPv4 / IPv6 address</label><div className="geo-ip-form"><input id="geo-ip-input" value={ip} onChange={e=>setIp(e.target.value)} placeholder="203.0.113.10" autoComplete="off"/><button type="submit" disabled={loading||!ip.trim()}>{loading?'Looking up…':'Lookup IP'}</button></div>{error&&<p role="alert" className="error">{error}</p>}{data&&<div className="geo-ip-result"><div><small>IP / Network type</small><strong>{data.classification.ip} · {data.classification.network_type}</strong></div><div><small>Local database · country / region / city</small><strong>{[local?.country,local?.region,local?.city].filter(Boolean).join(' / ')||'Unknown'}</strong></div><div><small>Observed country / city</small><strong>{observed?[observed.country,observed.city].filter(Boolean).join(' / '):'No cache-log observations'}</strong></div><div><small>ASN / Organization</small><strong>{local?.asn?'AS'+local.asn+' · '+local.isp:observed?.asn?'AS'+observed.asn+' · '+(observed.isp||'Unknown'):'Unknown'}</strong></div><div><small>Observed requests / bytes</small><strong>{observed?num(observed.requests)+' / '+size(observed.total_bytes):'—'}</strong></div><div><small>RDAP</small><strong>{data.rdap.status==='ok'?(rdap?.name||rdap?.handle||'Network record'):data.rdap.status}</strong></div>{rdap&&<div><small>Registered network</small><strong>{[rdap.handle,rdap.cidr,rdap.start_address,rdap.end_address,rdap.registration_country,rdap.rir,rdap.registration_date,rdap.last_changed].filter(Boolean).join(' · ')}</strong>{rdap.source_url&&<a href={rdap.source_url} target="_blank" rel="noreferrer">Authoritative RDAP record</a>}</div>}</div>}<p className="dash-note">Approximate location from local databases. Observations cover the last 24 hours. RDAP is disabled unless an administrator enables it. Private and CGNAT addresses are never sent externally.</p></form></section>;
}
function Geography({ state }) {
 const [country,selectCountry]=useState(''),[province,selectProvince]=useState('');
 const all=state.data||[], rows=all.filter(r=>(!country||r.country===country)&&(!province||provinceFor(r)===province));
 const total=rows.reduce((n,r)=>n+(Number(r.total_bytes)||0),0),unknown=rows.filter(r=>!r.country||r.country==='Unknown').reduce((n,r)=>n+(Number(r.total_bytes)||0),0);
 const countries=[...new Set(['IR',...all.map(r=>r.country).filter(Boolean)])].sort();
 function onProvince(id){selectProvince(id);if(id)selectCountry('IR')}
 function onCountry(value){selectCountry(value);selectProvince('')}
 return <Panel title="Geography / ASN" sub="Observed cache traffic · approximate GeoIP province distribution">
  <Feedback state={state}><IranGeography rows={all} selected={province} onSelect={onProvince}/>
   <div className="tool-cards geo-metrics">
    <Metric label="Bytes · listed groups" value={b(total)}>Selected location/ASN groups</Metric>
    <Metric label="Countries · listed groups" value={n(new Set(rows.filter(r=>/^[A-Z]{2}$/.test(r.country)).map(r=>r.country)).size)}>Mapped only</Metric>
    <Metric label="ASN · listed groups" value={n(new Set(rows.filter(r=>r.asn).map(r=>r.asn)).size)}>Known AS numbers</Metric>
    <Metric label="Unknown share" value={pc(total?100*unknown/total:0)}>Of listed bytes</Metric>
   </div>
   <label className="geo-country-filter">Country filter <select aria-label="Country filter" value={country} onChange={e=>onCountry(e.target.value)}><option value="">All countries</option>{countries.map(code=><option key={code} value={code}>{code}</option>)}</select></label>
   <CountryRows state={{...state,data:rows}}/>
   <p className="dash-note">Top 100 city / ASN groups by traffic{province?' · selected province':''}</p>
   <Table headers={['کشور','استان','شهر','AS organization / ASN','آی‌پی یکتا','حجم','HIT']} rows={rows.slice(0,100).map(r=>[r.network_type&&r.network_type!=='public'?r.network_type.toUpperCase():r.country,r.region,r.city,`${r.isp} / AS${r.asn||'—'}`,num(r.unique_ips),size(r.total_bytes),pct(r.byte_hit_ratio)])}/>
  </Feedback>
  <IpIntelligenceLookup/>
 </Panel>;
}
export { Geography };

const en=new Intl.NumberFormat('en-US',{maximumFractionDigits:1});
const n=v=>v==null?'—':en.format(v);
const scaled=(v,units)=>{if(v==null)return '—';let i=0;while(v>=1000&&i<units.length-1){v/=1000;i++}return n(v)+' '+units[i]};
const b=v=>scaled(v,['B','KB','MB','GB','TB','PB']),bps=v=>scaled(v,['bps','Kbps','Mbps','Gbps','Tbps']);
const pc=v=>v==null?'—':n(v)+'%';
const clamp=v=>Math.max(0,Math.min(100,v||0));
function DashCard({title,extra,children,kind=''}){return <section className={'md-card dash-card '+kind}><header className="md-card-header"><h2 className="card-title">{title}</h2>{extra}</header><div className="md-card-body">{children}</div></section>}
function ActivityChip({label,value,active,color}){
 return <div className="xc-activity-chip" style={{'--xc-chip-color':color}}><span className={'xc-activity-dot'+(active?' is-active':'')} aria-hidden="true"/><div><small>{label}</small><strong>{value}</strong></div></div>;
}
function XCCSummary({kpi,auto}){
 const k=kpi.data||{},total=k.total_bytes,known=Number.isFinite(total)&&!kpi.error,hit=known?Math.min(total,Math.max(0,k.hit_bytes||0)):0,miss=known?Math.min(total-hit,Math.max(0,k.miss_bytes||0)):0;
 const ratio=known&&total>0?100*hit/total:null,missRatio=known&&total>0?100*miss/total:0;
 const res=useResourcesTelemetry(),disk=useStorageTelemetry(),ram=res.data?.current||{},samples=res.data?.points||[],last=samples.at(-1),prev=samples.at(-2),io=disk.data?.current||{};
 const fresh=s=>auto&&!s.error&&s.data?.available===true&&(s.connection==='connected'||s.connection==='polling');
 const memoryActivity=fresh(res)&&Number.isFinite(last?.ram_pct)&&Number.isFinite(prev?.ram_pct)&&Math.abs(last.ram_pct-prev.ram_pct)>.001;
 const items=[['FROM CACHE',known?b(hit):'—','var(--accent-tx)'],['MISS+ DELIVERY',known?b(miss):'—','var(--accent-rx)'],['OTHER HTTP',known?b(Math.max(0,total-hit-miss)):'—','var(--accent-alt)'],['TOTAL DELIVERED',known?b(total):'—','var(--text-main)'],['HTTP REQUESTS',known?n(k.requests):'—','var(--text-main)']];
 return <section className="md-card xcc-summary xc-command-summary">
  <header className="xcc-summary-head"><div><span className="xcc-eyebrow">XCACHE / DELIVERY OVERVIEW</span><h2>Cache control center</h2></div><span className={'xcc-live'+(auto?' is-live':' is-paused')}>{auto?'LIVE':'PAUSED'}</span></header>
  <div className="xc-delivery-hero">
   <div className={"xc-saving-ring"+(ratio==null?" is-unknown":"")} role="img" aria-label={'HTTP cache share '+(ratio==null?'unavailable':pc(ratio))} style={{'--xc-hit':(ratio||0)+'%','--xc-miss':((ratio||0)+missRatio)+'%'}}><div><small>HTTP CACHE SHARE</small><strong>{ratio==null?'—':pc(ratio)}</strong><span>HIT bytes / delivered bytes</span></div></div>
   <div className="xc-delivery-values"><div className="xc-delivery-grid">{items.map(([label,value,color])=><div className="xc-delivery-tile" key={label} style={{'--xc-tile-color':color}}><small>{label}</small><strong>{value}</strong></div>)}</div>
   <div className="xc-delivery-bar" role="img" aria-label="HTTP byte split: HIT, MISS plus, and other"><i style={{width:(ratio||0)+'%',background:'var(--accent-tx)'}}/><i style={{width:missRatio+'%',background:'var(--accent-rx)'}}/><i style={{width:known&&total>0?Math.max(0,100-(ratio||0)-missRatio)+'%':'0%',background:'var(--accent-alt)'}}/></div>
   <p className="dash-note">Completed HTTP delivery, not ISP-wide savings. MISS+ includes bypass and expired responses; it is not measured origin ingress.</p></div>
  </div>
  <div className="xc-activity-strip" aria-label="Live resource activity">
   <ActivityChip label="RAM used" value={fresh(res)&&Number.isFinite(ram.ram_pct)?pc(ram.ram_pct):'—'} active={memoryActivity} color="var(--accent-alt)"/>
   <ActivityChip label="Disk read" value={fresh(disk)?byteRate(io.read_bps):'—'} active={fresh(disk)&&io.read_bps>0} color="var(--accent-rx)"/>
   <ActivityChip label="Disk write" value={fresh(disk)?byteRate(io.write_bps):'—'} active={fresh(disk)&&io.write_bps>0} color="var(--accent-tx)"/>
   <ActivityChip label="CPU busy" value={fresh(res)?pc(ram.cpu_pct):'—'} active={fresh(res)&&ram.cpu_pct>0} color="var(--accent-ok)"/>
  </div>
  <div className="xcc-summary-last"><small>LAST REQUEST IN SELECTED RANGE</small><strong>{known?(k.last_request_at?date(k.last_request_at):'No recorded requests'):'Unavailable'}</strong></div><p className="dash-note" style={{padding:'0 1rem .5rem'}}>RAM indicator shows usage changes, not memory bandwidth.</p>
 </section>;
}
function BarLine({label,value,total,color}){return <div className="proto-bar-row"><span className="proto-label">{label}</span><span className="proto-track"><span className="proto-fill" style={{width:clamp(total?100*value/total:0)+'%',background:color}}/></span><span className="dash-num">{n(value)}</span></div>}
function Gauge({label,value,color}){const lit=Math.round(clamp(value)*28/100);return <div className="gauge-arc-wrap"><svg className="gauge-arc-svg" viewBox="0 0 100 59" role="img" aria-label={label+' '+pc(value)}>{Array.from({length:28},(_,i)=>{const a=180+(i+.5)*180/28,r=a*Math.PI/180;return <rect key={i} x={50+38*Math.cos(r)-1.6} y={45+38*Math.sin(r)-5} width="3.2" height="10" rx=".5" transform={'rotate('+(a+90)+' '+(50+38*Math.cos(r))+' '+(45+38*Math.sin(r))+')'} fill={i<lit?color:'var(--border)'} opacity={i<lit?1:.24}/>})}<text x="50" y="45" className="gauge-arc-pct">{pc(value)}</text><text x="50" y="54" className="gauge-arc-lbl">{label}</text></svg></div>}
function CountryRows({state}){const groups=new Map();for(const r of state.data||[])groups.set(r.country,(groups.get(r.country)||0)+r.total_bytes);const rows=[...groups].sort((a,b)=>b[1]-a[1]);const max=rows[0]?.[1]||1;return <Feedback state={state}><div className="country-grid">{rows.slice(0,12).map(([country,total])=><div className="country-tile" key={country}><span>{country||'Unknown'}</span><strong>{b(total)}</strong><span className="proto-track"><span className="proto-fill" style={{width:100*total/max+'%',background:'var(--accent-rx)'}}/></span></div>)}</div><p className="dash-note">Top 100 location/ASN groups, aggregated by country. Unknown includes unavailable GeoIP.</p></Feedback>}
function AsnRows({state}){
 const data=summarizeAsn(state.data);
 return <Feedback state={state}>
 {data.groupCount===0?<p className="dash-note" role="status">No traffic in the selected range.</p>:<>
 <div className="asn-total"><strong>{n(data.knownCount)}</strong><span>Known ASN numbers</span></div>
 {data.knownCount===0?<p className="dash-note" role="status">No known ASN in the selected range. GeoIP ASN data may be unavailable, or clients may have private or unmapped addresses.</p>:<div role="list" aria-label="Top AS numbers by delivered bytes">
  {data.entries.slice(0,8).map(row=><div role="listitem" className="dash-list-row asn-row" key={row.asn}>
   <bdi>AS{row.asn}</bdi><span title={row.isp}>{row.isp}</span><strong>{b(row.totalBytes)}</strong>
  </div>)}</div>}
 {data.unknownGroups>0&&<p className="dash-note">Unknown ASN: {b(data.unknownBytes)} across {n(data.unknownGroups)} listed groups.</p>}
 <p className="dash-note">Aggregated from the top 100 geography/ASN groups by delivered bytes, not a complete routing or ASN inventory.</p>
 </>}
 </Feedback>
}
function AppSummary({state,total,onNavigate}){const rows=(state.data||[]).slice(0,6).map(r=>decorate(r,total));return <Feedback state={state}><div className="dash-apps"><Ring rows={rows} total={total} label="Total" orbit={false} onPick={()=>onNavigate('apps')}/><div className="dash-app-list">{rows.map(r=><button className="dash-app-row" key={r.service} onClick={()=>onNavigate('apps')}><AppBadge row={r}/><span>{r.service}<Share row={r}/></span><strong>{b(r.total_bytes)}</strong></button>)}</div></div></Feedback>}

// Overview geography cards share the same selected-range data as Network Intelligence.
const countryNames=new Intl.DisplayNames(['en'],{type:'region'});
function geoGroups(data,by){
 const groups=new Map();
 for(const r of data){
  const bytes=Number(r.total_bytes)||0;
  let id,label,badge;
  if(r.network_type&&r.network_type!=='public'){id='local';label='Local / non-public';badge='LAN'}
  else if(by==='asn'&&r.asn){id='AS'+r.asn;label=id+' · '+(r.isp&&r.isp!=='Unknown'?r.isp:'Unknown organization');badge='AS'}
  else if(by==='country'&&/^[A-Z]{2}$/.test(r.country)&&r.country!=='ZZ'){id=r.country;label=countryNames.of(id)||id;badge=id}
  else{id='unknown';label=by==='asn'?'Unknown ASN':'Unknown location';badge='?'}
  const existing=groups.get(id)||{service:id,label,badge,total_bytes:0};
  existing.total_bytes+=bytes;groups.set(id,existing);
 }
 const sorted=[...groups.values()].sort((a,b)=>b.total_bytes-a.total_bytes);
 const total=sorted.reduce((sum,r)=>sum+r.total_bytes,0);
 const listed=sorted.slice(0,5),rest=sorted.slice(5);
 if(rest.length)listed.push({service:'other',label:'Other ('+rest.length+')',badge:'+',total_bytes:rest.reduce((sum,r)=>sum+r.total_bytes,0)});
 return {total,rows:listed.map((r,i)=>({...r,color:r.service==='unknown'?'#8994a5':r.service==='local'?'#7486a1':r.service==='other'?'#aab3c3':palette[i%palette.length],share:total?100*r.total_bytes/total:0}))};
}
function GeoBreakdown({state,by='country',onNavigate}){
 const data=state.data||[],{rows,total}=geoGroups(data,by);
 const publicRows=data.filter(r=>!r.network_type||r.network_type==='public');
 const countries=new Set(publicRows.filter(r=>/^[A-Z]{2}$/.test(r.country)&&r.country!=='ZZ').map(r=>r.country)).size;
 const asns=new Set(publicRows.filter(r=>r.asn).map(r=>r.asn)).size;
 const mapped=publicRows.filter(r=>/^[A-Z]{2}$/.test(r.country)&&r.country!=='ZZ').reduce((sum,r)=>sum+(Number(r.total_bytes)||0),0);
 return <Feedback state={state}><div className="dash-apps dash-geo-breakdown">
  <Ring rows={rows} total={total} label="Listed traffic" orbit={false}/>
  <div className="dash-app-list">{rows.length?rows.map(r=><button type="button" className="dash-app-row geo-breakdown-row" key={r.service} onClick={()=>onNavigate('geo')} title={r.label}>
   <span className="geo-badge" style={{'--geo-color':r.color}}>{r.badge}</span>
   <span className="geo-name">{r.label}<Share row={r}/></span><strong>{b(r.total_bytes)}</strong></button>):<p className="dash-note">No traffic in this range.</p>}</div>
 </div><div className="geo-card-stats"><div><small>Countries</small><strong>{n(countries)}</strong></div><div><small>Known ASNs</small><strong>{n(asns)}</strong></div><div><small>Located bytes</small><strong>{total?pc(100*mapped/total):'—'}</strong></div></div>
 {data[0]?.limited&&<p className="dash-note" role="status">Limited to the top 15,000 IPs by volume.</p>}
 <p className="dash-note">Local / CGNAT traffic is not assigned a public location.</p></Feedback>;
}
function GeoMapCard({state,onNavigate}){
 const [selected,select]=useState('');
 return <DashCard title="World traffic map" kind="dash-geo-map" extra={<button type="button" onClick={()=>onNavigate('geo')}>Open map</button>}><Feedback state={state}><World rows={state.data||[]} selected={selected} onSelect={select} compact/></Feedback></DashCard>;
}

const networkSeries=[{key:'rx_bps',label:'RX',color:'--accent-rx',fillOpacity:.09},{key:'tx_bps',label:'TX',color:'--accent-tx',fillOpacity:.09}];
const cacheSeries=[{key:'hit_bps',label:'HIT',color:'--accent-tx',fillOpacity:.09},{key:'miss_bps',label:'MISS+',color:'--accent-rx',fillOpacity:.09},{key:'other_bps',label:'OTHER',color:'--accent-alt',fillOpacity:.05}];
const resourceSeries=[{key:'cpu_pct',label:'CPU',color:'--accent-tx',fillOpacity:.08},{key:'ram_pct',label:'RAM',color:'--accent-rx',fillOpacity:.08},{key:'swap_pct',label:'Swap',color:'--accent-alt',fillOpacity:0}];
const storageThroughputSeries=[{key:'read_bps',label:'Read',color:'--accent-rx',fillOpacity:.09},{key:'write_bps',label:'Write',color:'--accent-tx',fillOpacity:.09}];
const storageIopsSeries=[{key:'read_iops',label:'Read',color:'--accent-rx',fillOpacity:.09},{key:'write_iops',label:'Write',color:'--accent-tx',fillOpacity:.09}];
const NetworkChart=React.memo(function NetworkChart(){
 const state=useNetworkTelemetry(),data=state.data,points=data?.points||[],last=points.at(-1),selected=state.interface||'';
 return <DashCard title="Network interface · RX / TX" kind="dash-network" extra={<div className="dash-legend">
  <select aria-label="Network interface" value={selected} onChange={e=>state.setInterface(e.target.value)}>
   <option value="">Automatic{data?.interface?' · '+data.interface:''}</option>
   {(data?.interfaces||[]).map(name=><option key={name} value={name}>{name}</option>)}
  </select><span className="dash-note" title={state.connectionError||undefined}>{state.connection==='connected'?'Live · 1s':state.connection==='polling'?'REST fallback · 2s':state.connection==='paused'?'Paused':'Reconnecting'}</span>
  <span className="au-rx">↓ RX {bps(last?.rx_bps)}</span><span className="au-tx">↑ TX {bps(last?.tx_bps)}</span>
 </div>}>
 {state.error?<p role="status" className="dash-note">{state.error}</p>:points.length<2?<p role="status" className="dash-note">Waiting for host network samples…</p>:<RealtimeChart points={points} series={networkSeries} format={bps} windowSeconds={60} ariaLabel="Network receive and transmit rates" active={state.connection==='connected'||state.connection==='polling'}/>}
 <p className="dash-note">Host Linux interface counters · 1s samples · last 120 samples · independent of the selected HTTP analytics range.</p>
 </DashCard>;
});
const byteRate=v=>v==null?'—':scaled(v,['B/s','KB/s','MB/s','GB/s','TB/s']);
const ioRate=v=>v==null?'—':n(v)+' IOPS';
function StorageTrend({title,points,readKey,format,active}){
 const series=readKey==='read_bps'?storageThroughputSeries:storageIopsSeries;
 return <div className="storage-trend" role="group" aria-label={title}><h3>{title}</h3><RealtimeChart points={points} series={series} format={format} windowSeconds={60} ariaLabel={title} active={active}/></div>;
}
function CapacityMeter({label,data,loading,error}){
 return <div className="storage-capacity" role="group" aria-label={label}><h3>{label}</h3>
 {loading?<p role="status" className="dash-note">Checking filesystem capacity…</p>:error||!data?.available?<p role="status" className="dash-note">{data?.error||'Filesystem capacity unavailable.'}</p>:<>
 <div className="capacity-big">{b(data.used_bytes)} <small>/ {b(data.total_bytes)}</small></div>
 <div className="storage-values"><span>Used <strong>{pc(data.used_pct)}</strong></span><span>Available <strong>{b(data.free_bytes)}</strong></span>{data.reserved_bytes>0&&<span>Reserved <strong>{b(data.reserved_bytes)}</strong></span>}</div>
 <div className="proto-track" role="meter" aria-label={label+' used'} aria-valuemin={0} aria-valuemax={100} aria-valuenow={clamp(data.used_pct)}><span className="proto-fill" style={{width:clamp(data.used_pct)+'%',background:data.used_pct>=90?'#ef4444':data.used_pct>=75?'#f59e0b':'var(--accent-rx)'}}/></div>
 {data.device&&<p className="dash-note">Filesystem device {data.device}</p>}</>}
 </div>
}
function StorageCapacity({auto,refresh}){
 const state=useData('storage-capacity',{},refresh,true,auto?15000:0);
 const cache=useData('cache-capacity',{},refresh,true,auto?5000:0);
 return <DashCard title="Disk capacity" kind="dash-capacity"><CapacityMeter label="XCache filesystem" data={cache.data} loading={cache.loading} error={cache.error}/><CapacityMeter label="ClickHouse filesystem" data={state.data} loading={state.loading} error={state.error}/><p className="dash-note">Filesystem usage includes all files on each mount, not only cache or database files. Do not sum shared filesystems.</p></DashCard>
}
function ActiveAlerts({auto,refresh}){
 const state=useData('alerts',{},refresh,true,auto?10000:0),data=state.data||{},alerts=data.alerts||[];
 const labels={ok:'No active alerts',warning:'Warnings active',critical:'Critical alerts active'};
 return <DashCard title="Active alerts" kind="dash-alerts" extra={<span className={'alert-summary '+(data.status||'ok')}>{labels[data.status]||'Checking'}</span>}>
  {state.loading&&!state.data?<p role="status" className="dash-note">Evaluating configured thresholds…</p>:null}
  {state.error?<p role="alert" className="dash-note">{state.data?'Alert refresh failed; showing the last successful snapshot. ':'Alert evaluation unavailable: '}{state.error}</p>:null}
  {state.data&&alerts.length===0?<p className="alert-empty" role="status">No active alerts. Monitored values are within configured thresholds.</p>:null}
  {state.data&&alerts.length>0&&<div className="alert-list">{alerts.map(alert=><article className={'alert-row '+alert.severity} key={alert.id} role={alert.severity==='critical'?'alert':'status'}>
   <span className="alert-severity">{alert.severity.toUpperCase()}</span>
   <div><strong>{brandAlertText(alert.title)}</strong><p>{brandAlertText(alert.message)}</p></div>
  </article>)}</div>}
  <p className="dash-note">CPU/RAM/swap require {data.resource_sustained_seconds||10}s continuously above threshold · disk and queue use current values · no external notifications.</p>
 </DashCard>;
}
function CollectorPipeline({auto,refresh}){
 const state=useData('collector',{},refresh,true,auto?5000:0),data=state.data||{},replay=data.replay||{};
 const statusLabels={healthy:'Healthy',warning:'Queue pressure',degraded:'Diagnostics degraded',stale:'Heartbeat stale',unknown:'Unknown'};
 const replayLabels={disabled:'Disabled',not_initialized:'Waiting to initialize',in_progress:'Running',bytes_complete_queue_pending:'Waiting for shared queue',bytes_complete_queue_drained:'Bytes and queue drained',invalid:'Invalid checkpoint'};
 const age=data.heartbeat_age_seconds;
 const ageLabel=age==null?'Not detected':age<60?Math.round(age)+'s ago':Math.floor(age/60)+'m ago';
 return <DashCard title="Collector pipeline" kind="dash-collector">
  {state.loading&&!state.data?<p role="status" className="dash-note">Checking collector heartbeat and spool…</p>:null}
  {state.error?<p role="alert" className="dash-note">{state.data?'Collector refresh failed; showing the last successful snapshot. ':'Collector diagnostics unavailable: '}{state.error}</p>:null}
  {state.data&&<>
   <div className="collector-state"><strong className={'collector-indicator '+(data.status||'unknown')}>● {statusLabels[data.status]||'Unknown'}</strong><span className="dash-note">Heartbeat · {ageLabel}</span></div>
   <div className="collector-stats">
    <div><small>Queue depth</small><strong>{data.queue_rows==null?'—':n(data.queue_rows)}</strong></div>
    <div><small>Queue utilization</small><strong>{pc(data.queue_utilization_pct)}</strong></div>
   </div>
   <div className="collector-replay">
    <div className="collector-replay-head"><span>Historical replay</span><strong>{replayLabels[replay.state]||'Unavailable'}</strong></div>
    {replay.progress_pct!=null&&<div className="collector-progress" role="meter" aria-label="Historical replay progress" aria-valuemin={0} aria-valuemax={100} aria-valuenow={clamp(replay.progress_pct)}><span style={{width:clamp(replay.progress_pct)+'%'}}/></div>}
    {replay.target_bytes!=null&&<p className="dash-note">{b(replay.offset_bytes)} / {b(replay.target_bytes)} · {b(replay.remaining_bytes)} remaining</p>}
   </div>
   {(data.warnings||[]).map((warning,index)=><p className="collector-warning" role="status" key={index}>{warning}</p>)}
   <p className="dash-note">Read-only collector heartbeat and SQLite spool diagnostics. Queue includes live and replay events.</p>
  </>}
 </DashCard>;
}
const StorageIO=React.memo(function StorageIO(){
 const state=useStorageTelemetry(),data=state.data,devices=data?.devices||[],points=data?.points||[],current=data?.current,selected=state.device||'';
 const valid=points.filter(p=>p.read_bps!=null||p.write_bps!=null||p.read_iops!=null||p.write_iops!=null).length;
 return <DashCard title="Storage I/O" kind="dash-storage" extra={<div className="dash-legend">
  <select aria-label="Storage device" value={selected} onChange={e=>state.setDevice(e.target.value)} disabled={!devices.length&&!selected}>
   <option value="">Automatic{data?.device?' · '+data.device:''}</option>
   {selected&&!devices.some(d=>d.name===selected)&&<option value={selected}>{selected} · unavailable</option>}
   {devices.map(d=><option key={d.name} value={d.name}>{d.name} ({d.major}:{d.minor})</option>)}
  </select><span className="dash-note" title={state.connectionError||undefined}>{state.connection==='connected'?'Live · 1s':state.connection==='polling'?'REST fallback · 2s':state.connection==='paused'?'Paused':'Reconnecting'}</span>
 </div>}>
  {state.error?<p role="status" className="dash-note">Disk telemetry unavailable: {state.error}</p>:state.loading?<p role="status" className="dash-note">Reading host disk counters…</p>:!data?.available?<p role="status" className="dash-note">Host disk counters unavailable.</p>:<>
   <div className="storage-values"><strong className="au-rx">Read {byteRate(current?.read_bps)} · {ioRate(current?.read_iops)}</strong><strong className="au-tx">Write {byteRate(current?.write_bps)} · {ioRate(current?.write_iops)}</strong></div>
   {valid<2?<p role="status" className="dash-note">Waiting for more valid disk samples…</p>:<div className="storage-charts">
    <StorageTrend title="Throughput" points={points} readKey="read_bps" format={byteRate} active={state.connection==='connected'||state.connection==='polling'}/>
    <StorageTrend title="Operations per second" points={points} readKey="read_iops" format={ioRate} active={state.connection==='connected'||state.connection==='polling'}/>
   </div>}
  </>}
  <p className="dash-note">Linux disk counters for the selected device only. Disks and their partitions are not added together. This live 120-sample view is independent of the selected HTTP analytics range.</p>
 </DashCard>;
});
const gib=v=>v==null?'—':n(v/1073741824)+' GiB';
const uptime=v=>v==null?'—':Math.floor(v/86400)+'d '+Math.floor(v%86400/3600)+'h '+Math.floor(v%3600/60)+'m';
const SystemResources=React.memo(function SystemResources(){
 const state=useResourcesTelemetry(),data=state.data,c=data?.current||{},points=data?.points||[];
 const color=v=>v>=90?'#ef4444':v>=75?'#f59e0b':'var(--accent-tx)';
 return <DashCard title="System resources" kind="dash-resources" extra={<span className="dash-note" title={state.connectionError||undefined}>Host · {state.connection==='connected'?'Live 1s':state.connection==='polling'?'REST fallback · 2s':state.connection==='paused'?'Paused':'Reconnecting'}</span>}>
 {state.error?<p role="status" className="dash-note">{state.error}</p>:state.loading?<p role="status" className="dash-note">Reading host resource counters…</p>:<>
 <div className="gauge-row"><Gauge label="CPU" value={c.cpu_pct} color={color(c.cpu_pct)}/><Gauge label="RAM" value={c.ram_pct} color={color(c.ram_pct)}/><Gauge label="SWAP" value={c.swap_pct} color={color(c.swap_pct)}/></div>
 <div className="resource-meta"><div><small>Logical CPUs</small><strong>{n(c.logical_cpus)}</strong></div><div><small>RAM used / total</small><strong>{gib(c.ram_used_bytes)} / {gib(c.ram_total_bytes)}</strong></div><div><small>Swap used / total</small><strong>{c.swap_total_bytes===0?'Not configured':gib(c.swap_used_bytes)+' / '+gib(c.swap_total_bytes)}</strong></div><div><small>Uptime</small><strong>{uptime(c.uptime_seconds)}</strong></div><div><small>Load average (1 / 5 / 15m)</small><strong>{[c.load_1,c.load_5,c.load_15].map(n).join(' / ')}</strong></div></div>
 {points.length<2?<p role="status" className="dash-note">Waiting for host samples…</p>:<RealtimeChart className="resource-chart" points={points} series={resourceSeries} format={pc} windowSeconds={120} ariaLabel="CPU RAM and swap utilization" active={state.connection==='connected'||state.connection==='polling'}/>}
 <p className="dash-note">CPU excludes idle and I/O wait; RAM used = total − available. Last 120 live samples, independent of the selected HTTP analytics range.</p></>}
 </DashCard>;
});
const CacheTrafficContext=createContext(null);
function CacheTrafficProvider({children,params,poll,refresh}){
 const state=useData('timeseries',params,refresh,true,poll);
 return <CacheTrafficContext.Provider value={state}>{children}</CacheTrafficContext.Provider>;
}
const useCacheTraffic=()=>useContext(CacheTrafficContext)||{data:null,error:'',loading:true};
const CacheTrafficChart=React.memo(function CacheTrafficChart({live}){
 const state=useCacheTraffic(),points=state.data?.points||[],last=points[points.length-1],seconds=Math.max(60,points.length*(state.data?.bucket_seconds||1));
 return <DashCard title={live?'Cache traffic · Live selected range':'Cache traffic · selected range'} kind="dash-traffic" extra={<div className="dash-legend"><span className="au-tx">● HIT {bps(last?.hit_bps)}</span><span className="au-rx">● MISS+ {bps(last?.miss_bps)}</span><span className="dash-other">● OTHER {bps(last?.other_bps)}</span></div>}>
 <Feedback state={state}>{points.length<2?<p role="status" className="dash-note">Waiting for traffic samples…</p>:<RealtimeChart points={points} series={cacheSeries} format={bps} windowSeconds={seconds} ariaLabel="Cache traffic split into HIT, MISS and other" active={live&&!state.error}/>}</Feedback>
 </DashCard>;
});
const DeliveryRate=React.memo(function DeliveryRate(){
 const state=useCacheTraffic(),points=state.data?.points||[],last=points[points.length-1],max=Math.max(1,...points.map(p=>(p.hit_bps||0)+(p.miss_bps||0)+(p.other_bps||0)));
 return <DashCard title="Delivery rate" kind="dash-bandwidth"><Feedback state={state}><div className="dash-meters">
  { [['HIT',last?.hit_bps,'var(--accent-tx)'],['MISS+',last?.miss_bps,'var(--accent-rx)']].map(([label,v,color])=><div className="dash-meter" key={label}><span>{label}</span><div className="dash-meter-track"><div style={{height:clamp(100*(v||0)/max)+'%',background:color}}/></div><strong>{bps(v)}</strong></div>)}
 </div><p className="dash-note">Last completed bucket / observed peak, not link capacity.</p></Feedback></DashCard>;
});
export function Dashboard({kpi,services,geo,users,params,live,auto,poll,refresh,onNavigate}){
 const k=kpi.data||{};
 const requests=k.requests,other=requests==null?null:Math.max(0,requests-k.hit_requests-k.miss_requests);
 return <CacheTrafficProvider params={params} poll={poll} refresh={refresh}><DashboardLayout>
 <XCCSummary key="summary" kpi={kpi} auto={auto}/>
 <NetworkChart key="network"/>
 <CacheTrafficChart key="traffic" live={live}/>
 <DeliveryRate key="delivery"/>
 <StorageIO key="storage"/>
 <StorageCapacity key="capacity" auto={auto} refresh={refresh}/>
 <CollectorPipeline key="collector" auto={auto} refresh={refresh}/>
 <ActiveAlerts key="alerts" auto={auto} refresh={refresh}/>
 <DashCard key="requests" title="HTTP requests" kind="dash-requests" extra={<button onClick={()=>onNavigate('live')}>Live logs</button>}><Feedback state={kpi}><div className="conn-stats"><div><div className="conn-stat-val">{n(requests)}</div><div className="conn-stat-lbl">total requests</div></div><div><div className="conn-stat-val">{n(k.unique_ips)}</div><div className="conn-stat-lbl">unique IPs</div></div></div><div className="dash-proto"><BarLine label="HIT" value={k.hit_requests} total={requests} color="var(--accent-tx)"/><BarLine label="MISS+" value={k.miss_requests} total={requests} color="var(--accent-rx)"/><BarLine label="Other" value={other} total={requests} color="var(--accent-alt)"/></div></Feedback><h3 className="dash-subtitle">Top clients by bytes</h3><Feedback state={users}>{(users.data?.items||[]).map(r=><div className="dash-list-row" key={r.user_key}><bdi>{r.user_key}</bdi><span>{r.services?.[0]||'—'}</span><strong>{b(r.total_bytes)}</strong></div>)}</Feedback><button className="dash-link" onClick={()=>onNavigate('users')}>View all clients →</button><h3 className="dash-subtitle">Top services by bytes</h3><Feedback state={services}>{(services.data||[]).slice(0,5).map(r=><div className="dash-list-row" key={r.service}><span>{r.service}</span><span>{n(r.requests)} requests</span><strong>{b(r.total_bytes)}</strong></div>)}</Feedback></DashCard>
 <SystemResources key="resources"/>
 <DashCard key="countries" title="Network Intelligence" kind="dash-geo-card" extra={<button type="button" onClick={()=>onNavigate('geo')}>Open geography</button>}><GeoBreakdown state={geo} onNavigate={onNavigate}/></DashCard>
 <GeoMapCard key="geo-map" state={geo} onNavigate={onNavigate}/>
 <DashCard key="geo-asn" title="ASN traffic" kind="dash-geo-card" extra={<button type="button" onClick={()=>onNavigate('asn')}>Open ASN</button>}><GeoBreakdown state={geo} by="asn" onNavigate={onNavigate}/></DashCard>

 <DashCard key="asn" title="ASN Number" kind="dash-asn" extra={<button onClick={()=>onNavigate('asn')}>ASN Usage</button>}><AsnRows state={geo}/></DashCard>
 <DashCard key="efficiency" title="Cache efficiency"><Feedback state={kpi}><div className="gauge-row"><Gauge label="BYTE HIT" value={k.byte_hit_ratio} color="var(--accent-tx)"/><Gauge label="REQUEST HIT" value={k.request_hit_ratio} color="var(--accent-rx)"/><Gauge label="OTHER BYTES" value={k.total_bytes?100*k.other_bytes/k.total_bytes:0} color="var(--accent-alt)"/></div><div className="dash-system-meta">Peak delivery {bps(k.peak_bps)} · {n(k.peak_bucket_seconds)}s buckets</div><div className="dash-status">● {n(k.requests)} recorded HTTP requests</div></Feedback></DashCard>
 <DashCard key="totals" title="Delivery totals"><Feedback state={kpi}><div className="dash-totals">{[['TOTAL',k.total_bytes],['HIT',k.hit_bytes],['MISS+',k.miss_bytes],['OTHER',k.other_bytes]].map(([label,v])=><div key={label}><small>{label}</small><strong>{b(v)}</strong></div>)}</div></Feedback></DashCard>
 <DashCard key="flow" title="Cache flow"><Feedback state={kpi}><div className="dash-flow"><div><small>Clients</small><strong>{n(k.unique_ips)}</strong></div><span aria-hidden="true">→</span><div className="flow-cache"><small>XCache</small><strong>{b(k.total_bytes)}</strong></div><span aria-hidden="true">→</span><div><small>HIT / MISS+</small><strong>{pc(k.byte_hit_ratio)}</strong></div></div><p className="dash-note">Logical HTTP flow; not a measured network topology.</p></Feedback></DashCard>
 <DashCard key="apps" title="Apps Usage" extra={<button onClick={()=>onNavigate('apps')}>Open apps</button>}><AppSummary state={services} total={k.total_bytes||0} onNavigate={onNavigate}/></DashCard>
 </DashboardLayout></CacheTrafficProvider>
}
