import React,{useEffect,useState} from 'react';
import {get} from './api';
import {OsUpgradePanel} from './OsUpgradePanel';

const display=v=>v??'Unavailable';
const time=v=>Number.isFinite(v)?new Date(v*1000).toLocaleString():'Not recorded';
const active=job=>job&&['queued','running'].includes(job.state);
const names={'lancache':'XCache cache','lancache-analytics-clickhouse-1':'ClickHouse','lancache-analytics-collector-1':'Collector','lancache-analytics-backend-1':'Backend','lancache-analytics-frontend-1':'Frontend'};
async function post(path,body){
 const r=await fetch('/api/appliance/updates/'+path,{method:'POST',credentials:'same-origin',cache:'no-store',headers:{'Content-Type':'application/json','X-XCache-Operation':'1'},body:JSON.stringify(body)});
 if(!r.ok)throw Error('Request rejected ('+r.status+'). Check current status before retrying.');
 return r.json();
}

export function UpdateCenter(){
 const [snapshot,setSnapshot]=useState(null),[error,setError]=useState(''),[busy,setBusy]=useState(true),[attempt,setAttempt]=useState(0);
 const [plan,setPlan]=useState(null),[challenge,setChallenge]=useState(null),[confirm,setConfirm]=useState(''),[working,setWorking]=useState(false),[selected,setSelected]=useState(null),[job,setJob]=useState(null);
 useEffect(()=>{
  const controller=new AbortController();setBusy(true);setError('');
  get('appliance/updates/status',{},controller.signal).then(data=>{
   if(!data||typeof data!=='object'||!Array.isArray(data.containers)||!data.packages)throw Error('Invalid inventory');
   setSnapshot(data);setJob(data.refresh_job||null);
  }).catch(()=>{if(!controller.signal.aborted)setError('Update inventory unavailable. Check the host management agent.');}).finally(()=>{if(!controller.signal.aborted)setBusy(false)});
  return()=>controller.abort();
 },[attempt]);
 useEffect(()=>{
  if(!active(job)||busy)return;
  const timer=setTimeout(()=>setAttempt(v=>v+1),3000);return()=>clearTimeout(timer);
 },[job,busy,attempt]);
 const pkg=snapshot?.packages;
 const backend=snapshot?.containers.find(c=>c.name==='lancache-analytics-backend-1');
 const frontend=snapshot?.containers.find(c=>c.name==='lancache-analytics-frontend-1');
 const row=snapshot?.containers.find(c=>c.name===selected);
 const blocked=busy||working||active(job)||snapshot?.operation_busy;
 async function prepare(){
  setWorking(true);setError('');setChallenge(null);setConfirm('');setPlan(null);
  try{setChallenge(await post('challenge',{}));}catch(e){setError(e.message)}finally{setWorking(false)}
 }
 async function refresh(){
  setWorking(true);setError('');
  try{setJob(await post('refresh',{nonce:challenge.nonce,confirmation:confirm}));setChallenge(null);setConfirm('');setPlan(null);}
  catch(e){setError(e.message);setChallenge(null);setAttempt(v=>v+1)}
  finally{setWorking(false)}
 }
 async function preview(){
  setWorking(true);setError('');setPlan(null);
  try{setPlan(await post('preview',{}));}catch(e){setError(e.message)}finally{setWorking(false)}
 }
 return <div className="apps-page appliance-operations">
  <h1 className="card-title">Update Center</h1>
  {error&&<p role="alert">{error}</p>}
  {busy&&!snapshot&&<p role="status">Reading update status…</p>}
  <section className="md-card au-main"><header className="md-card-header"><h2 className="card-title">Version</h2><button type="button" onClick={()=>setAttempt(v=>v+1)} disabled={blocked}>Check now</button></header>
   <div className="md-card-body">
    <p>Installed backend revision: <strong>{display(backend?.running?.revision)}</strong> · Frontend: <strong>{display(frontend?.running?.revision)}</strong></p>
    <p>Status: Release channel and latest online release not verified. Local check: {time(snapshot?.observed_at)}</p>
   </div>
  </section>
  <section className="md-card au-main"><header className="md-card-header"><h2 className="card-title">System updates</h2><button type="button" disabled={blocked||!snapshot?.refresh_supported||!!challenge} onClick={prepare}>Check for updates</button></header>
   <div className="md-card-body">
    <p>System: <strong>{display(snapshot?.os?.PRETTY_NAME)}</strong></p>
    <p>Waiting: <strong>{pkg?.state==='cached'?pkg.count:pkg?.state==='partial'?pkg.count+' (partial)':'Unknown'}</strong> · Last successful index refresh: {time(snapshot?.last_refresh)}</p>
    <p className="dash-note">Cached index timestamp: {time(pkg?.index_timestamp)}. Package installation and automatic reboot are disabled.</p>
    {!snapshot?.refresh_supported&&!active(job)&&<small>Online check requires the opt-in APT refresh worker. No update is running.</small>}
    {job&&<p role="status">Index refresh: <strong>{job.state}</strong>{job.state==='failed'?' — review host worker journal before retrying.':''}</p>}
    {challenge&&<div role="group" aria-label="Confirm index refresh">
      <p>Refresh signed indexes from configured sources only. No packages installed. Type REFRESH to confirm within 60 seconds.</p>
      <input aria-label="Refresh confirmation" value={confirm} onChange={e=>setConfirm(e.target.value)} autoComplete="off"/>
      <button type="button" disabled={blocked||confirm!=='REFRESH'} onClick={refresh}>Refresh indexes</button>
      <button type="button" disabled={working} onClick={()=>{setChallenge(null);setConfirm('')}}>Cancel</button>
    </div>}
    <button type="button" disabled={blocked||!snapshot} onClick={preview}>Review upgrade</button>
    <button type="button" disabled title="Package install requires a separately approved and rehearsed maintenance executor">Install now (maintenance required)</button>
    {plan&&<div role="status"><p>{plan.state==='simulated'?plan.count+' planned package changes; '+plan.protected_count+' protected packages or new dependencies.': 'Upgrade simulation unavailable.'} {plan.reason}</p>
      {plan.items?.length>0&&<details><summary>Package plan</summary><ul>{plan.items.map((p,i)=><li key={i}>{p.package}: {display(p.installed)} → {p.candidate}{p.protected||p.new_dependency?' (maintenance review)':''}</li>)}</ul></details>}
    </div>}
    <OsUpgradePanel blocked={!!blocked||!!challenge} refreshKey={attempt}/>
    {pkg?.items?.length>0&&<details><summary>Cached package candidates</summary><ul>{pkg.items.map((p,i)=><li key={i}>{p.package}: {p.installed} → {p.candidate}</li>)}</ul></details>}
   </div>
  </section>
  <section className="md-card au-main"><header className="md-card-header"><h2 className="card-title">Containers</h2></header>
   <div className="md-card-body">
    <div className="au-table-wrap" style={{overflowX:'auto'}}><table className="au-table" aria-label="Container update inventory"><thead><tr><th>Service</th><th>Installed image</th><th>Update status</th><th>Action</th></tr></thead><tbody>
    {snapshot?.containers.map(c=><tr key={c.name}><td>{names[c.name]||c.name}</td><td style={{overflowWrap:'anywhere'}}>{display(c.configured)}</td>
      <td>{({'local-same':'Local image matches','local-different':'Different local image','local-unknown':'Local candidate unavailable'})[c.state]||'Unavailable'}</td>
      <td><button type="button" disabled={!c.running} aria-label={'Review update '+(names[c.name]||c.name)} onClick={()=>setSelected(c.name)}>Update</button></td></tr>)}</tbody></table></div>
    <p className="dash-note">Remote registry versions are not checked. Local differences do not prove an image is newer.</p>
    {row&&<div role="group" aria-label="Container update review"><h3>{names[row.name]||row.name}</h3>
      <p>{row.name==='lancache'||row.name==='lancache-analytics-clickhouse-1'?'Protected cache/database: require reviewed maintenance, tested backup, pinned digest and recovery plan.':'Requires a validated XCache release/build and exact service rollback.'}</p>
      <details><summary>Image identities</summary><p>Running: <code>{display(row.running?.id)}</code></p><p>Local candidate: <code>{display(row.local_candidate?.id)}</code></p>
        <p>Running digests: {(row.running?.digests||[]).join(', ')||'Unavailable'}</p><p>Candidate digests: {(row.local_candidate?.digests||[]).join(', ')||'Unavailable'}</p></details>
      <button type="button" disabled>Install image (maintenance required)</button> <button type="button" onClick={()=>setSelected(null)}>Close</button>
    </div>}
   </div>
  </section>
 </div>
}
