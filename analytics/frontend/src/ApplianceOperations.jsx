import React,{useEffect,useState} from 'react';
import {get} from './api';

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
const labels={
  lancache:'LanCache',analytics:'Analytics stack',clickhouse:'ClickHouse',
  collector:'Collector',backend:'Backend',frontend:'Frontend',
};

export function ApplianceOperations(){
  const [snapshot,setSnapshot]=useState(null),[error,setError]=useState(''),[notice,setNotice]=useState('');
  const [busy,setBusy]=useState(false),[selected,setSelected]=useState('lancache'),[rebootText,setRebootText]=useState('');
  useEffect(()=>{
    let stopped=false,request=null;
    async function refresh(){
      if(request)return;
      request=new AbortController();
      try{
        const data=await get('appliance/status',{},request.signal);
        if(!stopped){setSnapshot(data);setError('')}
      }catch(e){
        if(!stopped&&e.name!=='AbortError'){
          setSnapshot(null);setError('Host operations unavailable (disabled, reconnecting or host agent offline).');
        }
      }finally{request=null}
    }
    refresh();const timer=setInterval(refresh,5000);
    return ()=>{stopped=true;clearInterval(timer);request?.abort()}
  },[]);
  const active=snapshot?.jobs?.some(j=>['queued','running','reboot_requested'].includes(j.state));
  const disabled=busy||!snapshot?.available||active;
  async function perform(action,target,confirmation=''){
    if(disabled)return;
    const message=action==='restart'?'Restart '+(labels[target]||target)+'? Active requests may be interrupted.'+(target==='lancache'?' Analytics will also restart to preserve the service dependency.':''):
      action==='backup'?'Create a configuration-only backup? No cache data or password files are included.':
      'Reboot the whole server? The dashboard and cache will temporarily go offline.';
    if(!window.confirm(message))return;
    setBusy(true);setNotice('Confirming operation…');
    try{
      const {nonce}=await post('challenge',{action,target});
      // Never retry execution automatically, especially if the dashboard is itself restarted.
      const job=await post('execute',{action,target,nonce,confirmation});
      setNotice('Accepted '+job.action+' / '+job.target+' · '+job.id.slice(0,8)+'. Check recent operations for the result.');
      setSnapshot(s=>s?{...s,jobs:[...(s.jobs||[]),job]}:s);
      setRebootText('');
    }catch(e){
      setNotice('Operation not confirmed: '+e.message+'. Check recent operations before trying again.');
    }finally{setBusy(false)}
  }
  return <section className="md-card appliance-operations">
    <header className="md-card-header"><h2 className="card-title">Appliance operations</h2></header>
    <div className="md-card-body">
      <p className="dash-note">Host operations are opt-in and limited to the approved service list. Restart never clears cached files. Configuration backups are not data backups.</p>
      {error&&<p role="status" className="dash-note">{error}</p>}
      {snapshot?.available&&<>
        <div className="ops-grid">
          {Object.entries(snapshot.units||{}).map(([name,value])=><div className="ops-status" key={name}><strong>{name}</strong><span>{value}</span></div>)}
          {Object.entries(snapshot.containers||{}).map(([name,value])=><div className="ops-status" key={name}><strong>{name}</strong><span>{value}</span></div>)}
        </div>
        <div className="ops-grid">
          <div className="field ops-action"><label htmlFor="ops-target">Service to restart</label>
            <select id="ops-target" value={selected} onChange={e=>setSelected(e.target.value)}>
              {(snapshot.restart_targets||[]).map(target=><option key={target} value={target}>{labels[target]||target}</option>)}
            </select>
            <button type="button" disabled={disabled} onClick={()=>perform('restart',selected)}>Restart service</button>
          </div>
          <div className="field ops-action"><span>Configuration backup</span>
            <button type="button" disabled={disabled} onClick={()=>perform('backup','configuration')}>Create backup</button>
            {(snapshot.backup_ids||[]).slice().reverse().map(id=><a key={id} href={'/api/appliance/backups/'+id} download>Download {id.slice(0,8)}</a>)}
          </div>
          <div className="field ops-action"><label htmlFor="ops-reboot">Type REBOOT to confirm server reboot</label>
            <input id="ops-reboot" value={rebootText} onChange={e=>setRebootText(e.target.value)} autoComplete="off"/>
            <button type="button" disabled={disabled||rebootText!=='REBOOT'} onClick={()=>perform('reboot','host',rebootText)}>Reboot server</button>
          </div>
        </div>
        <h4>Recent operations</h4>
        {!snapshot.jobs?.length&&<p className="dash-note">No operations recorded yet.</p>}
        {(snapshot.jobs||[]).slice().reverse().map(job=><p key={job.id}>
          {new Date(job.created_at*1000).toLocaleString()} · {job.action} / {job.target} · <strong>{job.state}</strong>
        </p>)}
      </>}
      {notice&&<p role="status" className="dash-note">{notice}</p>}
    </div>
  </section>;
}
