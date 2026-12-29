import React,{useEffect,useState} from 'react';
import {get} from './api';

const display=v=>v??'Unavailable';
const time=v=>Number.isFinite(v)?new Date(v*1000).toLocaleString():'Unavailable';
const imageId=image=>image?.id||'Unavailable';
export function UpdateCenter(){
 const [snapshot,setSnapshot]=useState(null),[error,setError]=useState(false),[busy,setBusy]=useState(true),[attempt,setAttempt]=useState(0);
 useEffect(()=>{
  const controller=new AbortController();setBusy(true);setError(false);setSnapshot(null);
  get('appliance/updates/status',{},controller.signal).then(data=>{
   if(!data||typeof data!=='object'||!Array.isArray(data.containers)||!data.packages)throw Error('Invalid inventory');
   setSnapshot(data);
  }).catch(()=>{if(!controller.signal.aborted)setError(true)}).finally(()=>{if(!controller.signal.aborted)setBusy(false)});
  return()=>controller.abort();
 },[attempt]);
 const pkg=snapshot?.packages;
 const backend=snapshot?.containers.find(c=>c.name==='lancache-analytics-backend-1');
 const frontend=snapshot?.containers.find(c=>c.name==='lancache-analytics-frontend-1');
 return <div className="apps-page appliance-operations"><section className="md-card au-main">
  <header className="md-card-header"><div className="md-heading"><h1 className="card-title">Update Center</h1></div><button type="button" disabled={busy} onClick={()=>setAttempt(v=>v+1)}>Refresh inventory</button></header>
  <div className="md-card-body">
   <p className="dash-note">Read-only host inventory and upgrade planning. Refresh does not update package indexes, contact registries, pull images or restart services.</p>
   {busy&&<p role="status">Reading local host update inventory…</p>}
   {error&&<p role="alert">Update inventory unavailable. The compatible host management agent must be installed and enabled.</p>}
   {snapshot&&<p role="status">Observed: {time(snapshot.observed_at)} · results may be cached for 30 seconds.</p>}
   <h2 className="card-title">Ubuntu / OS packages</h2>
   <p>Installed operating system: <strong>{display(snapshot?.os?.PRETTY_NAME)}</strong></p>
   <p>Local package-index timestamp: {time(pkg?.index_timestamp)} · freshness not verified.</p>
   <p>{pkg?.state==='cached'?pkg.count+' cached package update candidates':pkg?.state==='partial'?pkg.count+' recognized package candidates (incomplete list)':'Package candidates unavailable'}. This is not a distribution upgrade or a verified current online check.</p>
   {pkg?.items?.length>0&&<div className="au-table-wrap" style={{overflowX:'auto'}}><table className="au-table" aria-label="Cached package update candidates"><thead><tr><th>Package</th><th>Installed</th><th>Candidate</th><th>Architecture</th></tr></thead><tbody>
    {pkg.items.map((row,i)=><tr key={row.package+'-'+row.architecture+'-'+i}><td>{row.package}</td><td>{row.installed}</td><td>{row.candidate}</td><td>{row.architecture}</td></tr>)}</tbody></table></div>}
   {pkg?.count>pkg?.items?.length&&<p className="dash-note">Showing the first {pkg.items.length} candidates.</p>}
   <h2 className="card-title">Container images</h2>
   <p>Running image ID vs configured reference and locally installed candidate. A different image is not necessarily newer. Remote registry availability is not checked.</p>
   {snapshot&&<div className="au-table-wrap" style={{overflowX:'auto'}}><table className="au-table" aria-label="Container update inventory"><thead><tr><th>Service</th><th>Configured image</th><th>Running image ID / digest</th><th>Local candidate / digest</th><th>Local comparison</th></tr></thead><tbody>
    {snapshot.containers.map(row=><tr key={row.name}><td>{row.name}</td><td>{display(row.configured)}</td>
    <td style={{overflowWrap:'anywhere'}}><code>{imageId(row.running)}</code>{row.running?.digests?.map(d=><div key={d}>{d}</div>)}</td>
    <td style={{overflowWrap:'anywhere'}}><code>{imageId(row.local_candidate)}</code>{row.local_candidate?.digests?.map(d=><div key={d}>{d}</div>)}</td>
    <td>{({'local-same':'Same local image','local-different':'Different local image; review required','local-unknown':'Local candidate unavailable','unavailable':'Unavailable'})[row.state]||'Unavailable'}</td></tr>)}</tbody></table></div>}
   <h2 className="card-title">XCache software</h2>
   <p>Backend revision: <code>{display(backend?.running?.revision)}</code> · Frontend revision: <code>{display(frontend?.running?.revision)}</code>. Installed image labels only; latest release has not been checked.</p>
   <h2 className="card-title">Upgrade review</h2>
   <ol><li>Refresh trusted package indexes or verify the source release and registry digest in a maintenance session.</li><li>Review package dependencies, release notes, incompatible changes and any required reboot.</li><li>Capture a tested recovery backup, matching Compose settings and running image IDs. Preserve cached objects and databases.</li><li>Select the exact verified package versions or immutable image digests, obtain explicit operator confirmation and schedule downtime if required.</li><li>Apply only the reviewed plan, verify services and HIT traffic, and retain a tested rollback path.</li></ol>
   <button type="button" disabled title="Update application requires a separately reviewed host upgrade executor">Apply upgrade (not enabled)</button>
   <p className="dash-note">No apply route is installed. Updates and upgrades must be performed in a separately approved maintenance session; no automatic apt upgrade, distribution upgrade or container replacement.</p>
  </div>
 </section></div>
}
