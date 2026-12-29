import React,{useCallback,useEffect,useRef,useState} from 'react';
import {get} from './api';
import {OsPolicyPanel} from './OsPolicyPanel';
import './update-center.css';

const labels={
 'up-to-date':'Up to date','new-version':'New version available','not-published':'No official release published',
 'network-unavailable':'GitHub unavailable','unverified-release':'Release verification failed',
 'comparison-unavailable':'Version comparison unavailable','installed-ahead':'Installed version ahead of published release',
 'diverged':'Installed and published versions have diverged','installed-unknown':'Installed revision not verified',
 'mixed':'Installed components differ','same-source':'Same source revision; local build','not-checked':'Not checked'
};
const time=value=>Number.isFinite(value)?new Date(value*1000).toLocaleString():'Not recorded';
async function post(path,body,signal){
 const r=await fetch('/api/appliance/product-release/'+path,{method:'POST',credentials:'same-origin',cache:'no-store',
  headers:{'Content-Type':'application/json','X-XCache-Operation':'1'},body:JSON.stringify(body),signal});
 if(!r.ok)throw Error('Release check unavailable ('+r.status+').');
 return r.json();
}

export function useProductRelease(){
 const [state,setState]=useState(null),[busy,setBusy]=useState(false),[error,setError]=useState('');
 const request=useRef(null);
 const check=useCallback(async(force=false)=>{
  if(request.current&&!force)return;
  request.current?.abort();
  const controller=new AbortController();request.current=controller;setBusy(true);setError('');
  try{
   const value=force?await post('check',{},controller.signal):await get('appliance/product-release/status',{},controller.signal);
   if(!value||typeof value.state!=='string')throw Error('Invalid release status');
   if(!controller.signal.aborted)setState(value);
  }catch(e){if(!controller.signal.aborted){setState(null);setError('Official release check unavailable.');}}
  finally{if(request.current===controller){request.current=null;setBusy(false);}}
 },[]);
 useEffect(()=>{check(false);const timer=setInterval(()=>check(false),1800000);return()=>{clearInterval(timer);request.current?.abort();request.current=null}},[check]);
 return {state,busy,error,check};
}

export function ProductReleaseNotice({release,onNavigate}){
 const value=release?.state;
 if(value?.state!=='new-version'||!value?.release?.tested)return null;
 return <div className="xc-product-release-notice" role="status" aria-label="XCache release notification">
  <span><strong>New XCache version available</strong> · {value.release.version}</span>
  <button type="button" onClick={()=>onNavigate('updates')}>Review update</button>
 </div>;
}

const phases=[['preflight','Review'],['protecting','Protect'],['pulling','Download'],['replacing','Install'],['verifying','Verify']];
const productActive=job=>job&&(['queued','running'].includes(job.state)||['preflight','protecting','pulling','replacing','verifying','rolling_back'].includes(job.phase));
function ProductProgress({job,unverified}){
 if(!job)return null;
 const completed=job.phase==='completed'&&job.state==='succeeded';
 const rollback=job.phase==='rolling_back'||job.phase==='rolled_back';
 const recovery=job.phase==='recovery_required'||job.state==='interrupted';
 const current=phases.findIndex(([id])=>id===job.phase);
 const active=productActive(job);
 const label=completed?'XCache update complete':rollback?(job.phase==='rolled_back'?'Previous XCache release restored':'Restoring previous release'):recovery?'Recovery required':active?'XCache update in progress':'XCache update failed';
 return <div className="xc-update-service-review" role="status" aria-label="Product update progress">
  <strong>{label}</strong>
  {completed?<progress aria-label="Product update complete" value="100" max="100"/>:active?<progress aria-label="Product update in progress"/>:null}
  <ol className="xc-update-steps frontend">{phases.map(([id,text],index)=><li key={id} className={completed||index<current?'done':index===current?'current':''}><i>{completed||index<current?'✓':index+1}</i>{text}</li>)}</ol>
  <small>{unverified?'Connection interrupted. Reconnect to verify the retained job. ':''}Only confirmed worker stages are shown. Download percentage is unavailable.</small>
 </div>;
}

export function ProductVersionCard({release,revision,onCheck,onBusy,disabled,children}){
 const [installation,setInstallation]=useState(null),[installError,setInstallError]=useState(''),[review,setReview]=useState(false),[typed,setTyped]=useState(''),[recovery,setRecovery]=useState(false),[submitting,setSubmitting]=useState(false);
 const refreshInstall=useCallback(async()=>{
   try{const data=await get('appliance/product-release/install/status');if(typeof data?.supported!=='boolean')throw Error('Invalid status');setInstallation(current=>productActive(current?.job)&&data.job?.id!==current.job.id?{...current,supported:false}:data);setInstallError('')}
   catch(e){setInstallError('Product install status not verified.');}
 },[]);
 useEffect(()=>{refreshInstall();const timer=setInterval(refreshInstall,productActive(installation?.job)?2000:15000);return()=>clearInterval(timer)},[refreshInstall,installation?.job?.state,installation?.job?.phase,release?.state?.checked_at]);
 useEffect(()=>{onBusy?.(!!(productActive(installation?.job)||submitting));return()=>onBusy?.(false)},[onBusy,installation?.job?.state,installation?.job?.phase,submitting]);
 const install=async()=>{
   if(submitting||typed!=='UPDATE'||!recovery||!installation?.supported)return;
   setSubmitting(true);setInstallError('');
   try{const challenge=await post('install/challenge',{});const job=await post('install/execute',{nonce:challenge.nonce,confirmation:'UPDATE',out_of_band:true});
       setInstallation({supported:false,job});setReview(false);setTyped('');setRecovery(false);}
   catch(e){setInstallError('Request outcome needs verification. Check the retained operation before retrying.');}
   finally{setSubmitting(false);refreshInstall();}
 };

 const value=release?.state;
 const status=release?.error?'network-unavailable':value?.state||'not-checked';
 const published=value?.release;
 const installed=status==='up-to-date'&&published?.version?published.version:(revision||'Not recorded');
 const tone=status==='new-version'?'good':status==='up-to-date'?'good':['unverified-release','diverged','mixed'].includes(status)?'warn':'neutral';
 return <section className="xc-update-card" aria-labelledby="xc-version-title">
  <header className="xc-update-card-head">{children}<div><h2 id="xc-version-title">XCache version</h2><p>Official tested product releases</p></div></header>
  <strong className="xc-update-value">{installed}</strong>
  <span className={'xc-update-badge '+tone} role="status">{release?.busy?'Checking GitHub…':(labels[status]||'Version status unavailable')}</span>
  {published&&<div className="xc-update-facts"><span>Latest tested release</span><strong>{published.version}</strong></div>}
  <div className="xc-update-facts"><span>Last GitHub check</span><strong>{time(value?.checked_at)}</strong></div>
  {value?.cached&&<small>Showing the recent check result. A new online check is limited to once per minute.</small>}
  {status==='not-published'&&<small>The public XCache repository has no supported stable release published yet. This is not an up-to-date result.</small>}
  {status==='network-unavailable'&&<small>GitHub did not return verifiable release information. Current version status is unknown.</small>}
  {status==='unverified-release'&&<small>The published assets, tested commit or required validation could not be verified. Installation is blocked.</small>}
  {status==='new-version'&&<small>Official release metadata and tested commit verified. Installation additionally requires local signature and recovery approval.</small>}
  {status==='same-source'&&<small>Source revision matches the release, but official image identities are not confirmed.</small>}
  {status==='installed-ahead'&&<small>Your installed source is ahead of the published release. Downgrade is not offered.</small>}
  {status==='diverged'&&<small>Installed source is not an ancestor of the published release. Review compatibility before updating.</small>}
  <div className="xc-update-actions">
   <button type="button" className="xc-update-button secondary" onClick={onCheck} disabled={disabled||release?.busy}>Check now</button>
   {status==='new-version'&&<button type="button" className="xc-update-button primary" disabled={disabled||!installation?.supported||!!installError||productActive(installation?.job)||submitting} onClick={()=>setReview(true)}>Install</button>}
  </div>
  {status==='new-version'&&!installation?.supported&&<small className="xc-update-muted">Product installation requires the trusted release worker and a reviewed recovery plan.</small>}
  {review&&installation?.supported&&<div className="xc-update-service-review">
   <strong>Install XCache {published?.version}</strong>
   <small>Only the signed reviewed Backend and Frontend pair. The dashboard may disconnect; active cache, collector and database containers remain outside the replacement scope. Independent recovery and verified snapshot are required.</small>
   <label className="xc-update-checkbox"><input type="checkbox" checked={recovery} onChange={e=>setRecovery(e.target.checked)}/>Independent recovery access and verified snapshot are ready</label>
   <label>Type UPDATE<input value={typed} onChange={e=>setTyped(e.target.value)} autoComplete="off"/></label>
   <div className="xc-update-actions"><button type="button" className="xc-update-button secondary" onClick={()=>setReview(false)} disabled={submitting}>Cancel</button><button type="button" className="xc-update-button primary" onClick={install} disabled={disabled||typed!=='UPDATE'||!recovery||submitting}>Confirm install</button></div>
  </div>}
  {installError&&(installation?.job||review)&&<small role="alert">{installError}</small>}
  <ProductProgress job={installation?.job} unverified={!!installError}/>
 </section>;
}

export function KernelUpdateCard({kernel,children,blocked=false,refreshKey=0,onBusy}){
 const known=kernel?.candidate_state==='cached'||kernel?.candidate_state==='partial';
 const list=kernel?.candidates||[];
 const candidate=list.find(row=>row.package?.startsWith('linux-image'));
 const installed=Array.isArray(kernel?.installed_images)?kernel.installed_images:null;
 return <section className="xc-update-card xc-kernel-card" aria-labelledby="xc-kernel-title">
  <header className="xc-update-card-head">{children}<div><h2 id="xc-kernel-title">Kernel update</h2><p>Separate from operating system packages</p></div></header>
  <div className="xc-update-facts"><span>Running kernel</span><strong>{kernel?.running||'Unknown'}</strong></div>
  <div className="xc-update-facts"><span>Installed kernel images</span><strong>{installed?installed.length:'Unknown'}</strong></div>
  <div className="xc-update-facts"><span>Kernel update candidates</span><strong>{known?(kernel.candidate_count+(kernel.candidate_state==='partial'?' (partial)':'')):'Unknown'}</strong></div>
  {candidate&&<div className="xc-update-facts"><span>Image/package candidate</span><strong>{candidate.candidate}</strong></div>}
  <span className={'xc-update-badge '+(kernel?.reboot_required?'warn':'neutral')}>{kernel?.reboot_required===true?(kernel.kernel_reboot_requested===true?'Kernel reboot requested':'Host reboot requested'):kernel?.reboot_required===false?'No reboot marker':'Reboot status unknown'}</span>
  <small>From the host's local package index. Running and installed kernels are distinct; a reboot marker is not a reboot command.</small>
  {(installed?.length>0||list.length>0)&&<details><summary>Review kernel versions</summary>
   {installed?.map(row=><p key={row.package}>{row.package}: {row.version}{row.running?' (running)':''}</p>)}
   {list.map(row=><p key={row.package}>{row.package}: {row.installed} → {row.candidate}</p>)}
  </details>}
  <OsPolicyPanel scope="kernel" blocked={blocked} refreshKey={refreshKey} onBusy={onBusy}>
   <button type="button" className="xc-update-button primary" disabled>Install kernel update</button>
   <small>Requires a separately reviewed maintenance window, verified snapshot and independent recovery access. No automatic reboot.</small>
  </OsPolicyPanel>
 </section>;
}
