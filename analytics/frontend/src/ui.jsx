import React,{useEffect,useState} from 'react';
import {get} from './api';
import {num} from './format';
export function useData(path,params,refresh=0,enabled=true,pollMs=0){
 const [state,set]=useState({data:null,error:'',loading:true});
 const key=JSON.stringify(params);
 useEffect(()=>{if(!enabled)return;const c=new AbortController();let active=true,timer;
 const load=async()=>{try{const data=await get(path,JSON.parse(key),c.signal);if(active)set({data,error:'',loading:false});}catch(e){if(active&&e.name!=='AbortError')set(s=>({...s,error:e.message,loading:false}));}finally{if(active&&pollMs>0)timer=setTimeout(load,pollMs);}};
 set(s=>({...s,loading:!s.data,error:''}));load();
 return()=>{active=false;clearTimeout(timer);c.abort();};},[path,key,refresh,enabled,pollMs]);
 return state;
}
export function Panel({title,sub,children,extra}){return <section className="panel md-card"><header className="panel-head md-card-header"><div><h2 className="card-title">{title}</h2>{sub&&<p>{sub}</p>}</div>{extra}</header><div className="md-card-body">{children}</div></section>;}
export function Feedback({state,children}){return <>{state.error&&<p className="error" role="alert">{state.error}</p>}{state.loading&&<p className="muted" role="status">در حال دریافت داده…</p>}{!state.error&&state.data!=null&&children}</>;}
export function Badge({value}){return <span dir="ltr" className={'tag '+(value==='HIT'?'hit':['MISS','BYPASS','EXPIRED'].includes(value)?'miss':'other')}>{value}</span>;}
export function Select({value,onChange,options,label}){return <label className="field"><span>{label}</span><select value={value} onChange={e=>onChange(e.target.value)}>{options.map(([v,t])=><option key={v} value={v}>{t}</option>)}</select></label>;}
export function Input({value,onChange,label,placeholder,type='text'}){return <label className="field"><span>{label}</span><input type={type} value={value} onChange={e=>onChange(e.target.value)} placeholder={placeholder}/></label>;}
export function Table({headers,rows}){return <div className="table-wrap" tabIndex={0}><table><thead><tr>{headers.map((h,i)=><th key={i} scope="col">{h}</th>)}</tr></thead><tbody>{rows.length?rows.map((r,i)=><tr key={i}>{r.map((v,j)=><td key={j}>{v}</td>)}</tr>):<tr><td colSpan={headers.length} className="muted">داده‌ای برای این بازه وجود ندارد.</td></tr>}</tbody></table></div>;}
export function Pager({page,setPage,more}){return <div className="pager"><button disabled={!page} onClick={()=>setPage(page-1)}>قبلی</button><span>صفحه {num(page+1)}</span><button disabled={!more} onClick={()=>setPage(page+1)}>بعدی</button></div>;}
