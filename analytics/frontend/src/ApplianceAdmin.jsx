import React,{useEffect,useRef,useState} from 'react';
import {get} from './api';

const nf=new Intl.NumberFormat('en-US',{maximumFractionDigits:1});
function capacity(value){
 if(typeof value!=='number'||!Number.isFinite(value)||value<0)return '—';
 let n=value,i=0;while(n>=1000&&i<5){n/=1000;i++}
 return nf.format(n)+' '+['B','KB','MB','GB','TB','PB'][i];
}
function text(value){return typeof value==='string'&&value?value:'—'}
function useAdminStatus(kind,enabled,refreshKey){
 const [state,setState]=useState({data:null,error:'',loading:false});
 useEffect(()=>{
  if(!enabled){setState({data:null,error:'',loading:false});return}
  const controller=new AbortController();
  setState({data:null,error:'',loading:true});
  get('appliance/'+kind+'/status',{},controller.signal).then(data=>{
   if(!controller.signal.aborted)setState({data,error:'',loading:false});
  }).catch(e=>{if(!controller.signal.aborted)setState({data:null,error:'Status unavailable; refresh after checking the reviewed host helper.',loading:false})});
  return()=>controller.abort();
 },[kind,enabled,refreshKey]);
 return state;
}
function SectionState({enabled,secure,state}){
 if(!secure)return <p role="status" className="au-note">Use approved HTTPS or the secure local tunnel to inspect administrator configuration.</p>;
 if(!enabled)return <p role="status" className="au-note">Reviewed host helper not installed or unavailable.</p>;
 if(state.loading)return <p role="status" className="au-empty">Reading verified host status…</p>;
 if(state.error)return <p role="alert" className="error">{state.error}</p>;
 return null;
}
function Stat({label,value,detail}){
 return <div className="ops-admin-stat"><small>{label}</small><strong>{value}</strong>{detail&&<small>{detail}</small>}</div>;
}
function RoleBadge({role}){
 const known={system:['danger','System · protected'],cache:['running','Enrolled cache'],additional:['neutral','Additional · not enrolled']};
 const [tone,label]=known[role]||['neutral','Unknown'];
 return <span className={'ops-state ops-tone-'+tone}>{label}</span>;
}
export function StoragePanel({supported,secure,disabled,refreshKey,job,post,onBusy,onAccepted}){
 const [localRefresh,setLocalRefresh]=useState(0),[plan,setPlan]=useState(null),[typed,setTyped]=useState(''),[error,setError]=useState(''),[now,setNow]=useState(Date.now());
 const growing=job&&['queued','running'].includes(job.state);
 const state=useAdminStatus('storage',supported&&secure&&!growing,refreshKey+':'+localRefresh+':'+(job?.id||'')+':'+(job?.state||''));
 const data=state.data,volume=data?.volume,op=data?.operations?.grow;
 const previewRef=useRef(false);
 const [preparePlan,setPreparePlan]=useState(null),[prepareTyped,setPrepareTyped]=useState('');
 const preparationState=useAdminStatus('storage/prepare',supported&&secure&&!growing,refreshKey+':'+localRefresh+':'+(job?.id||'')+':'+(job?.state||''));
 const prepareStatus=preparationState.data;
 useEffect(()=>{if(!plan&&!preparePlan)return;const t=setInterval(()=>setNow(Date.now()),1000);return()=>clearInterval(t)},[plan,preparePlan]);
 useEffect(()=>{setPlan(null);setTyped('');setPreparePlan(null);setPrepareTyped('')},[refreshKey]);
 const expired=plan&&now>=plan.expiry;
 const prepareExpired=preparePlan&&now>=preparePlan.expiry;
 const pct=typeof volume?.used_bytes==='number'&&volume?.filesystem_bytes>0?Math.max(0,Math.min(100,100*volume.used_bytes/volume.filesystem_bytes)):null;
 function reset(){setPlan(null);setTyped('');setPreparePlan(null);setPrepareTyped('');setError('');setLocalRefresh(n=>n+1)}
 async function preview(){
  if(disabled||state.loading||op?.available!==true||previewRef.current)return;
  previewRef.current=true;onBusy(true);setError('');setPlan(null);setTyped('');setPreparePlan(null);setPrepareTyped('');
  try{
   const p=await post('storage/preview',{});
   setNow(Date.now());setPlan({...p,expiry:Date.now()+1000*p.expires_in});
  }catch(e){setError('Growth preview refused. Refresh verified storage status before retrying.')}
  finally{previewRef.current=false;onBusy(false)}
 }
 async function grow(){
  if(disabled||!plan||expired||typed!==plan.confirmation||previewRef.current)return;
  if(!window.confirm('Expand the enrolled XFS cache filesystem? Growth cannot be shrunk back; cache and analytics services may restart.'))return;
  previewRef.current=true;onBusy(true);setError('');
  try{
   const result=await post('storage/execute',{nonce:plan.nonce,confirmation:typed});
   onAccepted(result,'Cache growth accepted. The dashboard may reconnect; check the verified result before repeating any operation.');
  }catch(e){setError('Growth request not confirmed. Inspect recent operations and storage capacity before retrying.')}
  finally{setPlan(null);setTyped('');previewRef.current=false;onBusy(false)}
 }
 async function previewPreparation(){
  if(disabled||preparationState.loading||prepareStatus?.available!==true||previewRef.current)return;
  previewRef.current=true;onBusy(true);setError('');setPlan(null);setTyped('');setPreparePlan(null);setPrepareTyped('');
  try{
   const p=await post('storage/prepare/preview',{});
   setNow(Date.now());setPreparePlan({...p,expiry:Date.now()+1000*p.expires_in});
  }catch(e){setError('Disk preparation preview refused. Recheck exact root approval and disk identity.')}
  finally{previewRef.current=false;onBusy(false)}
 }
 async function prepareDisk(){
  if(disabled||!preparePlan||prepareExpired||prepareTyped!==preparePlan.confirmation||previewRef.current)return;
  if(!window.confirm('Partition and format the explicitly approved NEW disposable disk as '+preparePlan.filesystem.toUpperCase()+'? Any data on this disk will be lost. It will be mounted as a separate spare, NOT added to the active cache.'))return;
  previewRef.current=true;onBusy(true);setError('');
  try{
   const result=await post('storage/prepare/execute',{nonce:preparePlan.nonce,confirmation:prepareTyped});
   onAccepted(result,'Disk preparation accepted. Check the verified separate mount in Recent Operations. Do not retry if interrupted.');
  }catch(e){setError('Preparation not confirmed. Inspect disk state and Recent Operations before retrying.')}
  finally{setPreparePlan(null);setPrepareTyped('');previewRef.current=false;onBusy(false)}
 }
 return <section className="ops-admin-panel" aria-labelledby="ops-storage-title"><header className="ops-admin-head"><div><h3 id="ops-storage-title">Cache inventory</h3><span>Detected filesystem and protected devices</span></div><button type="button" disabled={!secure||!supported||state.loading||disabled} onClick={reset}>Refresh storage</button></header>
  <SectionState enabled={supported} secure={secure} state={state}/>
  {data&&<>
   <div className="ops-admin-stat-grid">
    <Stat label="Mounted cache device" value={text(volume?.device)} detail="Enrolled XFS volume"/>
    <Stat label="Filesystem capacity" value={capacity(volume?.filesystem_bytes)}/>
    <Stat label="Virtual block device" value={capacity(volume?.device_bytes)}/>
    <Stat label="Available" value={capacity(volume?.available_bytes)} detail={'Used '+capacity(volume?.used_bytes)}/>
   </div>
   {pct!==null&&<div className="ops-admin-meter" role="meter" aria-label="Cache filesystem used" aria-valuemin={0} aria-valuemax={100} aria-valuenow={pct}><span style={{width:pct+'%'}}/></div>}
   {volume?.error&&<p role="status" className="au-note">{volume.error}</p>}
   <h4>Detected disks</h4>
   <div className="ops-admin-disks" role="list" aria-label="Detected disks">
    {(data.disks||[]).map((disk,i)=><article role="listitem" key={disk.device+'-'+i}><div><strong>{disk.device}</strong><small>{disk.label}</small></div><span>{capacity(disk.size_bytes)}</span><RoleBadge role={disk.role}/></article>)}
   </div>
   {!data.disks?.length&&<p className="dash-note">No verified disk inventory.</p>}
   <h4>Expand existing cache disk</h4>
   <p>{op?.reason||'Growth status unavailable.'} Enlarge the enrolled virtual disk in your hypervisor, then preview verified XFS growth. This never selects a different disk or shrinks an existing filesystem.</p>
   <button type="button" disabled={disabled||state.loading||op?.available!==true} onClick={preview}>Preview cache growth</button>
   {plan&&<div className="ops-backup-ready ops-tone-transition"><strong>Verified growth preview · {plan.device}</strong>
    <div className="ops-admin-stat-grid"><Stat label="Current filesystem" value={capacity(plan.filesystem_bytes)}/><Stat label="Device size" value={capacity(plan.device_bytes)}/><Stat label="Expected growth" value={capacity(plan.added_bytes)}/></div>
    <p>{plan.warning}</p><small>{expired?'Preview expired; obtain a new one.':'Confirmation expires in '+Math.ceil(Math.max(0,plan.expiry-now)/1000)+'s'}</small>
    <label className="field"><span>Type {plan.confirmation}</span><input aria-label="Confirm cache growth" value={typed} onChange={event=>setTyped(event.target.value)} autoComplete="off" disabled={disabled||expired}/></label>
    <button className="ops-danger-button" type="button" disabled={disabled||expired||typed!==plan.confirmation} onClick={grow}>Expand cache filesystem</button>
   </div>}
   <h4>Independent disks</h4>
   <p>Add a new virtual disk in ESXi, then refresh storage. A newly detected standalone disk is not yet enrolled and must be confirmed disposable before preparation.</p>
   <div className="ops-admin-disks" role="list" aria-label="Detected preparation candidates">
    {(data.preparation_candidates||[]).map((disk,i)=><article role="listitem" key={disk.device+'-'+i}><div><strong>{disk.device}</strong><small>{disk.identity}</small></div><span>{capacity(disk.size_bytes)}</span><span className="ops-state ops-tone-neutral">Local inspection</span></article>)}
   </div>
   {!data.preparation_candidates?.length&&<p className="dash-note">No standalone disk with a verified stable device identity detected.</p>}
   <div className="ops-admin-deferred"><div><strong>Prepare a separate spare disk</strong><small>{prepareStatus?.reason||'Root-approved preparation status unavailable.'} The selected disk is partitioned and formatted as the root-approved XFS or ext4 filesystem. Preparation does not increase current cache capacity.</small><span className={'ops-state ops-tone-'+(prepareStatus?.available?'running':'neutral')}>{prepareStatus?.available?'Approved for preview':'Root approval required'}</span></div></div>
   {prepareStatus?.available===true&&<div className="ops-admin-stat-grid"><Stat label="Approved device" value={prepareStatus.device} detail={prepareStatus.identity}/><Stat label="Capacity" value={capacity(prepareStatus.size_bytes)}/><Stat label="Approved filesystem" value={prepareStatus.filesystem?.toUpperCase()}/></div>}
   <button type="button" disabled={disabled||preparationState.loading||prepareStatus?.available!==true} onClick={previewPreparation}>Preview disk preparation</button>
   {preparePlan&&<div className="ops-backup-ready ops-tone-transition"><strong>Verified preparation preview · {preparePlan.device}</strong>
    <p>{preparePlan.identity} · {capacity(preparePlan.size_bytes)} · {preparePlan.filesystem?.toUpperCase()}</p>
    <p>Data loss warning: this will partition and format the exact new disk. It will not enlarge the existing XFS cache.</p><small>{prepareExpired?'Preview expired; obtain a new one.':'Confirmation expires in '+Math.ceil(Math.max(0,preparePlan.expiry-now)/1000)+'s'}</small>
    <label className="field"><span>Type {preparePlan.confirmation}</span><input aria-label="Confirm disk preparation" value={prepareTyped} onChange={event=>setPrepareTyped(event.target.value)} autoComplete="off" disabled={disabled||prepareExpired}/></label>
    <button className="ops-danger-button" type="button" disabled={disabled||prepareExpired||prepareTyped!==preparePlan.confirmation} onClick={prepareDisk}>Partition and format spare disk</button>
   </div>}
   <h4>Cache migration readiness</h4>
   {data.candidate_error&&<p className="dash-note">{data.candidate_error}</p>}
   <div className="ops-admin-disks" role="list" aria-label="Eligible independent disk candidates">
    {(data.candidates||[]).map((disk,i)=><article role="listitem" key={disk.device+'-'+i}><div><strong>{disk.device}</strong><small>New-disk readiness candidate · not enrolled</small></div><span>{capacity(disk.size_bytes)}</span><small>Copy estimate {capacity(disk.used_bytes)} · reserve {capacity(disk.reserve_bytes)}</small></article>)}
   </div>
   {!data.candidates?.length&&<p className="dash-note">No eligible independent disk candidates.</p>}
   <div className="ops-admin-deferred">{['add','remove','shrink'].map(key=><div key={key}><strong>{key==='add'?'Add independent disk':key==='remove'?'Remove disk':'Shrink XFS'}</strong><small>{data.operations?.[key]?.reason||'Not supported in this layout.'}</small><span className="ops-state ops-tone-neutral">Not available</span></div>)}</div>
  </>}
  {job&&<p role="status" className="au-note">Last {job.action==='prepare-disk'?'disk preparation':'growth'} operation: {job.state}{job.result?.verified?(job.action==='prepare-disk'?' · verified separate spare mount '+job.result.mount:' · verified filesystem '+capacity(job.result.filesystem_bytes)):''}{['failed','interrupted'].includes(job.state)?' · Inspect disk state and services before retrying; irreversible changes may already have occurred.':''}</p>}
  {error&&<p role="alert" className="error">{error}</p>}
 </section>;
}
function NetValues({heading,data}){
 return <div className="ops-network-values"><strong>{heading}</strong><dl><div><dt>Mode</dt><dd>{text(data?.mode)}</dd></div><div><dt>IPv4</dt><dd>{text(data?.address)}</dd></div><div><dt>Gateway</dt><dd>{text(data?.gateway)}</dd></div><div><dt>DNS</dt><dd>{data?.dns?.length?data.dns.join(', '):'—'}</dd></div></dl></div>;
}
export function NetworkPanel({supported,secure,disabled,refreshKey,post,onBusy}){
 const [localRefresh,setLocalRefresh]=useState(0),[mode,setMode]=useState('dhcp'),[address,setAddress]=useState(''),[gateway,setGateway]=useState(''),[dns,setDNS]=useState(''),[preview,setPreview]=useState(null),[error,setError]=useState('');
 const initialized=useRef(false),requestRef=useRef(false);
 const [trial,setTrial]=useState(null),[applyText,setApplyText]=useState(''),[keepText,setKeepText]=useState(''),[trialNotice,setTrialNotice]=useState('');
 const activeTrial=trial&&['queued','awaiting_confirmation'].includes(trial.state);
 const state=useAdminStatus('network',supported&&secure,refreshKey+':'+localRefresh);
 const data=state.data;
 useEffect(()=>{
  if(!data||initialized.current)return;
  initialized.current=true;
  const c=data.configured||{},v=data.current||{};
  setMode(c.mode==='static'?'static':'dhcp');setAddress(c.address||v.address||'');setGateway(c.gateway||v.gateway||'');
  setDNS((c.dns?.length?c.dns:v.dns||[]).join(', '));
 },[data]);
 function update(setter,value){setter(value);setPreview(null);setApplyText('');setError('')}
 useEffect(()=>{
  if(!supported||!secure)return;
  let alive=true;
  async function check(){try{const next=await post('network/trial',{});if(alive){if(activeTrial&&next.state==='none'){setTrialNotice('No timed trial remains pending. Unconfirmed trials roll back; refresh the actual network status before making another change.');setLocalRefresh(x=>x+1)}setTrial(prev=>next.state==='none'&&prev?.state==='confirmed'?prev:next)}}catch{ /* A disconnected trial is automatically rolled back; never claim confirmation. */ }}
  check();const timer=setInterval(check,activeTrial?2500:8000);return()=>{alive=false;clearInterval(timer)};
 },[supported,secure,post,activeTrial]);
 async function beginTrial(){
  if(disabled||activeTrial||requestRef.current||!preview?.web_apply||!preview?.nonce||applyText!=='APPLY')return;
  if(!window.confirm('Start timed network trial? Connectivity may disconnect. A root-enrolled independent recovery path must be available. Unconfirmed settings roll back automatically.'))return;
  requestRef.current=true;onBusy(true);setError('');setTrialNotice('');
  try{const next=await post('network/execute',{nonce:preview.nonce,confirmation:'APPLY'});setTrial(next);setPreview(null);setApplyText('');setTrialNotice('Trial scheduled. Open the reviewed HTTPS address in a new tab, sign in, and confirm before the timer expires.');}
  catch{setError('Trial could not be acknowledged. Do not retry blindly; reconnect and check trial status. Unconfirmed trials roll back.');setPreview(null)}
  finally{requestRef.current=false;onBusy(false)}
 }
 async function keepTrial(){
  if(requestRef.current||!trial?.token||keepText!=='KEEP'||window.location.origin!==trial.origin)return;
  requestRef.current=true;onBusy(true);setError('');
  try{setTrial(await post('network/confirm',{token:trial.token,confirmation:'KEEP'}));setKeepText('');setTrialNotice('Network settings confirmed and retained.');setLocalRefresh(x=>x+1);}
  catch{setError('Confirmation was not acknowledged. Check the actual network status before retrying.');}
  finally{requestRef.current=false;onBusy(false)}
 }
 async function validate(event){
  event.preventDefault();
  if(disabled||activeTrial||!data||data.preview_supported===false||state.loading||requestRef.current)return;
  const servers=dns.split(/[\s,]+/).filter(Boolean);
  const fields=mode==='dhcp'?{mode,...(servers.length?{dns:servers}:{})}:{mode,address:address.trim(),gateway:gateway.trim(),dns:servers};
  if(servers.length>4){setError('Enter up to four DNS addresses.');return}
  if(mode==='static'&&(!fields.address||!fields.gateway||!fields.dns.length||fields.dns.length>4)){setError('Enter an IPv4 CIDR, gateway and 1–4 DNS addresses.');return}
  requestRef.current=true;onBusy(true);setPreview(null);setError('');
  try{setPreview(await post('network/preview',fields))}
  catch(e){setError('Network preview refused. Check the addresses and detected network configuration; nothing changed.')}
  finally{requestRef.current=false;onBusy(false)}
 }
 return <section className="ops-admin-panel" aria-labelledby="ops-network-title"><header className="ops-admin-head"><div><h3 id="ops-network-title">Runtime &amp; configuration</h3><span>Detected primary interface · DHCP / static IPv4</span></div><button type="button" disabled={!secure||!supported||state.loading||disabled} onClick={()=>{setPreview(null);setError('');setLocalRefresh(x=>x+1)}}>Refresh network</button></header>
  <SectionState enabled={supported} secure={secure} state={state}/>
  {trialNotice&&<p role="status" className="au-note">{trialNotice}</p>}
  {activeTrial&&<div className="ops-backup-ready" role="status">
   <strong>{trial.state==='queued'?'Applying timed network trial…':'Trial active · awaiting confirmation'}</strong>
   <p>{trial.expires_in} seconds remain at last check. Unconfirmed settings roll back automatically.</p>
   <a href={trial.origin} target="_blank" rel="noopener noreferrer">Open reviewed HTTPS management address</a>
   <p>Sign in at the reviewed address and reopen Network Settings to confirm connectivity. Never accept a certificate warning.</p>
   {trial.token&&window.location.origin===trial.origin&&<><label className="field"><span>Type KEEP to retain these settings</span><input value={keepText} onChange={e=>setKeepText(e.target.value)} autoComplete="off"/></label><button type="button" disabled={keepText!=='KEEP'||requestRef.current} onClick={keepTrial}>Keep network settings</button></>}
  </div>}
  {data&&<>
   <div className="ops-admin-stat-grid"><Stat label="Primary interface" value={text(data.interface)}/><Stat label="IPv6" value={data.ipv6_preserved?'Preserved':'Not verified'} detail="No automatic IPv6 modification"/></div>
   <div className="ops-network-grid"><NetValues heading="Current runtime" data={data.current}/><NetValues heading="Configured" data={data.configured}/></div>
   <h4>Validate network settings</h4>
   {data.preview_supported===false&&<p role="status">{data.apply_reason}</p>}
   <p>Validate DHCP or static IPv4 before starting an explicitly enrolled timed trial. Management TLS and origins must be independently reviewed; unconfirmed changes roll back.</p>
   <form className="ops-network-form" onSubmit={validate}>
    <fieldset disabled={disabled||activeTrial||data.preview_supported===false}><legend>IPv4 configuration</legend><label><input type="radio" name="ops-network-mode" checked={mode==='dhcp'} onChange={()=>update(setMode,'dhcp')}/> DHCP</label><label><input type="radio" name="ops-network-mode" checked={mode==='static'} onChange={()=>update(setMode,'static')}/> Static IPv4</label></fieldset>
    {mode==='static'&&<>
     <label className="field"><span>IPv4 address (CIDR)</span><input value={address} maxLength={64} required disabled={disabled||data.preview_supported===false} onChange={event=>update(setAddress,event.target.value)} placeholder="192.0.2.10/24"/></label>
     <label className="field"><span>IPv4 gateway</span><input value={gateway} maxLength={64} required disabled={disabled||data.preview_supported===false} onChange={event=>update(setGateway,event.target.value)} placeholder="192.0.2.1"/></label>
     </>}
    <label className="field"><span>DNS servers (1–4 addresses)</span><input value={dns} maxLength={256} required={mode==='static'} disabled={disabled||activeTrial||data.preview_supported===false} onChange={event=>update(setDNS,event.target.value)} placeholder="192.0.2.53, 2001:db8::53"/></label>
    {mode==='dhcp'&&<small>Existing DHCP and IPv6 DNS override settings are retained. Clear the field to retain configured DHCP DNS.</small>}
    <button type="submit" disabled={disabled||activeTrial||state.loading||data.preview_supported===false}>Preview network configuration</button>
   </form>
   {preview&&<div className="ops-backup-ready"><strong>Validated preview · no changes made</strong><NetValues heading="Proposed configuration" data={preview.desired}/><p>{preview.apply_reason}</p><small>{preview.web_apply?'Timed web trial is enrolled for '+preview.web_origin+'.':preview.supported_apply?'Local same-address trial may be eligible; remote apply remains disabled.':'Local apply is not available for this preview.'}</small>
   {preview.web_apply&&preview.nonce&&<><label className="field"><span>Type APPLY to start the timed trial</span><input value={applyText} onChange={e=>setApplyText(e.target.value)} autoComplete="off"/></label><button type="button" disabled={disabled||activeTrial||applyText!=='APPLY'} onClick={beginTrial}>Apply network settings</button></>}
   </div>}
   {!preview?.web_apply&&<div className="ops-admin-deferred"><div><strong>Apply network settings</strong><small>First validate the candidate. A web trial requires root enrollment of the direct HTTPS address, certificate, exact management origin, DHCP reservation if applicable, and independently verified recovery console. {data.apply_reason}</small><span className="ops-state ops-tone-neutral">Not enrolled / preview required</span></div></div>}
  </>}
  {error&&<p role="alert" className="error">{error}</p>}
 </section>;
}
