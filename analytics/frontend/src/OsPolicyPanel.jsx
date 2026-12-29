import React,{useEffect,useState} from 'react';
import {get} from './api';

const active=job=>job&&['queued','running'].includes(job.state);
const labels={routine:'System updates',kernel:'Kernel updates'};
const stages={prepare:[['checking','Checking signed repositories'],['reviewing','Reviewing exact package changes'],['downloading','Preparing verified software']],apply:[['verifying','Verifying approved release'],['simulating','Checking exact changes'],['applying','Installing reviewed update'],['verifying-result','Verifying installed software']]};
async function post(path,body){
 const r=await fetch('/api/appliance/updates/policy/'+path,{method:'POST',credentials:'same-origin',cache:'no-store',headers:{'Content-Type':'application/json','X-XCache-Operation':'1'},body:JSON.stringify(body)});
 if(!r.ok)throw Error('Request rejected ('+r.status+'). Check current status before retrying.');
 return r.json();
}
function OperationProgress({job,stale}){
 if(!job)return null;
 const completed=job.state==='succeeded'&&job.phase==='completed'&&job.percent===100;
 const failed=job.state==='failed'||job.phase==='recovery-required'||job.state==='interrupted'||(job.state==='succeeded'&&!completed);
 const running=active(job)&&!failed;
 const steps=stages[job.operation]||[];
 const index=steps.findIndex(([id])=>id===job.phase);
 const recovery=job.phase==='recovery-required'||(job.operation==='apply'&&job.state==='interrupted');
 const title=completed?(job.operation==='prepare'?'Signed update plan ready':job.kind==='kernel'?'Kernel update installed':'System update installed'):
   recovery?'Independent recovery review required':running?steps[index]?.[1]||'Update operation queued':'Update operation stopped';
 return <div className={'xc-update-progress '+(completed?'complete':failed?'failed':'')} role="status" aria-label="Policy update progress">
  <div className="xc-update-progress-head"><div className="xc-update-progress-name"><div><strong>{title}</strong>
   <p>{completed?(job.operation==='prepare'?'Review the exact plan before installing.':job.reboot_required?'New kernel installed; reboot remains a separate operator action.':'Installed software verified. No automatic reboot.'):(recovery?'Use the independent recovery plan. Do not retry automatically.':running?'Only verified stages are displayed.':'Review current status before retrying.')}</p>
  </div></div><b>{completed?'100%':running?'In progress':'Stopped'}</b></div>
  {(completed||running)&&<progress aria-label="Policy update progress bar" {...(completed?{max:100,value:100}:{})}/>}
  {!recovery&&<ol className="xc-update-steps frontend">{steps.map(([id,label],i)=><li key={id} className={completed||i<index?'done':i===index?'current':''} aria-current={i===index&&!completed?'step':undefined}><i>{completed||i<index?'✓':i+1}</i>{label}</li>)}</ol>}
  {stale&&running&&<small>Current server status has not been verified.</small>}
 </div>;
}
function Plan({plan}){
 if(!plan)return null;
 return <div><p>{plan.count} reviewed changes{plan.deferred?' · '+plan.deferred+' changes deferred to another scope or review':''}.</p>
  <details><summary>Review exact changes</summary><ul>{plan.items?.map(p=><li key={p.name+':'+p.arch}>{p.name}: {p.from??'New dependency'} → {p.to}</li>)}</ul></details>
 </div>;
}

export function OsPolicyPanel({blocked=false,refreshKey=0,scope='both',onBusy,onReady,children}){
 const [snapshot,setSnapshot]=useState(null),[job,setJob]=useState(null),[challenge,setChallenge]=useState(null);
 const [confirm,setConfirm]=useState(''),[recover,setRecover]=useState(false),[busy,setBusy]=useState(false);
 const [error,setError]=useState(''),[tick,setTick]=useState(0),[uncertain,setUncertain]=useState(false);
 useEffect(()=>{
  const controller=new AbortController();
  get('appliance/updates/policy/status',{},controller.signal).then(d=>{
   if(!d||typeof d.supported!=='boolean'||!d.plans||typeof d.plans!=='object')throw Error('Invalid update status');
   setSnapshot(d);setJob(current=>active(current)&&d.job?.id!==current.id?current:(d.job||null));setError('');setUncertain(false);
  }).catch(()=>{if(!controller.signal.aborted)setError('Current update policy status is unavailable.');});
  return()=>controller.abort();
 },[tick,refreshKey]);
 useEffect(()=>{
  if(!active(job)&&!snapshot?.operation_busy&&!uncertain)return;
  const timer=setTimeout(()=>setTick(v=>v+1),3000);return()=>clearTimeout(timer);
 },[job,snapshot?.operation_busy,uncertain,tick]);
 useEffect(()=>{onBusy?.(!!(active(job)||snapshot?.operation_busy||snapshot?.recovery_required||uncertain));return()=>onBusy?.(false)},[onBusy,job?.state,snapshot?.operation_busy,snapshot?.recovery_required,uncertain]);
 useEffect(()=>{onReady?.(!!snapshot?.supported);return()=>onReady?.(false)},[onReady,snapshot?.supported]);
 const controlsBlocked=blocked||busy||uncertain||active(job)||snapshot?.operation_busy||snapshot?.recovery_required||!!error;
 const visible=snapshot?.supported||snapshot?.recovery_required||active(job)||snapshot?.operation_busy||job;
 const visibleJob=scope==='both'||job?.kind===scope?job:null;
 const visibleHistory=(snapshot?.history||[]).filter(item=>scope==='both'||item.kind===scope);
 function clear(){setChallenge(null);setConfirm('');setRecover(false)}
 async function review(kind){
  setBusy(true);setError('');clear();
  try{
   const next=await post('challenge',{kind,action:'prepare'});
   const accepted=await post('execute',{kind,action:'prepare',nonce:next.nonce,confirmation:'REVIEW',out_of_band:false});
   if(!accepted||typeof accepted.id!=='string')throw Error('Unconfirmed review');
   setJob(accepted);setTick(v=>v+1);
  }catch(e){setError('Review result is uncertain. Check status before retrying.');setUncertain(true);setTick(v=>v+1)}
  finally{setBusy(false)}
 }
 async function prepareInstall(kind){
  setBusy(true);setError('');clear();
  try{const p=await post('challenge',{kind,action:'apply'});setChallenge({...p,kind})}
  catch(e){setError(e.message);setTick(v=>v+1)}
  finally{setBusy(false)}
 }
 async function install(){
  setBusy(true);setError('');
  try{
   const accepted=await post('execute',{kind:challenge.kind,action:'apply',nonce:challenge.nonce,confirmation:confirm,out_of_band:recover});
   if(!accepted||typeof accepted.id!=='string')throw Error('Unconfirmed update');
   setJob(accepted);setTick(v=>v+1);
  }catch(e){setError('Update request result is uncertain. Check status before retrying.');setUncertain(true);setTick(v=>v+1)}
  finally{setBusy(false);clear()}
 }
 if(!visible)return <>{children}<small>{scope==='kernel'?'Kernel web installation requires separately reviewed boot and recovery enrollment.':'Routine web updates require the one-time reviewed Ubuntu policy.'}</small></>;
 return <div className="xc-os-upgrade" role="group" aria-label={scope==='routine'?'Routine update controls':scope==='kernel'?'Kernel update controls':'Routine and kernel updates'}>
  <OperationProgress job={visibleJob} stale={!!error}/>
  {snapshot?.recovery_required&&<p role="alert">Independent system recovery review required. Other host changes are blocked.</p>}
  {error&&<small>{error}</small>}
  {['routine','kernel'].filter(kind=>scope==='both'||kind===scope).map(kind=>{
   const allowed=snapshot?.supported&&(kind==='routine'||snapshot?.kernel_supported);
   const plan=snapshot?.plans?.[kind];
   return <div className="xc-update-service-review" key={kind} role="group" aria-label={labels[kind]}>
    <strong>{labels[kind]}</strong>
    <p>{kind==='routine'?'Signed Ubuntu packages for the current release. Kernel changes are reviewed separately.':'Install a separate new kernel while retaining the current bootable kernel. Reboot is never automatic.'}</p>
    {!allowed&&<small>{kind==='kernel'?'Matching boot and recovery enrollment is required.':'Reviewed update policy is not available.'}</small>}
    {plan&&<Plan plan={plan}/>}
    <div className="xc-update-actions">
     <button type="button" className="xc-update-button secondary" disabled={!allowed||controlsBlocked||!!challenge} onClick={()=>review(kind)}>{kind==='routine'?'Review system updates':'Review kernel update'}</button>
     <button type="button" className="xc-update-button primary" disabled={!allowed||!plan||controlsBlocked||!!challenge} onClick={()=>prepareInstall(kind)}>{kind==='routine'?'Install system updates':'Install kernel update'}</button>
    </div>
   </div>
  })}
  {visibleHistory.length>0&&<details><summary>Recent update operations</summary><ul>{visibleHistory.map(j=><li key={j.id}>{labels[j.kind]} · {j.operation==='prepare'?'Review':'Install'} · {j.state}{Number.isFinite(j.finished_at)?' · '+new Date(j.finished_at*1000).toLocaleString():''}</li>)}</ul></details>}
  {challenge&&<section className="xc-update-confirm" role="group" aria-label="Confirm policy update">
   <strong>Confirm {challenge.kind==='kernel'?'kernel':'system'} update</strong>
   <p>Install only the exact signed plan shown below. This may interrupt services. No automatic reboot is requested.</p>
   <Plan plan={challenge.plan}/>
   <label htmlFor="xc-policy-confirm">Type UPDATE within {challenge.expires_in} seconds.</label>
   <input id="xc-policy-confirm" aria-label="Policy installation confirmation" value={confirm} onChange={e=>setConfirm(e.target.value)} autoComplete="off"/>
   <label className="xc-update-checkbox"><input type="checkbox" checked={recover} onChange={e=>setRecover(e.target.checked)}/> I have a current maintenance window and independent recovery access.</label>
   <div className="xc-update-actions"><button type="button" className="xc-update-button primary" disabled={controlsBlocked||confirm!=='UPDATE'||!recover} onClick={install}>Confirm policy installation</button><button type="button" className="xc-update-button secondary" onClick={clear} disabled={busy}>Cancel</button></div>
  </section>}
 </div>;
}
