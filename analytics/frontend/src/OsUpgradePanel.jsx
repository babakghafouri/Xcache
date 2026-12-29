import React,{useEffect,useState} from 'react';
import {get} from './api';
import {OsPolicyPanel} from './OsPolicyPanel';

const active=job=>job&&['queued','running'].includes(job.state);
const phases=[['verifying','Verifying approved release'],['simulating','Checking exact changes'],['applying','Installing reviewed update'],['verifying-result','Verifying installed software']];
async function post(path,body){
 const r=await fetch('/api/appliance/updates/os/'+path,{method:'POST',credentials:'same-origin',cache:'no-store',headers:{'Content-Type':'application/json','X-XCache-Operation':'1'},body:JSON.stringify(body)});
 if(!r.ok)throw Error('Request rejected ('+r.status+'). Check current status before retrying.');
 return r.json();
}
function SystemInstallProgress({job,unverified}){
 if(!job)return null;
 const completed=job.state==='succeeded'&&job.phase==='completed'&&job.percent===100;
 const recovery=job.phase==='recovery-required'||job.state==='interrupted'||(job.state==='succeeded'&&!completed);
 const running=active(job)&&!recovery;
 const stageIndex=phases.findIndex(([id])=>id===job.phase);
 const title=completed?'System update complete':recovery?'System recovery review required':running?phases[stageIndex]?.[1]||'System update queued':'System update stopped';
 return <div className={'xc-update-progress '+(completed?'complete':!running?'failed':'')} role="status" aria-label="System installation progress">
   <div className="xc-update-progress-head"><div className="xc-update-progress-name"><div><strong>{title}</strong><p>{completed?'Approved software versions verified. No automatic reboot was requested.':recovery?'Use the independent management console and reviewed snapshot recovery plan. Do not retry automatically.':running?'The dashboard may reconnect. Only confirmed stages are displayed.':'Installation not confirmed. Review the current status before trying again.'}</p></div></div><b>{completed?'100%':running?'In progress':'Stopped'}</b></div>
   {(completed||running)&&<progress aria-label="System installation progress bar" {...(completed?{max:100,value:100}:{})}/>}
   {!recovery&&<ol className="xc-update-steps frontend" aria-label="System installation stages">{phases.map(([id,label],i)=><li key={id} className={completed||i<stageIndex?'done':i===stageIndex?'current':''} aria-current={i===stageIndex&&!completed?'step':undefined}><i>{completed||i<stageIndex?'✓':i+1}</i>{label}</li>)}</ol>}
   {unverified&&running&&<small>Current server status has not been verified.</small>}
 </div>;
}

function LegacyOsUpgradePanel({blocked=false,refreshKey=0}){
 const [snapshot,setSnapshot]=useState(null),[job,setJob]=useState(null),[challenge,setChallenge]=useState(null);
 const [confirm,setConfirm]=useState(''),[recovery,setRecovery]=useState(false),[busy,setBusy]=useState(false);
 const [error,setError]=useState(''),[tick,setTick]=useState(0),[uncertain,setUncertain]=useState(false);
 useEffect(()=>{
  const controller=new AbortController();
  get('appliance/updates/os/status',{},controller.signal).then(data=>{
   if(!data||typeof data.supported!=='boolean'||!Array.isArray(data.packages))throw Error('Invalid status');
   setSnapshot(data);setJob(current=>active(current)&&data.job?.id!==current.id?current:(data.job||null));setError('');setUncertain(false);
  }).catch(()=>{if(!controller.signal.aborted){setSnapshot(null);setError('Current approved update status is unavailable.');}});
  return()=>controller.abort();
 },[tick,refreshKey]);
 useEffect(()=>{
  if(!active(job)&&!snapshot?.operation_busy&&!uncertain)return;
  const timer=setTimeout(()=>setTick(v=>v+1),3000);return()=>clearTimeout(timer);
 },[job,snapshot?.operation_busy,uncertain,tick]);
 const controlsBlocked=blocked||busy||uncertain||active(job)||snapshot?.operation_busy||snapshot?.recovery_required||!!error;
 const ready=snapshot?.supported===true;
 function clear(){setChallenge(null);setConfirm('');setRecovery(false)}
 async function prepare(){
  setBusy(true);setError('');clear();
  try{setChallenge(await post('challenge',{}));}catch(e){setError(e.message);setTick(v=>v+1)}finally{setBusy(false)}
 }
 async function install(){
  setBusy(true);setError('');
  try{
   const next=await post('execute',{nonce:challenge.nonce,confirmation:confirm,out_of_band:recovery});
   if(!next||typeof next.id!=='string')throw Error('Update request status unavailable.');
   setJob(next);setTick(v=>v+1);
  }catch(e){setError('Update request result is uncertain. Check status before retrying.');setUncertain(true);setTick(v=>v+1)}
  finally{setBusy(false);clear()}
 }
 return <div className="xc-os-upgrade" role="group" aria-label="Approved system installation">
   <SystemInstallProgress job={job} unverified={!!error}/>
   {snapshot?.recovery_required&&<p role="alert">Independent system recovery review required. Other host changes are blocked.</p>}
   {error&&<small>{error}</small>}
   {ready&&!job&&<p><span className="xc-update-badge good">Approved update available</span> {snapshot.packages.length} reviewed changes.</p>}
   {!ready&&!active(job)&&!snapshot?.recovery_required&&<small>Installation requires a separately approved release and verified recovery plan.</small>}
   {ready&&!challenge&&<button type="button" className="xc-update-button primary" disabled={controlsBlocked} onClick={prepare}>Install approved system update</button>}
   {challenge&&<div className="xc-update-confirm" role="group" aria-label="Confirm approved system update">
    <strong>Confirm reviewed system update</strong>
    <p>{challenge.packages?.length||0} exact reviewed changes. Installation is restricted to that plan. No automatic reboot.</p>
    <details><summary>Review approved changes</summary><ul>{challenge.packages?.map(p=><li key={p.name}>{p.name}: {p.from} → {p.to}</li>)}</ul></details>
    <label htmlFor="xc-os-install-confirm">Type UPDATE within {challenge.expires_in} seconds.</label>
    <input id="xc-os-install-confirm" aria-label="System installation confirmation" value={confirm} onChange={e=>setConfirm(e.target.value)} autoComplete="off"/>
    <label className="xc-update-checkbox"><input type="checkbox" checked={recovery} onChange={e=>setRecovery(e.target.checked)}/> I have verified independent console access and snapshot recovery.</label>
    <div className="xc-update-actions"><button type="button" className="xc-update-button primary" disabled={controlsBlocked||confirm!=='UPDATE'||!recovery} onClick={install}>Confirm system installation</button><button type="button" className="xc-update-button secondary" disabled={busy} onClick={clear}>Cancel</button></div>
   </div>}
  </div>;
}

export function OsUpgradePanel(props){return <OsPolicyPanel {...props} scope="routine"><LegacyOsUpgradePanel {...props}/></OsPolicyPanel>}
