import React,{useCallback,useEffect,useState} from 'react';
import {get} from './api';
import './control-center.css';

const sections=[
  ['cache','Cache inventory','Read-only cache summary from LANCache Manager.'],
  ['persistent_prefill','Persistent Prefill','Existing persistent prefill sessions.'],
  ['scheduled_prefill','Scheduled Prefill','Existing schedules and configuration.'],
  ['operations_waiting','Waiting operations','Operations currently waiting in the manager queue.'],
  ['operations_runs','Recent operations','Recent operation records from the manager.'],
];
function safeText(value){
  if(value==null)return '—';
  if(typeof value==='string'||typeof value==='number'||typeof value==='boolean')return String(value);
  return JSON.stringify(value,null,2);
}
function Resource({id,title,description,resource}){
  return <section className="md-card xcc-control-card">
    <header className="md-card-header"><div><h2 className="card-title">{title}</h2><p className="xcc-control-sub">{description}</p></div><span className={'xcc-control-state '+(resource?.available?'ok':'unknown')}>{resource?.available?'AVAILABLE':'UNAVAILABLE'}</span></header>
    <div className="md-card-body">
      {resource?.available?<pre className="xcc-control-json">{safeText(resource.data)}</pre>:<p className="dash-note" role="status">{resource?.error||'No verified data is available.'}</p>}
    </div>
  </section>;
}
export function ControlCenter(){
  const [data,setData]=useState(null),[loading,setLoading]=useState(true),[error,setError]=useState(''),[refresh,setRefresh]=useState(0);
  const load=useCallback(async(signal)=>{
    try{const result=await get('control-plane/summary',{},signal);setData(result);setError('');}
    catch(e){if(e.name!=='AbortError')setError(e.message||'Unable to load Control Center.');}
    finally{if(!signal.aborted)setLoading(false);}
  },[]);
  useEffect(()=>{const controller=new AbortController();setLoading(true);load(controller.signal);return()=>controller.abort();},[load,refresh]);
  const connected=data?.connected===true;
  return <div className="xcc-control-page">
    <section className="md-card xcc-control-hero">
      <header className="md-card-header"><div><span className="xcc-eyebrow">XCC / CONTROL PLANE</span><h1 className="card-title">XCache Control Center</h1><p className="xcc-control-sub">Operational visibility, integrated into the existing MikroDash interface.</p></div><button type="button" onClick={()=>setRefresh(v=>v+1)} disabled={loading}>↻ Refresh</button></header>
      <div className="md-card-body">
        <div className="xcc-control-connection"><span className={'xcc-control-dot '+(connected?'connected':'')}/><strong>{loading?'Checking connection…':connected?'Manager connected':'Manager not connected'}</strong><span className="xcc-control-mode">READ-ONLY</span></div>
        <p className="dash-note" role="status">{data?.message||error||(loading?'Checking configured Manager connection…':'No connection status received.')}</p>
        <p className="xcc-control-warning">This page performs read-only requests. No cache deletion, prefill start/stop, schedule changes, or other write operation is exposed.</p>
      </div>
    </section>
    {error&&<p className="error" role="alert">{error}</p>}
    <div className="xcc-control-grid">
      {sections.map(([id,title,description])=><Resource key={id} id={id} title={title} description={description} resource={data?.resources?.[id]}/>)}
    </div>
  </div>;
}
