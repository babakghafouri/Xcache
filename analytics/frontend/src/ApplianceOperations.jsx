import React,{useEffect,useState} from 'react';
import {get} from './api';
import {operationLabels,operationComponents,summarizeOperations,jobStatus} from './operationsModel.js';

async function post(path, body) {
 const response=await fetch('/api/appliance/'+path,{
  method:'POST',credentials:'same-origin',cache:'no-store',
  headers:{'Content-Type':'application/json','X-XCache-Operation':'1'},
  body:JSON.stringify(body),
 });
 if(!response.ok){
  let detail='Operation rejected ('+response.status+')';
  try{const data=await response.json();if(typeof data.detail==='string')detail=data.detail}catch{}
  throw new Error(detail);
 }
 return response.json();
}
const nameFor=target=>Object.hasOwn(operationLabels,target)?operationLabels[target]:'Unknown component';
function StateChip({state}){
 return <span className={'ops-state ops-tone-'+state.tone}><span aria-hidden="true">{state.icon}</span> {state.label}</span>;
}
function ComponentGroup({title,items,disabled,onRestart}){
 return <section className="ops-component-group"><h3 className="dash-subtitle">{title}</h3>
  <div className="ops-component-grid" role="list" aria-label={title}>
   {items.map(item=><article role="listitem" key={item.id} data-component={item.id} className={'ops-component-card ops-tone-'+item.status.tone}>
    <div className="ops-component-head">
     <span className="ops-component-icon" aria-hidden="true">{item.status.icon}</span>
     <div className="ops-component-name"><strong>{item.label}</strong><span>{item.kind}</span></div>
    </div>
    <StateChip state={item.status}/>
    <p>{item.description}</p>
    {item.target?<button type="button" disabled={disabled} aria-label={'Restart '+nameFor(item.target)} onClick={()=>onRestart(item.target)}>Restart</button>:<small className="dash-note">Status only</small>}
   </article>)}
   {!items.length&&<p className="au-empty">No component status reported.</p>}
  </div>
 </section>;
}
export function ApplianceOperations(){
 const [snapshot,setSnapshot]=useState(null),[error,setError]=useState(''),[notice,setNotice]=useState('');
 const [busy,setBusy]=useState(false),[rebootText,setRebootText]=useState(''),[refreshKey,setRefreshKey]=useState(0),[checked,setChecked]=useState(null);
 useEffect(()=>{
  let stopped=false,request=null;
  async function refresh(){
   if(request)return;
   request=new AbortController();
   try{
    const data=await get('appliance/status',{},request.signal);
    if(!stopped){setSnapshot(data);setError('');setChecked(new Date())}
   }catch(e){
    if(!stopped&&e.name!=='AbortError'){
     setSnapshot(null);setError('Host operations unavailable (disabled, reconnecting or host agent offline).');
    }
   }finally{request=null}
  }
  refresh();const timer=setInterval(refresh,5000);
  return ()=>{stopped=true;clearInterval(timer);request?.abort()}
 },[refreshKey]);
 const active=snapshot?.jobs?.some(j=>['queued','running','reboot_requested'].includes(j.state));
 const disabled=busy||!snapshot?.available||active;
 const components=operationComponents(snapshot),summary=summarizeOperations(components),total=summary.reduce((n,row)=>n+row.count,0);
 async function perform(action,target,confirmation=''){
  if(disabled)return;
  const message=action==='restart'?'Restart '+nameFor(target)+'? Active requests may be interrupted.'+(target==='lancache'?' Analytics will also restart to preserve the service dependency.':''):
   action==='backup'?'Create a configuration-only backup? No cache data or password files are included.':
   'Reboot the whole server? The dashboard and cache will temporarily go offline.';
  if(!window.confirm(message))return;
  setBusy(true);setNotice('Confirming operation…');
  try{
   const {nonce}=await post('challenge',{action,target});
   // Never retry execution automatically, especially if the dashboard is itself restarted.
   const job=await post('execute',{action,target,nonce,confirmation});
   setNotice('Accepted '+job.action+' / '+nameFor(job.target)+' · '+job.id.slice(0,8)+'. Check recent operations for the result.');
   setSnapshot(s=>s?{...s,jobs:[...(s.jobs||[]),job]}:s);
   setRebootText('');
  }catch(e){
   setNotice('Operation not confirmed: '+e.message+'. Check recent operations before trying again.');
  }finally{setBusy(false)}
 }
 return <div className="md-main apps-page appliance-operations"><section className="md-card au-main">
  <header className="md-card-header"><div className="md-heading"><h1 className="card-title">XCache Maintenance</h1>
   <span className="md-range-note">{snapshot?.available?'Live · 5s':'Offline / disabled'}</span></div>
   <div className="md-actions"><button type="button" onClick={()=>setRefreshKey(n=>n+1)}>Refresh status</button></div>
  </header>
  <div className="md-card-body">
   <p className="dash-note">Host operations are opt-in and limited to the approved service list. Restart never clears cached files. Configuration backups are not data backups.</p>
   {error&&<p role="status" className="au-note">{error}</p>}
   {!error&&!snapshot&&<p role="status" className="au-empty">Checking host status…</p>}
   {snapshot?.available&&<>
    <div className="ops-summary-grid">{summary.map(row=><article key={row.tone} className={'ops-summary-card ops-tone-'+row.tone}>
     <span><span aria-hidden="true">{row.icon}</span> {row.label}</span><strong>{row.count}</strong>
    </article>)}</div>
    {total>0&&<div className="ops-summary-meter" role="img" aria-label={summary.map(r=>r.count+' '+r.label).join(', ')}>
     {summary.filter(r=>r.count>0).map(row=><span className={'ops-tone-'+row.tone} key={row.tone} style={{width:100*row.count/total+'%'}}/>)}
    </div>}
    <p className="dash-note">{checked?'Last checked '+checked.toLocaleTimeString()+' · ':''}Observed host service/container states, not synthetic health scores.</p>
    {active&&<p role="status" className="au-note">A host operation is in progress. Wait for its result before starting another.</p>}
    <ComponentGroup title="Host services" items={components.units} disabled={disabled} onRestart={target=>perform('restart',target)}/>
    <ComponentGroup title="Containers" items={components.containers} disabled={disabled} onRestart={target=>perform('restart',target)}/>
    <div className="ops-action-grid">
     <section className="ops-action-card"><h3>Configuration backup</h3><p>Create a compact archive of approved local configuration files. Cache objects, logs, database data and credentials are excluded.</p>
      <button type="button" disabled={disabled} onClick={()=>perform('backup','configuration')}>Create backup</button>
      {(snapshot.backup_ids||[]).length>0&&<div className="ops-downloads">{snapshot.backup_ids.slice().reverse().map(id=><a key={id} href={'/api/appliance/backups/'+id} download>↓ Download {id.slice(0,8)}</a>)}</div>}
     </section>
     <section className="ops-action-card ops-tone-danger"><h3>Server reboot</h3><p>Temporarily interrupts the cache and dashboard. Confirm only in a maintenance window.</p>
      <label className="field" htmlFor="ops-reboot"><span>Type REBOOT to confirm server reboot</span><input id="ops-reboot" value={rebootText} onChange={e=>setRebootText(e.target.value)} autoComplete="off"/></label>
      <button className="ops-danger-button" type="button" disabled={disabled||rebootText!=='REBOOT'} onClick={()=>perform('reboot','host',rebootText)}>Reboot server</button>
     </section>
    </div>
    <h3 className="dash-subtitle">Recent operations</h3>
    {!snapshot.jobs?.length&&<p className="dash-note">No operations recorded yet.</p>}
    <div className="ops-job-list" role="list" aria-label="Recent operations">
     {(snapshot.jobs||[]).slice().reverse().map(job=><article role="listitem" className="ops-job" key={job.id}>
      <div><strong>{job.action} / {nameFor(job.target)}</strong><small>{new Date(job.created_at*1000).toLocaleString()} · {job.id.slice(0,8)}</small></div>
      <StateChip state={jobStatus(job.state)}/>
     </article>)}
    </div>
   </>}
   {notice&&<p role="status" className="au-note">{notice}</p>}
  </div>
 </section></div>
}
