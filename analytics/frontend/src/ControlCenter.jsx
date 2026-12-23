import React,{useCallback,useEffect,useState} from 'react';
import {get} from './api';
import './control-center.css';

const resources=[
  {id:'resources',title:'Host resources',description:'CPU, memory and system resource telemetry.'},
  {id:'network',title:'Network interfaces',description:'Measured host network throughput and interface counters.'},
  {id:'storage-io',title:'Storage I/O',description:'Observed disk I/O telemetry; not cache-disk inventory.'},
  {id:'cache-capacity',title:'Cache capacity probe',description:'Capacity data only when an explicitly configured probe is available.'},
  {id:'storage-capacity',title:'Analytics storage',description:'ClickHouse filesystem capacity, not the LANCache content volume.'},
  {id:'collector',title:'Log collector',description:'Collector health, queue and ingestion state.'},
  {id:'alerts',title:'Active alerts',description:'Current alert evaluation from available telemetry.'},
];
const endpoints={
  resources:'resources',network:'network', 'storage-io':'storage-io',
  'cache-capacity':'cache-capacity','storage-capacity':'storage-capacity',
  collector:'collector',alerts:'alerts',
};
function pretty(value){
  if(value===null||value===undefined)return 'No data returned.';
  return JSON.stringify(value,null,2);
}
function ResourceCard({item,value,error,loading}){
  const received=value!==undefined&&value!==null;
  const explicitlyUnavailable=received&&typeof value==='object'&&value.available===false;
  const explicitlyAvailable=received&&typeof value==='object'&&value.available===true;
  const state=error?['unknown','ERROR']:!received?['unknown','NO DATA']:explicitlyUnavailable?['unknown','UNAVAILABLE']:explicitlyAvailable?['ok','LIVE']:['unknown','DATA'];
  return <section className="md-card xcc-control-card">
    <header className="md-card-header"><div><h2 className="card-title">{item.title}</h2><p className="xcc-control-sub">{item.description}</p></div><span className={'xcc-control-state '+state[0]}>{state[1]}</span></header>
    <div className="md-card-body">
      {loading&&!available?<p className="dash-note">Loading…</p>:error?<p className="dash-note" role="status">{error}</p>:<pre className="xcc-control-json">{pretty(value)}</pre>}
    </div>
  </section>;
}
export function ControlCenter(){
  const [data,setData]=useState({}),[errors,setErrors]=useState({}),[loading,setLoading]=useState(true),[refresh,setRefresh]=useState(0);
  const load=useCallback(async(signal)=>{
    const entries=await Promise.all(resources.map(async item=>{
      try{return [item.id,await get(endpoints[item.id],{},signal),null];}
      catch(e){return [item.id,undefined,e.name==='AbortError'?'':(e.message||'Resource unavailable.')];}
    }));
    if(signal.aborted)return;
    const next={},failed={};
    for(const [id,value,error] of entries){if(value!==undefined)next[id]=value;if(error)failed[id]=error;}
    setData(next);setErrors(failed);setLoading(false);
  },[]);
  useEffect(()=>{const controller=new AbortController();setLoading(true);load(controller.signal);return()=>controller.abort();},[load,refresh]);
  return <div className="xcc-control-page">
    <section className="md-card xcc-control-hero">
      <header className="md-card-header"><div><span className="xcc-eyebrow">XCC / LOCAL CONTROL PLANE</span><h1 className="card-title">XCache Control Center</h1><p className="xcc-control-sub">Built on this XCache instance’s own telemetry and health APIs. No external Manager service is required.</p></div><button type="button" onClick={()=>setRefresh(v=>v+1)} disabled={loading}>↻ Refresh</button></header>
      <div className="md-card-body">
        <div className="xcc-control-connection"><span className={'xcc-control-dot '+(!loading&&Object.keys(data).length>0?'connected':'')}/><strong>{loading?'Refreshing local telemetry…':Object.keys(data).length>0?'Local XCache API responding':'Local XCache API unavailable'}</strong><span className="xcc-control-mode">LOCAL API</span></div>
        <p className="xcc-control-warning">This view reports only data the current collectors and probes actually provide. It does not yet manage cache objects, prefill jobs, DNS, or remote nodes. Analytics storage capacity is not the LANCache cache-volume capacity.</p>
      </div>
    </section>
    <div className="xcc-control-grid">{resources.map(item=><ResourceCard key={item.id} item={item} value={data[item.id]} error={errors[item.id]} loading={loading}/>)}</div>
  </div>;
}
