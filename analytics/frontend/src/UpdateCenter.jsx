import React,{useEffect,useState} from 'react';
import {get} from './api';
import './update-center.css';
import {OsUpgradePanel} from './OsUpgradePanel';
import {ProductVersionCard,KernelUpdateCard} from './ProductRelease';
import {ServiceUpdateFlow} from './ServiceUpdateFlow';

const services=[
 ['lancache','XCache','Cache engine','layers'],
 ['lancache-analytics-clickhouse-1','ClickHouse','Analytics database','database'],
 ['lancache-analytics-collector-1','Collector','Traffic collection','signal'],
 ['lancache-analytics-backend-1','Backend','Control and analytics','server'],
 ['lancache-analytics-frontend-1','Frontend','Web dashboard','screen']
];
const active=job=>!!job&&['queued','running'].includes(job.state);
const time=v=>Number.isFinite(v)?new Date(v*1000).toLocaleString():'Not recorded';
const count=p=>p?.state==='cached'?String(p.count):p?.state==='partial'?p.count+' (partial)':'Unknown';
const statusLabel={
 'local-same':['Checking required','neutral','Local version matches; online availability is not checked.'],
 'local-different':['Review needed','warn','A local version differs; this does not prove a newer release exists.'],
 'local-unknown':['Not checked','neutral','The local update candidate is unavailable.'],
 'unavailable':['Unavailable','neutral','Service status could not be verified.']
};
const stages=[
 ['queued','Request accepted'],
 ['running','Checking online'],
 ['succeeded','Check complete']
];
async function post(path,body){
 const r=await fetch('/api/appliance/updates/'+path,{method:'POST',credentials:'same-origin',cache:'no-store',headers:{'Content-Type':'application/json','X-XCache-Operation':'1'},body:JSON.stringify(body)});
 if(!r.ok)throw Error('Request rejected ('+r.status+'). Check current status before retrying.');
 return r.json();
}

function Glyph({type}){
 const paths={
  layers:<><path d="m3 7 9-5 9 5-9 5-9-5Z"/><path d="m3 12 9 5 9-5M3 17l9 5 9-5"/></>,
  database:<><ellipse cx="12" cy="5" rx="8" ry="3"/><path d="M4 5v14c0 1.7 3.6 3 8 3s8-1.3 8-3V5M4 12c0 1.7 3.6 3 8 3s8-1.3 8-3"/></>,
  signal:<><path d="M3 20h18M6 17v-6m6 6V7m6 10V3"/></>,
  server:<><rect x="3" y="3" width="18" height="7" rx="2"/><rect x="3" y="14" width="18" height="7" rx="2"/><path d="M7 6.5h.01M7 17.5h.01M13 6.5h4M13 17.5h4"/></>,
  screen:<><rect x="3" y="3" width="18" height="14" rx="2"/><path d="M8 21h8m-4-4v4"/></>,
  update:<><path d="M20 6v5h-5M4 18v-5h5"/><path d="M5.2 9a7.5 7.5 0 0 1 12.6-4L20 8M4 16l2.2 3A7.5 7.5 0 0 0 18.8 15"/></>,
  shield:<><path d="M12 3 4 6v5c0 5 3.5 8 8 10 4.5-2 8-5 8-10V6l-8-3Z"/><path d="m8 12 3 3 5-6"/></>,
  check:<path d="m5 12 4 4L19 6"/>,
  clock:<><circle cx="12" cy="12" r="9"/><path d="M12 7v5l3 2"/></>,
  arrow:<path d="M5 12h14m-6-6 6 6-6 6"/>
 };
 return <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.7" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">{paths[type]||paths.layers}</svg>;
}
function Badge({tone='neutral',children}){return <span className={'xc-update-badge '+tone}>{children}</span>;}
function CheckProgress({job,unverified}){
 if(!job)return null;
 const good=job.state==='succeeded';
 const running=active(job);
 const failed=!good&&!running;
 const current=stages.findIndex(([state])=>state===job.state);
 const status=good?'Update check complete':job.state==='queued'?'Update check queued':job.state==='running'?'Checking for updates':job.state==='interrupted'?'Update check interrupted':'Update check failed';
 return <div className={'xc-update-progress '+(good?'complete':failed?'failed':'')} role="status" aria-label="System update check progress">
  <div className="xc-update-progress-head"><div className="xc-update-progress-name"><span className="xc-update-icon"><Glyph type={good?'check':running?'update':'clock'}/></span><div><strong>{status}</strong><p>{good?'Update information refreshed. No software installed.':failed?'No software was installed. Review service status before trying again.':unverified?'Waiting for the server to confirm current progress.':'Refreshing trusted update information. No software is being installed.'}</p></div></div><b>{good?'100%':running?'In progress':'Stopped'}</b></div>
  {(good||running)&&<progress aria-label="Update check progress" {...(good?{max:100,value:100}:{})}/>}
  <ol className="xc-update-steps" aria-label="Update check stages">{stages.map(([id,label],i)=><li key={id} className={good||i<current?'done':i===current?'current':''} aria-current={i===current&&!good?'step':undefined}><i>{good||i<current?'✓':i+1}</i>{label}</li>)}</ol>
  <small>{unverified&&running?'Current server status has not been verified. ':''}{job.finished_at?'Finished: '+time(job.finished_at):'Progress is shown from the server’s confirmed stages; exact percentage is not available during the check.'}</small>
 </div>;
}

const frontendStages=[
 ['preflight','Reviewing release'],['protecting','Saving recovery'],['pulling','Downloading release'],
 ['replacing','Replacing Frontend'],['verifying','Verifying health']
];
function FrontendProgress({job,unverified}){
 if(!job)return null;
 const completed=job.state==='succeeded'&&job.phase==='completed';
 const rollingBack=job.phase==='rolling_back';
 const rolledBack=job.phase==='rolled_back';
 const running=active(job);
 const reviewRequired=job.phase==='recovery_required'||job.state==='interrupted'||(job.state==='succeeded'&&!completed);
 const stageIndex=frontendStages.findIndex(([id])=>id===job.phase);
 const title=completed?'Frontend update complete':rolledBack?'Frontend restored to previous release':reviewRequired?'Recovery review required':rollingBack?'Restoring previous Frontend':running?frontendStages[stageIndex]?.[1]||'Frontend update queued':'Frontend update stopped';
 return <div className={'xc-update-progress '+(completed?'complete':!running?'failed':'')} role="status" aria-label="Frontend update progress">
  <div className="xc-update-progress-head"><div className="xc-update-progress-name"><span className="xc-update-icon"><Glyph type={completed?'check':running?'update':'shield'}/></span><div><strong>{title}</strong><p>{completed?'Approved release is running and healthy.':rolledBack?'Previous software is running and healthy after automatic recovery.':reviewRequired?'Use the independent management console to review the saved recovery record.':running?'The dashboard may reconnect. If disconnected, sign in again to check the confirmed result.':'The update did not complete; review status before retrying.'}</p></div></div><b>{completed?'100%':running?'In progress':'Stopped'}</b></div>
  {(completed||running)&&<progress aria-label="Frontend update progress" {...(completed?{max:100,value:100}:{})}/>}
  {!rollingBack&&!rolledBack&&!reviewRequired&&<ol className="xc-update-steps frontend" aria-label="Frontend update stages">{frontendStages.map(([id,label],i)=><li key={id} className={completed||i<stageIndex?'done':i===stageIndex?'current':''} aria-current={i===stageIndex&&!completed?'step':undefined}><i>{completed||i<stageIndex?'✓':i+1}</i>{label}</li>)}</ol>}
  <small>{unverified&&running?'Current server status has not been verified. ':''}{job.finished_at?'Finished: '+time(job.finished_at):'Only confirmed worker stages are shown. Download percentage is not available.'}</small>
 </div>;
}

export function UpdateCenter({release}){
 const [snapshot,setSnapshot]=useState(null),[error,setError]=useState(''),[busy,setBusy]=useState(true),[attempt,setAttempt]=useState(0);
 const [plan,setPlan]=useState(null),[working,setWorking]=useState(''),[selected,setSelected]=useState(null),[job,setJob]=useState(null),[refreshError,setRefreshError]=useState('');
 const [serviceBusy,setServiceBusy]=useState(false),[productBusy,setProductBusy]=useState(false),[routineBusy,setRoutineBusy]=useState(false),[kernelBusy,setKernelBusy]=useState(false),[policyReady,setPolicyReady]=useState(false);
 const [frontendJob,setFrontendJob]=useState(null),[frontendChallenge,setFrontendChallenge]=useState(null),[frontendConfirm,setFrontendConfirm]=useState(''),[consoleConfirmed,setConsoleConfirmed]=useState(false);
 useEffect(()=>{
  const controller=new AbortController();setBusy(true);setError('');
  get('appliance/updates/status',{},controller.signal).then(data=>{
   if(!data||typeof data!=='object'||!Array.isArray(data.containers)||!data.packages)throw Error('Invalid inventory');
   setSnapshot(data);
   // A delayed status response must not turn a submitted job into a false success.
   setJob(current=>data.refresh_job|| (active(current)?current:null));
   setFrontendJob(current=>data.frontend_update_job||(active(current)?current:null));
  }).catch(()=>{if(!controller.signal.aborted)setError('Update inventory unavailable. Check the host management service.');}).finally(()=>{if(!controller.signal.aborted)setBusy(false)});
  return()=>controller.abort();
 },[attempt]);
 useEffect(()=>{
  if(!(active(job)||active(frontendJob)||snapshot?.operation_busy||serviceBusy||productBusy||routineBusy||kernelBusy)||busy)return;
  const timer=setTimeout(()=>setAttempt(v=>v+1),3000);return()=>clearTimeout(timer);
 },[job,frontendJob,busy,attempt,snapshot?.operation_busy,serviceBusy,productBusy,routineBusy,kernelBusy]);
 const pkg=snapshot?.packages;
 const backend=snapshot?.containers.find(c=>c.name==='lancache-analytics-backend-1');
 const frontend=snapshot?.containers.find(c=>c.name==='lancache-analytics-frontend-1');
 const revisions=[backend?.running?.revision,frontend?.running?.revision];
 const revision=revisions.every(v=>typeof v==='string'&&/^[a-f0-9]{7,40}$/i.test(v))?(revisions[0]===revisions[1]?revisions[0].slice(0,12):'Mixed revisions'):'Not recorded';
 const row=snapshot?.containers.find(c=>c.name===selected);
 const selectedService=services.find(s=>s[0]===selected);
 const blocked=busy||!!working||active(job)||active(frontendJob)||!!snapshot?.operation_busy||serviceBusy||productBusy||routineBusy||kernelBusy;
 const frontendReady=snapshot?.frontend_update_supported===true;
 const stale=!!error||(!snapshot);
 async function prepareFrontend(){
  setWorking('frontend-prepare');setError('');setFrontendChallenge(null);setFrontendConfirm('');setConsoleConfirmed(false);
  try{setFrontendChallenge(await post('frontend/challenge',{}));}catch(e){setError(e.message)}finally{setWorking('')}
 }
 async function installFrontend(){
  setWorking('frontend-submit');setError('');
  try{
   const next=await post('frontend/execute',{nonce:frontendChallenge.nonce,confirmation:frontendConfirm,out_of_band:consoleConfirmed});
   if(!next||typeof next.id!=='string')throw Error('Update request status unavailable.');
   setFrontendJob(next);
  }catch(e){setError('Update request result is uncertain. Sign in again or check current status before retrying.');setAttempt(v=>v+1)}
  finally{setWorking('');setFrontendChallenge(null);setFrontendConfirm('');setConsoleConfirmed(false);setSelected(null)}
 }
 async function refresh(){
  // Online index-only check: one operator click immediately obtains and
  // consumes its existing actor-bound nonce. Installation remains separate.
  setWorking('submit');setError('');setRefreshError('');setPlan(null);
  try{
   const confirmation=await post('challenge',{});
   if(!confirmation||typeof confirmation.nonce!=='string'||!/^[a-f0-9]{64}$/.test(confirmation.nonce))throw Error('Update check authorization unavailable.');
   const next=await post('refresh',{nonce:confirmation.nonce,confirmation:'REFRESH'});
   if(!next||!['queued','running','succeeded','failed','interrupted'].includes(next.state))throw Error('Update check request status unavailable.');
   setJob(next);
  }catch(e){setRefreshError('Update check request was not confirmed. Current status is being refreshed; review before retrying.');setAttempt(v=>v+1)}
  finally{setWorking('')}
 }
 async function preview(){
  setWorking('review');setError('');setPlan(null);
  try{setPlan(await post('preview',{}));}catch(e){setError(e.message)}finally{setWorking('')}
 }
 return <div className="apps-page appliance-operations xc-update-center">
  <section className="xc-update-hero" aria-labelledby="xc-update-title">
   <div className="xc-update-hero-copy">
    <div className="xc-update-kicker"><span className="xc-update-brand-mark"><Glyph type="layers"/></span> XCache · Control Center</div>
    <h1 id="xc-update-title">Update Center</h1>
    <p>Keep your system and services ready for the next release.</p>
    <div className="xc-update-hero-status"><Glyph type="shield"/><span>Operator controlled · No automatic installation or reboot</span></div>
   </div>
   <div className="xc-update-hero-visual" aria-hidden="true"><div className="xc-update-halo outer"/><div className="xc-update-halo inner"/><div className="xc-update-hub"><Glyph type="update"/></div><span className="xc-update-orbit top"><Glyph type="server"/></span><span className="xc-update-orbit bottom"><Glyph type="shield"/></span></div>
  </section>
  {error&&<div className="xc-update-alert" role="alert">{error}</div>}
  {refreshError&&<div className="xc-update-alert" role="alert">{refreshError}</div>}
  {busy&&!active(job)&&!active(frontendJob)&&<div className="xc-update-loading" role="status"><progress aria-label="Reading update status"/>Checking current status…</div>}
  <div className="xc-update-top-grid">
   <ProductVersionCard release={release} revision={revision} disabled={blocked} onBusy={setProductBusy}
    onCheck={()=>{setAttempt(v=>v+1);release?.check(true)}}><span className="xc-update-icon"><Glyph type="layers"/></span></ProductVersionCard>
   <section className="xc-update-card" aria-labelledby="xc-system-title">
    <header className="xc-update-card-head"><span className="xc-update-icon"><Glyph type="server"/></span><div><h2 id="xc-system-title">System update</h2><p>{snapshot?.os?.PRETTY_NAME||'Operating system not verified'}</p></div></header>
    <div className="xc-update-system-count"><strong className="xc-update-value">{count(pkg)}</strong><span>Available candidates</span></div>
    <div className="xc-update-facts"><span>Last online check</span><strong>{time(snapshot?.last_refresh)}</strong></div>
    <small>Checked against the local update list. Online check refreshes this list only.</small>
    <div className="xc-update-actions">
     <button type="button" className="xc-update-button secondary" disabled={blocked||stale||!snapshot?.refresh_supported||!!frontendChallenge} onClick={refresh}>Check for updates</button>
     {!policyReady&&<button type="button" className="xc-update-button primary" aria-label="Review system update" disabled={blocked||stale||!!frontendChallenge} onClick={preview}>Update <Glyph type="arrow"/></button>}
    </div>
    {!snapshot?.refresh_supported&&!active(job)&&<small>Online check is unavailable on this host.</small>}
    {!policyReady&&<small className="xc-update-muted">Update reviews the candidate list. Approved installation is shown separately.</small>}
    <OsUpgradePanel blocked={!!blocked||!!frontendChallenge} refreshKey={attempt} onBusy={setRoutineBusy} onReady={setPolicyReady}/>
   </section>
   <KernelUpdateCard kernel={snapshot?.kernel} blocked={!!blocked||!!frontendChallenge} refreshKey={attempt} onBusy={setKernelBusy}><span className="xc-update-icon"><Glyph type="server"/></span></KernelUpdateCard>
  </div>
  {working&&<div className="xc-update-loading" role="status"><progress aria-label="Preparing update"/>{working==='review'?'Reviewing update plan…':working==='frontend-prepare'?'Preparing Frontend update…':working==='frontend-submit'?'Submitting Frontend update…':'Submitting update check…'}</div>}
  <CheckProgress job={job} unverified={!!error}/>
  <FrontendProgress job={frontendJob} unverified={!!error}/>
  {plan&&<section className="xc-update-card xc-update-review" role="group" aria-label="System update review">
   <header className="xc-update-card-head"><span className="xc-update-icon"><Glyph type="shield"/></span><div><h2>Update review</h2><p>{plan.state==='simulated'?plan.count+' planned changes · '+plan.protected_count+' require special review':'Update review unavailable'}</p></div></header>
   <Badge tone="warn">Installation not enabled</Badge>
   <p>Nothing has been installed. A tested maintenance and recovery plan is required before software can be updated from this panel.</p>
   {plan.items?.length>0&&<details><summary>Review changes</summary><ul>{plan.items.map((p,i)=><li key={i}>{p.package}: {p.installed??'Not installed'} → {p.candidate}{p.protected||p.new_dependency?' (requires review)':''}</li>)}</ul></details>}
   <div className="xc-update-actions"><button type="button" className="xc-update-button primary" disabled>Install update</button><button type="button" className="xc-update-button secondary" onClick={()=>setPlan(null)}>Close</button></div>
  </section>}
  <section className="xc-update-card xc-update-services" aria-labelledby="xc-services-title">
   <header className="xc-update-card-head"><span className="xc-update-icon"><Glyph type="signal"/></span><div><h2 id="xc-services-title">Service updates</h2><p>Select a service to review its update. Only a separately approved release can be installed.</p></div></header>
   <div className="xc-update-service-list" role="list" aria-label="XCache services">
    {services.map(([id,name,description,glyph])=>{
      const c=snapshot?.containers.find(v=>v.name===id);
      const [label,tone]=id==='lancache-analytics-frontend-1'&&frontendReady?['Approved release','good']:(statusLabel[c?.state]||statusLabel.unavailable);
      return <div className="xc-update-service" key={id} role="listitem">
       <div className="xc-update-service-name"><span className="xc-update-icon"><Glyph type={glyph}/></span><div><strong>{name}</strong><small>{description}</small></div></div>
       <Badge tone={tone}>{label}</Badge>
       <button type="button" className="xc-update-button secondary" disabled={!c?.running||blocked||stale||!!frontendChallenge} aria-label={'Review update '+name} onClick={()=>{setSelected(id);setFrontendChallenge(null)}}>Update <Glyph type="arrow"/></button>
      </div>
    })}
   </div>
   {row&&selectedService&&!['lancache','lancache-analytics-collector-1'].includes(selected)&&<div className="xc-update-service-review" role="group" aria-label="Service update review">
    <div className="xc-update-card-head"><span className="xc-update-icon"><Glyph type={selectedService[3]}/></span><div><h3>{selectedService[1]}</h3><p>{(statusLabel[row.state]||statusLabel.unavailable)[2]}</p></div></div>
    {selected==='lancache-analytics-frontend-1'&&frontendReady?<><Badge tone="good">Approved release available</Badge><p>Only Frontend will be replaced; the previous release is retained for health-check rollback. The dashboard may disconnect briefly. Use an independent management console if recovery is needed.</p>
     {frontendChallenge?<div className="xc-update-confirm" role="group" aria-label="Confirm Frontend update">
      <label htmlFor="xc-frontend-confirm">Type UPDATE within 60 seconds.</label><input id="xc-frontend-confirm" aria-label="Frontend update confirmation" value={frontendConfirm} onChange={e=>setFrontendConfirm(e.target.value)} autoComplete="off"/>
      <label className="xc-update-checkbox"><input type="checkbox" checked={consoleConfirmed} onChange={e=>setConsoleConfirmed(e.target.checked)}/> I have independent console access for recovery.</label>
      <div className="xc-update-actions"><button type="button" className="xc-update-button primary" disabled={blocked||frontendConfirm!=='UPDATE'||!consoleConfirmed} onClick={installFrontend}>Confirm update</button><button type="button" className="xc-update-button secondary" disabled={!!working} onClick={()=>{setFrontendChallenge(null);setFrontendConfirm('');setConsoleConfirmed(false)}}>Cancel</button></div>
     </div>:<div className="xc-update-actions"><button type="button" className="xc-update-button primary" disabled={blocked||stale} onClick={prepareFrontend}>Install update</button><button type="button" className="xc-update-button secondary" onClick={()=>setSelected(null)}>Close</button></div>}</>:<>
     <Badge tone="warn">Installation not enabled</Badge>
     <p>{row.name==='lancache-analytics-clickhouse-1'?'Database upgrades require a version-specific migration and independently verified backup restoration; installation is not enabled.':'A verified release and service recovery plan are required.'} Nothing has changed.</p>
     <div className="xc-update-actions"><button type="button" className="xc-update-button primary" disabled>Install update</button><button type="button" className="xc-update-button secondary" onClick={()=>setSelected(null)}>Close</button></div></>}
   </div>}
   <ServiceUpdateFlow kind={selected==='lancache'?'cache':selected==='lancache-analytics-collector-1'?'collector':null} blocked={busy||!!working||active(job)||active(frontendJob)||!!snapshot?.operation_busy||productBusy||routineBusy||kernelBusy} onClose={()=>setSelected(null)} onBusy={setServiceBusy} onChanged={()=>setAttempt(v=>v+1)}/>
  </section>
  <div className="xc-update-footer"><Glyph type="shield"/> XCache · Controlled updates protect your network</div>
 </div>
}
