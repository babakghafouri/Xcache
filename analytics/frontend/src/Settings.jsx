import React,{useEffect,useState} from 'react';
import {get,put} from './api';
import {date,brandAlertText} from './format';
import {Table} from './ui';

const fields=[
  ['disk_warning_pct','Disk warning (%)'],['disk_critical_pct','Disk critical (%)'],
  ['queue_warning_pct','Queue warning (%)'],['queue_critical_pct','Queue critical (%)'],
  ['cpu_warning_pct','CPU warning (%)'],['cpu_critical_pct','CPU critical (%)'],
  ['ram_warning_pct','RAM warning (%)'],['ram_critical_pct','RAM critical (%)'],
  ['swap_warning_pct','Swap warning (%)'],['swap_critical_pct','Swap critical (%)'],
];
const defaults={
  disk_warning_pct:85,disk_critical_pct:95,queue_warning_pct:80,queue_critical_pct:95,
  cpu_warning_pct:85,cpu_critical_pct:95,ram_warning_pct:85,ram_critical_pct:95,
  swap_warning_pct:85,swap_critical_pct:95,
};

export function Settings({onNavigate}){
  const [values,setValues]=useState(null);
  const [seconds,setSeconds]=useState(10);
  const [source,setSource]=useState('environment');
  const [loading,setLoading]=useState(true);
  const [saving,setSaving]=useState(false);
  const [error,setError]=useState('');
  const [notice,setNotice]=useState('');
  const [history,setHistory]=useState([]);
  const [historyError,setHistoryError]=useState('');
  const writeAllowed=window.isSecureContext===true;

  useEffect(()=>{
    const controller=new AbortController();
    get('settings/alerts',{},controller.signal).then(data=>{
      setValues({...defaults,...data.thresholds});
      setSeconds(data.resource_sustained_seconds??10);
      setSource(data.source||'environment');
    }).catch(e=>{if(e.name!=='AbortError')setError(e.message)}).finally(()=>setLoading(false));
    get('alerts/history',{limit:100},controller.signal).then(data=>setHistory(data.items||[])).catch(e=>{if(e.name!=='AbortError')setHistoryError(e.message)});
    return ()=>controller.abort();
  },[]);

  const change=(key,value)=>setValues(current=>({...current,[key]:value===''?'':Number(value)}));
  async function save(event){
    event.preventDefault();
    if(!writeAllowed)return;
    setSaving(true);setError('');setNotice('');
    try{
      const data=await put('settings/alerts',{thresholds:values,resource_sustained_seconds:Number(seconds)});
      setValues(data.thresholds);setSeconds(data.resource_sustained_seconds);setSource(data.source);
      setNotice('Alert settings saved persistently.');
    }catch(e){setError(e.message)}
    finally{setSaving(false)}
  }

  return <section className="md-card">
    <header className="md-card-header">
      <div className="md-heading"><h2 className="card-title">Alert settings</h2>
        <span className="md-range-note">Source: {source==='database'?'Persistent database':'Environment defaults'}</span>
      </div>
    </header>
    <div className="md-card-body">
      {!writeAllowed&&<p role="status" className="au-note">Read-only management access. Use an approved HTTPS origin or local tunnel to save alert settings.</p>}
      {loading?<p role="status" className="dash-note">Loading alert settings…</p>:error&& !values?<p role="alert" className="error">{error}</p>:null}
      {values&&<form onSubmit={save}>
        <div className="tool-cards">
          {fields.map(([key,label])=><label className="field" key={key}>
            <span>{label}</span>
            <input type="number" disabled={!writeAllowed} min="0" max="100" step="0.5" required value={values[key]}
              onChange={event=>change(key,event.target.value)}/>
          </label>)}
          <label className="field">
            <span>CPU / RAM / swap sustained duration (seconds)</span>
            <input type="number" disabled={!writeAllowed} min="1" max="119" step="1" required value={seconds}
              onChange={event=>setSeconds(event.target.value)}/>
          </label>
        </div>
        <p className="dash-note">Warning thresholds must be lower than critical thresholds. Host resource alerts require the configured continuous sample duration. Disk and queue alerts use current measurements.</p>
        {error&&<p role="alert" className="error">{error}</p>}
        {notice&&<p role="status" className="muted">{notice}</p>}
        <button type="submit" disabled={saving||loading||!writeAllowed}>{saving?'Saving…':'Save alert settings'}</button>
      </form>}
      <section className="md-card" style={{marginTop:16}}>
        <header className="md-card-header"><h3 className="card-title">Alert history · last 100 transitions</h3></header>
        <div className="md-card-body">
          {historyError?<p role="status" className="dash-note">{historyError}</p>:<Table headers={['Time','Alert','Transition','Severity','Details']} rows={history.map(item=>[date(item.observed_at),brandAlertText(item.title)||item.alert_id,item.transition,item.severity,brandAlertText(item.message)])}/>}
          <p className="dash-note">History is retained for 180 days. Only state changes and severity changes are recorded; resolved alerts remain available for review.</p>
        </div>
      </section>
      <section className="md-card" style={{marginTop:16}}><header className="md-card-header"><h3 className="card-title">XCache Maintenance</h3></header><div className="md-card-body"><p className="dash-note">Manage host status, service restart and configuration backup in the opt-in operations panel.</p><button type="button" onClick={()=>onNavigate('operations')}>Open XCache Maintenance</button></div></section>
    </div>
  </section>;
}
