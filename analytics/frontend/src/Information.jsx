import React,{useEffect,useState} from 'react';
import {get} from './api';

const show=v=>v??'Unavailable';
const when=v=>Number.isFinite(v)?new Date(v*1000).toLocaleString():'Unavailable';
const list=v=>Array.isArray(v)&&v.length?v.join(', '):'Unavailable';
function Rows({items}){
 return <dl style={{display:'grid',gridTemplateColumns:'minmax(100px,1fr) minmax(0,2fr)',gap:'0.65rem',margin:0}}>{items.map(([name,value])=><React.Fragment key={name}><dt>{name}</dt><dd style={{margin:0,overflowWrap:'anywhere'}}><strong>{show(value)}</strong></dd></React.Fragment>)}</dl>;
}
async function timezonePost(path,body){
 const response=await fetch('/api/appliance/information/timezone/'+path,{method:'POST',credentials:'same-origin',cache:'no-store',headers:{'Content-Type':'application/json','X-XCache-Operation':'1'},body:JSON.stringify(body)});
 if(!response.ok)throw Error('Timezone operation rejected ('+response.status+'). Refresh status before retry.');
 return response.json();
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
 const [tz,setTZ]=useState(null),[chosen,setChosen]=useState(""),[tzBusy,setTZBusy]=useState(false),[tzError,setTZError]=useState(""),[tzPlan,setTZPlan]=useState(null),[jobId,setJobId]=useState(null);
 useEffect(()=>{
  let stopped=false,request=null;
  async function refresh(){
   if(request)return;
   request=new AbortController();
   try{const data=await get("appliance/information/timezones",{},request.signal);if(!stopped)setTZ(data)}
   catch(e){if(!stopped)setTZ(null)}finally{request=null}
  }
  refresh();const timer=setInterval(refresh,5000);
  return()=>{stopped=true;clearInterval(timer);request?.abort()}
 },[revision]);
 const job=tz?.job?.id===jobId?tz.job:null;
 useEffect(()=>{
  if(job?.state==="succeeded"&&job.result?.verified===true){
   setChosen("");setRevision(v=>v+1);
  }
 },[job?.id,job?.state]);
 const zone=chosen||tz?.current||"";
 const canWrite=window.isSecureContext===true&&tz?.supported===true&&Array.isArray(tz.zones);
 const active=jobId&&(!job||!["succeeded","failed","interrupted"].includes(job.state));
 const disabled=!canWrite||tzBusy||tz?.busy||active;
 async function reviewTimezone(){
  if(disabled||zone===tz.current||!tz.zones.includes(zone))return;
  setTZError("");setTZBusy(true);
  try{setTZPlan(await timezonePost("challenge",{timezone:zone}));}
  catch(e){setTZError(e.message)}finally{setTZBusy(false)}
 }
 async function applyTimezone(){
  if(disabled||!tzPlan||tzPlan.timezone!==zone)return;
  setTZError("");setTZBusy(true);
  try{const result=await timezonePost("execute",{timezone:tzPlan.timezone,nonce:tzPlan.nonce,confirmation:"CHANGE"});setJobId(result.id);setTZPlan(null);}
  catch(e){setTZError(e.message);setTZPlan(null)}finally{setTZBusy(false)}
 }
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
   <Rows items={[[ 'Host timezone',tz?.current??i?.timezone],['Clock synchronization',i?.clock_synced===true?'Synchronized':i?.clock_synced===false?'Not synchronized':null],['Observed',when(i?.observed_at)]]}/>
   {canWrite?<div style={{marginTop:'1rem'}}>
    <label className="field"><span>Choose host timezone</span><select aria-label="Choose host timezone" disabled={disabled||!!tzPlan} value={zone} onChange={e=>{setChosen(e.target.value);setTZPlan(null)}}>
      {!tz.zones.includes(zone)&&<option value={zone}>{zone||'Select timezone'}</option>}
      {tz.zones.map(value=><option key={value} value={value}>{value}</option>)}
    </select></label>
    <p className="dash-note">Changes the server timezone, not its UTC clock or NTP settings. Local-time scheduled tasks may run at different UTC times.</p>
    <button type="button" disabled={disabled||!!tzPlan||zone===tz.current||!tz.zones.includes(zone)} onClick={reviewTimezone}>Review timezone change</button>
    {tzPlan&&<div role="group" aria-label="Confirm timezone change">
      <p>{tzPlan.current} → {tzPlan.timezone}. Confirmation expires in 60 seconds.</p>
      <button type="button" disabled={disabled} onClick={applyTimezone}>Apply timezone</button>
      <button type="button" disabled={tzBusy} onClick={()=>setTZPlan(null)}>Cancel</button>
    </div>}
    {active&&<p role="status">Timezone update in progress…</p>}
    {job?.state==="succeeded"&&job.result?.verified===true&&<p role="status">Timezone changed and verified: {job.result.timezone}</p>}
    {job&&["failed","interrupted"].includes(job.state)&&<p role="alert">Timezone update not verified. Refresh the observed timezone before retrying.</p>}
    {tzError&&<p role="alert">{tzError}</p>}
   </div>:<p className="dash-note">Timezone editing unavailable on this connection or host.</p>}
  </div></section>
 </div>;
}
