import React,{useEffect,useState} from 'react';
import {get} from './api';

const show=v=>v??'Unavailable';
const when=v=>Number.isFinite(v)?new Date(v*1000).toLocaleString():'Unavailable';
const list=v=>Array.isArray(v)&&v.length?v.join(', '):'Unavailable';
function Rows({items}){
 return <dl style={{display:'grid',gridTemplateColumns:'minmax(100px,1fr) minmax(0,2fr)',gap:'0.65rem',margin:0}}>{items.map(([name,value])=><React.Fragment key={name}><dt>{name}</dt><dd style={{margin:0,overflowWrap:'anywhere'}}><strong>{show(value)}</strong></dd></React.Fragment>)}</dl>;
}
function duration(s){
 if(!Number.isFinite(s))return 'Unavailable';
 return Math.floor(s/86400)+'d '+Math.floor(s%86400/3600)+'h '+Math.floor(s%3600/60)+'m';
}
export function Information(){
 const [info,setInfo]=useState(null),[busy,setBusy]=useState(true),[error,setError]=useState(false),[revision,setRevision]=useState(0);
 useEffect(()=>{
  const controller=new AbortController();setBusy(true);setError(false);
  get('appliance/information',{},controller.signal).then(data=>{
   if(!data||typeof data!=='object'||!Number.isFinite(data.observed_at))throw Error('Invalid inventory');
   setInfo(data);
  }).catch(()=>{if(!controller.signal.aborted){setError(true);setInfo(null)}}).finally(()=>{if(!controller.signal.aborted)setBusy(false)});
  return()=>controller.abort();
 },[revision]);
 const i=info;
 return <div className="apps-page appliance-operations">
  <h1 className="card-title">Information</h1>
  {busy&&<p role="status">Reading host information…</p>}{error&&<p role="alert">Host information unavailable. Check the management agent.</p>}
  <section className="md-card au-main"><header className="md-card-header"><h2 className="card-title">Configuration</h2><button disabled={busy} type="button" onClick={()=>setRevision(v=>v+1)}>Refresh</button></header>
   <div className="md-card-body"><Rows items={[
    ['XCache backend revision',i?.backend_revision],['XCache frontend revision',i?.frontend_revision],['System',i?.os],
    ['Primary interface',i?.primary_interface],['Interface address',list(i?.addresses)],['Default gateway',i?.gateway],['MAC',i?.mac],
    ['Cache listener',list(i?.cache_bindings?.map(b=>b.address+':'+b.port+' ('+b.container_port+')'))],
    ['Configured host resolver',list(i?.resolver_addresses)],['Host boot time',when(i?.boot_time)],['CPU model',i?.cpu_model],
    ['Logical CPUs',i?.logical_cpus],['RAM',Number.isFinite(i?.memory_bytes)?(i.memory_bytes/1073741824).toFixed(1)+' GiB':null],
    ['NIC driver',i?.driver],['NIC queues',i?.queues?'RX '+i.queues.rx+' / TX '+i.queues.tx:null],['Host uptime',duration(i?.uptime_seconds)]
   ]}/><p className="dash-note">Host address is not proof of a public WAN IP. A host resolver may be a local stub, not its upstream DNS.</p></div>
  </section>
  <section className="md-card au-main"><header className="md-card-header"><h2 className="card-title">Time Zone</h2></header><div className="md-card-body">
   <Rows items={[[ 'Host timezone',i?.timezone],['Clock synchronization',i?.clock_synced===true?'Synchronized':i?.clock_synced===false?'Not synchronized':null],['Observed',when(i?.observed_at)]]}/>
  </div></section>
  <section className="md-card au-main"><header className="md-card-header"><h2 className="card-title">Backup &amp; Restore</h2></header><div className="md-card-body"><a href="#operations">Open Maintenance</a><p className="dash-note">Use the existing backup and recovery panel with its preview and confirmation.</p></div></section>
  <section className="md-card au-main"><header className="md-card-header"><h2 className="card-title">Power</h2></header><div className="md-card-body"><a href="#operations">Reboot in Maintenance</a> <button type="button" disabled title="Shutdown requires a separately reviewed remote recovery plan">Shut down (not enabled)</button><p className="dash-note">Shutting down may make remote power-on unavailable. No shutdown action is exposed.</p></div></section>
 </div>;
}
