import React,{useEffect,useRef,useState} from 'react';
const names={cache:'XCache',collector:'Collector'};
const stages=[['preflight','Reviewing release'],['protecting','Saving recovery'],['pulling','Downloading release'],['replacing','Replacing service'],['verifying','Verifying service']];
const active=j=>!!j&&['queued','running'].includes(j.state);
async function request(path,body){
 const opts=body===undefined?{credentials:'same-origin',cache:'no-store'}:{method:'POST',credentials:'same-origin',cache:'no-store',headers:{'Content-Type':'application/json','X-XCache-Operation':'1'},body:JSON.stringify(body)};
 const r=await fetch('/api/appliance/updates/service/'+path,opts);
 if(!r.ok)throw Error('Service update request refused. Check current status before retrying.');
 return r.json();
}
function Progress({kind,job}){
 if(!job)return null;
 const completed=job.state==='succeeded'&&job.phase==='completed',running=active(job),
   rollback=job.phase==='rolling_back',restored=job.phase==='rolled_back',
   review=job.phase==='recovery_required'||job.state==='interrupted'||(job.state==='succeeded'&&!completed);
 const idx=stages.findIndex(([phase])=>phase===job.phase);
 const title=completed?names[kind]+' update complete':restored?'Previous '+names[kind]+' restored':review?'Independent recovery review required':rollback?'Restoring previous '+names[kind]:running?stages[idx]?.[1]||names[kind]+' update queued':names[kind]+' update stopped';
 return <div className={'xc-update-progress '+(completed?'complete':!running?'failed':'')} role="status" aria-label={names[kind]+' service update progress'}>
  <div className="xc-update-progress-head"><div className="xc-update-progress-name"><div><strong>{title}</strong><p>{completed?'Signed release is running, healthy and continuity checks passed.':restored?'Previous image, mounts and service layout were verified after automatic rollback.':review?'No success inferred. Review the retained recovery record from an independent console.':'Only confirmed worker stages are shown; a download percentage is not available.'}</p></div></div><b>{completed?'100%':running?'In progress':'Stopped'}</b></div>
  {(completed||running)&&<progress aria-label={names[kind]+' update progress'} {...(completed?{max:100,value:100}:{})}/>}
  {!rollback&&!restored&&!review&&<ol className="xc-update-steps frontend">{stages.map(([id,label],i)=><li key={id} className={completed||i<idx?'done':i===idx?'current':''}><i>{completed||i<idx?'✓':i+1}</i>{label}</li>)}</ol>}
 </div>;
}
export function ServiceUpdateFlow({kind,blocked,onClose,onBusy,onChanged}){
 const [status,setStatus]=useState(null),[notice,setNotice]=useState(''),[error,setError]=useState(''),[working,setWorking]=useState(''),[review,setReview]=useState(null),[text,setText]=useState(''),[oob,setOob]=useState(false);
 const mounted=useRef(false),previousUpdating=useRef(false);
 const jobs=Object.fromEntries(['cache','collector'].map(k=>[k,status?.services?.[k]?.job]));
 const updating=Object.values(jobs).some(active)||!!status?.busy;
 useEffect(()=>{setReview(null);setText('');setOob(false);setNotice('');setError('')},[kind]);
 useEffect(()=>{
  let alive=true;mounted.current=true;
  const refresh=async()=>{try{const next=await request('status');if(alive)setStatus(current=>{
    // A delayed status must not discard a just-accepted job.
    if(!current)return next;
    const services={...next.services};
    for(const k of ['cache','collector']){
      const currentJob=current.services?.[k]?.job;
      if(active(currentJob)&&!services[k]?.job)services[k]={...(services[k]||{}),job:currentJob};
    }
    return {...next,services};
  })}catch{ /* Read-only status remains unknown; never infer success. */ }};
  refresh();const timer=setInterval(refresh,updating?2000:10000);
  return()=>{alive=false;mounted.current=false;clearInterval(timer)};
 },[updating]);
 useEffect(()=>{onBusy(!!working||updating||!!status?.recovery_required)},[working,updating,status?.recovery_required,onBusy]);
 useEffect(()=>{if(previousUpdating.current&&!updating)onChanged();previousUpdating.current=updating},[updating]);
 async function check(){
  setWorking('Checking signed release…');setError('');setNotice('');setReview(null);
  try{
   const next=await request('check',{kind});
   if(next.catalog_state==='reviewed'){setStatus(next);setNotice(next.services?.[kind]?.supported?'Verified signed release is ready for confirmation.':'No compatible signed transition or local enrollment is available. Nothing changed.')}
   else setNotice(next.catalog_state==='not-published'?'No signed service release is published yet.':'Signed release source is unavailable. Nothing changed.');
  }catch(e){setError(e.message)}finally{setWorking('')}
 }
 async function prepare(){
  setWorking('Preparing service review…');setError('');setText('');setOob(false);
  try{setReview(await request('challenge',{kind}))}catch(e){setError(e.message)}finally{setWorking('')}
 }
 async function execute(){
  if(!review?.nonce||text!=='UPDATE'||!oob)return;
  setWorking('Submitting update…');setError('');setNotice('');
  try{
   const job=await request('execute',{kind,nonce:review.nonce,confirmation:'UPDATE',out_of_band:true});
   setStatus(current=>({...current,services:{...current?.services,[kind]:{...current?.services?.[kind],job}}}));
   setReview(null);setText('');setOob(false);onChanged();
  }catch{setError('Update request was not acknowledged. Check current status before retrying.')}
  finally{setWorking('')}
 }
 const row=kind&&status?.services?.[kind],disabled=blocked||!!working||updating||!!status?.recovery_required;
 return <>
  {Object.entries(jobs).map(([k,j])=>j&&<Progress key={k} kind={k} job={j}/>)}
  {kind&&<div className="xc-update-service-review" role="group" aria-label={names[kind]+' signed update'}>
   <div className="xc-update-card-head"><div><h3>{names[kind]}</h3><p>Only a publisher-tested, signed release matching the installed version can be selected. The previous image is retained for verified recovery.</p></div></div>
   {kind==='collector'&&<small>Only explicitly backward-compatible Collector state and unchanged database schema can be updated. Database migrations are not accepted.</small>}
   {row?.supported&&<p><span className="xc-update-badge good">Signed release {row.version}</span></p>}
   {!row?.supported&&<span className="xc-update-badge warn">Reviewed release not available</span>}
   {notice&&<p role="status">{notice}</p>}{error&&<p role="alert" className="xc-update-alert">{error}</p>}
   {working&&<p role="status"><progress aria-label="Preparing service update"/> {working}</p>}
   {review?<div className="xc-update-confirm" role="group" aria-label="Confirm signed service update">
    <label htmlFor="xc-service-confirm">Type UPDATE within 60 seconds.</label><input id="xc-service-confirm" value={text} onChange={e=>setText(e.target.value)} autoComplete="off"/>
    <label className="xc-update-checkbox"><input type="checkbox" checked={oob} onChange={e=>setOob(e.target.checked)}/> I have verified recovery backup/snapshot, independent console access and an approved maintenance window.</label>
    <div className="xc-update-actions"><button type="button" className="xc-update-button primary" disabled={disabled||text!=='UPDATE'||!oob} onClick={execute}>Confirm update</button><button type="button" className="xc-update-button secondary" onClick={()=>setReview(null)}>Cancel</button></div>
   </div>:<div className="xc-update-actions"><button type="button" className="xc-update-button secondary" disabled={disabled} onClick={check}>Check signed release</button><button type="button" className="xc-update-button primary" disabled={disabled||!row?.supported} onClick={prepare}>Install update</button><button type="button" className="xc-update-button secondary" disabled={!!working} onClick={onClose}>Close</button></div>}
  </div>}
 </>;
}
