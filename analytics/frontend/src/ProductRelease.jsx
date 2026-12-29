import React,{useCallback,useEffect,useRef,useState} from 'react';
import {get} from './api';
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
 return <aside className="xc-product-release-notice" role="status" aria-label="XCache release notification">
  <span><strong>New XCache version available</strong> · {value.release.version}</span>
  <button type="button" onClick={()=>onNavigate('updates')}>Review update</button>
 </aside>;
}

export function ProductVersionCard({release,revision,onCheck,disabled,children}){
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
   {status==='new-version'&&<button type="button" className="xc-update-button primary" disabled>Install</button>}
  </div>
  {status==='new-version'&&<small className="xc-update-muted">Product installation requires the trusted release worker and a reviewed recovery plan.</small>}
 </section>;
}

export function KernelUpdateCard({kernel,children}){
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
  <button type="button" className="xc-update-button primary" disabled>Install kernel update</button>
  <small>Requires a separately reviewed maintenance window, verified snapshot and independent recovery access. No automatic reboot.</small>
 </section>;
}
