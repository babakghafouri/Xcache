import {StoragePanel,NetworkPanel} from './ApplianceAdmin.jsx';
import {ShutdownControl} from './ShutdownControl.jsx';
import React,{useEffect,useRef,useState} from 'react';
import {get,fetchBackupArchive} from './api';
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
// A single open, keyboard-native disclosure keeps operational controls discoverable
// without rendering all privileged forms at once. Closed bodies are unmounted.
function MaintenanceSection({id,title,description,icon,indicator,expanded,onToggle,locked,children}){
 const headerId='maintenance-'+id+'-toggle',panelId='maintenance-'+id+'-panel';
 return <section className={'ops-disclosure'+(expanded?' is-open':'')}>
  <h2 className="ops-disclosure-heading"><button type="button" className="ops-disclosure-toggle" id={headerId} aria-expanded={expanded} aria-controls={panelId} disabled={locked} onClick={onToggle}>
   <span className="ops-disclosure-icon" aria-hidden="true">{icon}</span>
   <span className="ops-disclosure-copy"><strong>{title}</strong><small>{description}</small></span>
   {indicator&&<span className={'ops-disclosure-indicator ops-tone-'+indicator.tone}>{indicator.label}</span>}
   <span className="ops-disclosure-chevron" aria-hidden="true">⌄</span>
  </button></h2>
  <div id={panelId} role="region" aria-labelledby={headerId} className="ops-disclosure-body" hidden={!expanded}>{expanded?children:null}</div>
 </section>;
}
export function ApplianceOperations(){
 const [snapshot,setSnapshot]=useState(null),[error,setError]=useState(''),[notice,setNotice]=useState(''),[openSection,setOpenSection]=useState(null);
 const [busy,setBusy]=useState(false),[rebootText,setRebootText]=useState(''),[refreshKey,setRefreshKey]=useState(0),[checked,setChecked]=useState(null);
 const [downloading,setDownloading]=useState(null),[downloadNotice,setDownloadNotice]=useState(''),[downloadError,setDownloadError]=useState('');
 const downloadInFlight=useRef(false);
 const [currentPassword,setCurrentPassword]=useState(''),[newPassword,setNewPassword]=useState(''),[repeatPassword,setRepeatPassword]=useState(''),[passwordError,setPasswordError]=useState('');

 const [restoreFile,setRestoreFile]=useState(null),[restorePlan,setRestorePlan]=useState(null),[restoreText,setRestoreText]=useState(''),[restoreError,setRestoreError]=useState(''),[restoreNotice,setRestoreNotice]=useState('');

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
 const active=snapshot?.jobs?.some(j=>['queued','running','reboot_requested','shutdown_requested'].includes(j.state));
 const writeAllowed=window.isSecureContext===true&&snapshot?.write_allowed!==false;
 const disabled=busy||!snapshot?.available||active||downloading!==null||!writeAllowed;
 const backups=(snapshot?.backup_ids||[]).filter(id=>typeof id==='string'&&/^[a-f0-9]{32}$/.test(id)).slice().reverse();
 const latestBackup=backups[0];
 const latestBackupJob=snapshot?.jobs?.find(job=>job.id===latestBackup);
 const backupPending=snapshot?.jobs?.some(job=>job.action==='backup'&&['queued','running'].includes(job.state));
 const components=operationComponents(snapshot),summary=summarizeOperations(components),total=summary.reduce((n,row)=>n+row.count,0);
 const growth=(snapshot?.jobs||[]).filter(job=>['grow','prepare-disk'].includes(job.action)).at(-1);
 const attention=summary.find(row=>row.tone==='danger')?.count||0;
 const transitioning=summary.find(row=>row.tone==='transition')?.count||0;
 const unknown=summary.find(row=>row.tone==='neutral')?.count||0;
 const lastJob=snapshot?.jobs?.at(-1);
 const sectionLocked=busy||downloading!==null;
 function selectSection(id){
  if(sectionLocked)return;
  clearPasswords();setRebootText('');setRestoreText('');setRestorePlan(null);setRestoreFile(null);
  setOpenSection(current=>current===id?null:id);
 }
 const disclosure=(id,title,description,icon,indicator)=>({id,title,description,icon,indicator,expanded:openSection===id,onToggle:()=>selectSection(id),locked:sectionLocked});
 const adminProps={secure:writeAllowed,disabled,refreshKey,post,onBusy:setBusy};
 const passwordPattern=/^[A-Za-z0-9._~!@%+=,:/-]{16,72}$/;
 const passwordValid=passwordPattern.test(currentPassword)&&passwordPattern.test(newPassword)&&newPassword!==currentPassword&&repeatPassword===newPassword;
 function clearPasswords(){setCurrentPassword('');setNewPassword('');setRepeatPassword('')}
 async function changeDashboardPassword(event){
  event.preventDefault();
  if(disabled||!snapshot?.password_supported||snapshot?.password_recovery_required||!passwordValid)return;
  if(!window.confirm('Change the dashboard password? The web frontend will briefly restart and you may need to sign in again.')){clearPasswords();return;}
  const current=currentPassword,newValue=newPassword,repeat=repeatPassword;
  clearPasswords();setPasswordError('');setBusy(true);
  try{
   const {nonce}=await post('password/challenge',{});
   const job=await post('password/execute',{nonce,confirmation:'CHANGE',current_password:current,new_password:newValue,repeat_password:repeat});
   setNotice('Password change accepted · '+job.id.slice(0,8)+'. The web frontend may reconnect. Sign in with the new password after confirmed success; if the request fails or disconnects, check the operation result before retrying.');
   setSnapshot(s=>s?{...s,jobs:[...(s.jobs||[]),job]}:s);
  }catch(e){setPasswordError('Password change not confirmed. Check recent operations before trying again.')}
  finally{setBusy(false)}
 }

 async function downloadZip(id){
  if(downloadInFlight.current||busy||active||!writeAllowed)return;
  downloadInFlight.current=true;setDownloading(id);setDownloadError('');setDownloadNotice('');
  try{
   const {blob,filename}=await fetchBackupArchive(id);
   const url=URL.createObjectURL(blob);
   const link=document.createElement('a');
   link.href=url;link.download=filename;link.hidden=true;
   document.body.appendChild(link);
   try{link.click()}catch(e){URL.revokeObjectURL(url);throw e}
   finally{link.remove()}
   // The browser may read the object asynchronously after the click.
   window.setTimeout(()=>URL.revokeObjectURL(url),60000);
   setDownloadNotice('Download started: '+filename+' ('+(blob.size/1024).toFixed(1)+' KB). Check browser Downloads.');
  }catch(e){setDownloadError(e.message||'Download failed: browser did not complete the request')}
  finally{downloadInFlight.current=false;setDownloading(null)}
 }
 async function previewRestore(){
  if(disabled||!restoreFile)return;
  setBusy(true);setRestorePlan(null);setRestoreError('');setRestoreText('');setRestoreNotice('');
  try{
   if(restoreFile.size<4||restoreFile.size>2*1024*1024)throw new Error('Choose a configuration ZIP between 4 bytes and 2 MiB.');
   if(!window.crypto?.subtle)throw new Error('Restore preview requires HTTPS or a trusted localhost connection.');
   const bytes=await restoreFile.arrayBuffer();
   const hash=Array.from(new Uint8Array(await window.crypto.subtle.digest('SHA-256',bytes)),b=>b.toString(16).padStart(2,'0')).join('');
   const plan=await post('restore/preview',{sha256:hash,size:restoreFile.size});
   setRestorePlan(plan);
  }catch(e){setRestoreError(e.message||'Restore preview failed')}
  finally{setBusy(false)}
 }
 async function executeRestore(){
  if(disabled||restoreText!=='RESTORE'||!restorePlan?.nonce||!restorePlan.has_changes)return;
  if(!window.confirm('Restore the reviewed configuration files? No service will restart automatically.'))return;
  setBusy(true);setRestoreError('');setRestoreNotice('');
  try{
   const job=await post('restore/execute',{nonce:restorePlan.nonce,confirmation:'RESTORE'});
   setRestoreNotice('Restore accepted · '+job.id.slice(0,8)+'. Check recent operations for the result.');
   setSnapshot(s=>s?{...s,jobs:[...(s.jobs||[]),job]}:s);
  }catch(e){setRestoreError('Restore not confirmed: '+e.message+'. Check recent operations before trying again.')}
  finally{setBusy(false);setRestoreText('');setRestorePlan(null)}
 }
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
   {snapshot?.profile==='legacy'&&<p className="dash-note" role="status">{snapshot.legacy_note}</p>}
   {error&&<p role="status" className="au-note">{error}</p>}
   {!error&&!snapshot&&<p role="status" className="au-empty">Checking host status…</p>}
   {notice&&<p role="status" className="au-note">{notice}</p>}
   {snapshot?.available&&<>
    {!writeAllowed&&<p role="status" className="au-note">Read-only management access. Open the dashboard using an approved HTTPS origin or the secure local tunnel to restart, reboot, back up, download or restore configuration.</p>}
    <div className="ops-overview-strip" aria-label="Maintenance overview">
     <div><small>Host agent</small><strong className="ops-tone-running">Connected</strong></div>
     <div><small>Services / containers</small><strong>{total} observed · {attention} stopped or failed</strong></div>
     <div><small>Last checked</small><strong>{checked?checked.toLocaleTimeString():'—'}</strong></div>
    </div>
    {active&&<p role="status" className="au-note">A host operation is in progress. Wait for its result before starting another.</p>}
    <div className="ops-disclosures">
     <MaintenanceSection {...disclosure('network','Network Settings','Interface, IPv4, gateway and DNS · validated timed trials','⇄',{tone:snapshot.network_supported?'active':'neutral',label:snapshot.network_supported?'Status & edit':'Unavailable'})}>
      <NetworkPanel {...adminProps} supported={snapshot.network_supported===true}/>
     </MaintenanceSection>
     <MaintenanceSection {...disclosure('storage','Disks & Storage','Cache capacity, protected disks and enrolled-volume growth','▤',{tone:snapshot.storage_supported?'running':'neutral',label:snapshot.storage_supported?(snapshot.profile==='legacy'?'Reviewed':'Managed'):'Unavailable'})}>
      <StoragePanel {...adminProps} supported={snapshot.storage_supported===true} job={growth} onAccepted={(job,message)=>{setNotice(message);setSnapshot(s=>s?{...s,jobs:[...(s.jobs||[]),job]}:s)}}/>
     </MaintenanceSection>
     <MaintenanceSection {...disclosure('services','Services','Observed host services and container restarts','◉',{tone:attention?'danger':transitioning?'transition':unknown||!total?'neutral':'running',label:attention?attention+' need attention':transitioning?transitioning+' transitioning':unknown?unknown+' unknown':total?total+' observed':'No data'})}>
      <div className="ops-summary-grid">{summary.map(row=><article key={row.tone} className={'ops-summary-card ops-tone-'+row.tone}>
       <span><span aria-hidden="true">{row.icon}</span> {row.label}</span><strong>{row.count}</strong>
      </article>)}</div>
      {total>0&&<div className="ops-summary-meter" role="img" aria-label={summary.map(r=>r.count+' '+r.label).join(', ')}>
       {summary.filter(r=>r.count>0).map(row=><span className={'ops-tone-'+row.tone} key={row.tone} style={{width:100*row.count/total+'%'}}/>)}
      </div>}
      <p className="dash-note">Observed host service/container states, not synthetic health scores.</p>
      <ComponentGroup title="Host services" items={components.units} disabled={disabled} onRestart={target=>perform('restart',target)}/>
      <ComponentGroup title="Containers" items={components.containers} disabled={disabled} onRestart={target=>perform('restart',target)}/>
     </MaintenanceSection>
     <MaintenanceSection {...disclosure('backup','Backup & Restore','Configuration archive, download and reviewed recovery','⇩',{tone:backups.length?'running':backupPending?'transition':'neutral',label:backupPending?'Creating…':backups.length?backups.length+' retained':'No backups'})}>
      <div className="ops-action-grid">
     <section className="ops-action-card"><h3>Configuration backup</h3>{snapshot.backup_supported===false&&<p role="status">A reviewed configuration changed; an administrator must review its checksum before a new archive can be created.</p>}<p>Create a compact archive of approved local configuration files. Cache objects, logs, database data and credentials are excluded. Creating an archive does not download it automatically.</p>
      <button type="button" disabled={disabled||snapshot.backup_supported===false} onClick={()=>perform('backup','configuration')}>{backupPending?'Creating backup…':'Create backup'}</button>
      {latestBackup&&<div className="ops-backup-ready ops-tone-running">
       <div><StateChip state={{tone:'running',label:'Backup ready',icon:'✓'}}/><small>{latestBackupJob?.finished_at||latestBackupJob?.created_at?new Date((latestBackupJob.finished_at||latestBackupJob.created_at)*1000).toLocaleString():'Latest available archive'} · {latestBackup.slice(0,8)}</small></div>
       <button className="ops-download-button" type="button" disabled={disabled} onClick={()=>downloadZip(latestBackup)}>{downloading===latestBackup?'Downloading…':'Download latest backup (.zip)'}</button>
       {writeAllowed&&<a className="ops-direct-download" href={'/api/appliance/backups/'+latestBackup} download>Open ZIP directly (fallback)</a>}
      </div>}
      {writeAllowed&&backups.length>0&&<details className="ops-download-history"><summary>Backup history ({backups.length})</summary><div className="ops-downloads">{backups.map(id=><a key={id} href={'/api/appliance/backups/'+id} download aria-disabled={disabled} onClick={event=>{event.preventDefault();if(!disabled)downloadZip(id)}}>↓ Download {id.slice(0,8)} (.zip)</a>)}</div></details>}
      {downloadNotice&&<p role="status" className="au-note">{downloadNotice}</p>}
      {downloadError&&<p role="alert" className="error">{downloadError}</p>}
     </section>
     {snapshot.restore_supported&&<section className="ops-action-card"><h3>Configuration restore</h3>
      <p>Select a downloaded configuration ZIP. Only the fingerprint is sent; it must match a retained backup from this host and operator. This is not portable recovery after server loss. Scripts, credentials and cache data are never restored here.</p>
      <label className="field"><span>Select backup ZIP</span><input type="file" accept=".zip,application/zip" disabled={disabled} onChange={event=>{setRestoreFile(event.target.files?.[0]||null);setRestorePlan(null);setRestoreText('');setRestoreError('');setRestoreNotice('')}}/></label>
      <button type="button" disabled={disabled||!restoreFile} onClick={previewRestore}>Preview restore</button>
      {restorePlan&&<div className="ops-backup-ready"><strong>Verified local backup · {restorePlan.backup_id.slice(0,8)}</strong>
       <small>{restorePlan.signed?'Signed local archive':'Legacy archive matched exact retained local copy'} · XFS mount compatible</small>
       <ul>{restorePlan.files.map(f=><li key={f.path}>{f.path}: <strong>{f.change}</strong></li>)}</ul>
       {restorePlan.skipped.length>0&&<details><summary>Manual recovery only ({restorePlan.skipped.length})</summary><ul>{restorePlan.skipped.map(p=><li key={p}>{p}</li>)}</ul></details>}
       {restorePlan.blocked_reason?<p role="alert" className="error">{restorePlan.blocked_reason}</p>:restorePlan.has_changes&&restorePlan.nonce?<><p>Only these reviewed files will be restored; rollback is saved locally. Confirmation expires after 2 minutes. No immediate restart.</p>
       <label className="field"><span>Type RESTORE to confirm configuration restore</span><input value={restoreText} onChange={event=>setRestoreText(event.target.value)} autoComplete="off"/></label>
       <button type="button" disabled={disabled||restoreText!=='RESTORE'} onClick={executeRestore}>Restore configuration</button></>:<p>No configuration changes needed.</p>}
      </div>}
      {restoreError&&<p role="alert" className="error">{restoreError}</p>}
      {restoreNotice&&<p role="status" className="au-note">{restoreNotice}</p>}
     </section>}
      </div>
     </MaintenanceSection>
     <MaintenanceSection {...disclosure('system','System','Dashboard password and controlled server power','⚙',{tone:snapshot.password_recovery_required?'danger':'neutral',label:snapshot.password_recovery_required?'Recovery required':'Admin actions'})}>
      <div className="ops-action-grid">
     {(snapshot.password_supported||snapshot.password_recovery_required)&&<section className="ops-action-card"><h3>Change dashboard password</h3>
      <p>Changes the web dashboard only, not Linux, SSH, DNS or the cache. The current password is verified by the appliance; changing it briefly recreates the dashboard frontend. You may need to sign in again.</p>
      {snapshot.password_recovery_required?<p role="alert" className="error">A previous rotation requires local console recovery. Do not retry until resolved.</p>:<form className="ops-password-form" onSubmit={changeDashboardPassword}>
       <label className="field"><span>Current dashboard password</span><input type="password" autoComplete="current-password" minLength={16} maxLength={72} required disabled={disabled} value={currentPassword} onChange={event=>setCurrentPassword(event.target.value)}/></label>
       <label className="field"><span>New dashboard password</span><input type="password" autoComplete="new-password" minLength={16} maxLength={72} required disabled={disabled} value={newPassword} onChange={event=>setNewPassword(event.target.value)}/></label>
       <label className="field"><span>Confirm new dashboard password</span><input type="password" autoComplete="new-password" minLength={16} maxLength={72} required disabled={disabled} value={repeatPassword} onChange={event=>setRepeatPassword(event.target.value)}/></label>
       <small>16–72 ASCII characters: letters, digits and ._~!@%+=,:/- · new password must differ from current.</small>
       <button type="submit" disabled={disabled||!passwordValid}>Change dashboard password</button>
      </form>}
      {passwordError&&<p role="alert" className="error">{passwordError}</p>}
     </section>}
     <section className="ops-action-card ops-tone-danger"><h3>Server reboot</h3><p>Temporarily interrupts the cache and dashboard. Confirm only in a maintenance window.</p>{snapshot.reboot_supported===false&&<p role="status">Reboot unavailable: boot guard or container restart policies are not verified.</p>}
      <label className="field" htmlFor="ops-reboot"><span>Type REBOOT to confirm server reboot</span><input id="ops-reboot" value={rebootText} onChange={e=>setRebootText(e.target.value)} autoComplete="off"/></label>
      <button className="ops-danger-button" type="button" disabled={disabled||snapshot.reboot_supported===false||rebootText!=='REBOOT'} onClick={()=>perform('reboot','host',rebootText)}>Reboot server</button>
     </section>
     <ShutdownControl disabled={disabled} post={post} onBusy={setBusy} refreshKey={refreshKey} onAccepted={job=>{setNotice("Power action accepted. Check recent operations; the dashboard may disconnect.");setSnapshot(s=>s?{...s,jobs:[...(s.jobs||[]),job]}:s)}}/>
      </div>
     </MaintenanceSection>
     <MaintenanceSection {...disclosure('recent','Recent operations','Operation status and rollback history','◷',{tone:lastJob?jobStatus(lastJob.state).tone:'neutral',label:lastJob?jobStatus(lastJob.state).label:'No activity'})}>
    {!snapshot.jobs?.length&&<p className="dash-note">No operations recorded yet.</p>}
    <div className="ops-job-list" role="list" aria-label="Recent operations">
     {(snapshot.jobs||[]).slice().reverse().map(job=><article role="listitem" className="ops-job" key={job.id}>
      <div><strong>{job.action==='prepare-disk'?'Prepare spare disk':job.action} / {job.action==='timezone'?job.target:nameFor(job.target)}</strong><small>{new Date(job.created_at*1000).toLocaleString()} · {job.id.slice(0,8)}</small>{job.action==='password'&&['failed','interrupted'].includes(job.state)&&<small>Check local recovery status before retrying.</small>}{job.rollback_id&&<small>Rollback {job.rollback_id.slice(0,8)}{job.rollback_state?' · '+job.rollback_state.replaceAll('_',' '): ''}</small>}</div>
      <StateChip state={jobStatus(job.state)}/>
     </article>)}
    </div>
     </MaintenanceSection>
    </div>
   </>}
  </div>
 </section></div>
}
