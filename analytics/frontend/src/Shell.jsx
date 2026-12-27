import React,{useEffect,useRef,useState} from 'react';
import {SessionExit} from './SessionExit';
import {navigationGroups,pageMeta,contextualPages,hasAutoRefresh,hasGlobalRefresh} from './navigation.js';
export {pages} from './navigation.js';

export function Topbar({tab,onNavigate,theme,toggleTheme,onRefresh,auto,setAuto,error,sourceReady,sourceObserved}){
 const [nav,setNav]=useState(false),[now,setNow]=useState(new Date());
 const trigger=useRef(null),menu=useRef(null);
 const [,label,glyph]=pageMeta(tab);
 useEffect(()=>{const t=setInterval(()=>setNow(new Date()),1000);return()=>clearInterval(t)},[]);
 useEffect(()=>{
  if(!nav)return;
  const target=menu.current?.querySelector('[aria-current="page"]')||
    menu.current?.querySelector('[data-page="'+(contextualPages[tab]||'overview')+'"]')||
    menu.current?.querySelector('button');
  target?.focus();
  function close(e){
   if(e.key==='Escape'){e.preventDefault();setNav(false);trigger.current?.focus()}
  }
  function outside(e){
   if(!menu.current?.contains(e.target)&&!trigger.current?.contains(e.target))setNav(false)
  }
  window.addEventListener('keydown',close);
  window.addEventListener('pointerdown',outside);
  return()=>{window.removeEventListener('keydown',close);window.removeEventListener('pointerdown',outside)};
 },[nav,tab]);
 function select(key){setNav(false);onNavigate(key);trigger.current?.focus()}
 return <header className="md-topbar">
  <button ref={trigger} className="md-brand" type="button" onClick={()=>setNav(v=>!v)} aria-expanded={nav} aria-controls="xcache-navigation" title="Open navigation" aria-label="Open navigation">XCache<span>Dash</span> <span className="md-nav-chevron" aria-hidden="true">▾</span></button>
  <span className="md-divider"/>
  <span className="md-page-title"><span aria-hidden="true">{glyph}</span> {label}</span>
  <div className="md-top-actions">
   {hasGlobalRefresh(tab)&&<button className="md-icon" type="button" onClick={onRefresh} aria-label="Refresh" title="Refresh">↻</button>}
   {hasAutoRefresh(tab)&&<label className="md-auto"><input type="checkbox" checked={auto} onChange={e=>setAuto(e.target.checked)}/> Live</label>}
   <span className="md-clock">{now.toLocaleTimeString('en-GB')}</span>
   {sourceObserved&&<span className="md-source" title={error?'Service analytics unavailable':sourceReady?'Service analytics received':'Waiting for service analytics'}><i className={error?'down':sourceReady?'':'unknown'} aria-hidden="true"/><span>{error?'Data unavailable':sourceReady?'Analytics':'Waiting for data'}</span></span>}
   <button className="md-icon" type="button" onClick={toggleTheme} title="Toggle theme" aria-label="Toggle theme">{theme==='light'?'☾':'☀'}</button>
   <SessionExit/>
  </div>
  {nav&&<nav ref={menu} className="md-menu md-nav-grouped" id="xcache-navigation" aria-label="Pages" onBlur={e=>{if(e.relatedTarget&&!menu.current?.contains(e.relatedTarget)&&e.relatedTarget!==trigger.current)setNav(false)}}>
    {navigationGroups.map(group=><div className="md-nav-group" role="group" aria-labelledby={'nav-'+group.id} key={group.id}>
      <h2 className="md-nav-heading" id={'nav-'+group.id}>{group.label}</h2>
      {group.keys.map(key=>{const [,name,icon]=pageMeta(key);return <button type="button" key={key} data-page={key} aria-current={key===tab?'page':undefined} onClick={()=>select(key)}><span className="md-nav-glyph" aria-hidden="true">{icon}</span><span>{name}</span>{key==='reports'&&<small className="md-nav-context" aria-hidden="true">30d</small>}</button>})}
    </div>)}
  </nav>}
 </header>;
}
export function Metric({label,value,children}){return <div className="tool-card"><div className="tool-card-label">{label}</div><div className="tool-card-value">{value}</div><div className="tool-card-foot">{children}</div></div>}
