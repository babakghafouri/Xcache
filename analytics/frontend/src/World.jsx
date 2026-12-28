import React,{useEffect,useRef,useState} from 'react';
import atlas from 'world-atlas/countries-110m.json';
import codes from './countries.json';
import {size,num} from './format';
import {get} from './api';
import './world.css';

// TopoJSON delta coordinates. Neighbours share arcs, sometimes reversed.
const arcs=atlas.arcs.map(arc=>{
  let x=0,y=0;
  const {scale,translate}=atlas.transform;
  return arc.map(([dx,dy])=>{
    x+=dx; y+=dy;
    return [(x*scale[0]+translate[0]+180)*2, (90-y*scale[1]-translate[1])*2].map(n=>n.toFixed(2)).join(',');
  });
});
function ring(ids){
  return 'M'+ids.flatMap(i=>i<0?[...arcs[~i]].reverse():arcs[i]).join('L')+'Z';
}
const shapes=atlas.objects.countries.geometries.map(g=>({
  code:codes[Number(g.id)],name:g.properties.name,
  path:(g.type==='Polygon'?g.arcs:g.arcs.flat()).map(ring).join('')
}));
const names=new Intl.DisplayNames(['en'],{type:'region'});
const flag=code=>String.fromCodePoint(...[...code].map(x=>127397+x.charCodeAt(0)));
export function World({rows,selected,onSelect,compact=false}){
  const [metric,setMetric]=useState('total_bytes'),[view,setView]=useState([1,0,0]);
  const [hover,setHover]=useState(''),[status,setStatus]=useState(null);
  const el=useRef(),drag=useRef(),[zoom,x,y]=view;
  useEffect(()=>{
    const a=new AbortController();
    get('network-intelligence/sources',{},a.signal).then(setStatus).catch(()=>{if(!a.signal.aborted)setStatus(false)});
    return ()=>a.abort();
  },[]);
  const groups=new Map();
  let local=0,unknown=0;
  for(const row of rows){
    if(row.network_type && row.network_type!=='public'){local+=row.total_bytes;continue}
    if(!/^[A-Z]{2}$/.test(row.country)){unknown+=row.total_bytes;continue}
    groups.set(row.country,(groups.get(row.country)||0)+row[metric]);
  }
  const ranked=[...groups].sort((a,b)=>b[1]-a[1]);
  const peak=Math.max(1,ranked[0]?.[1]||0);
  const display=v=>metric==='total_bytes'?size(v):num(v)+' IPs';
  const label=k=>flag(k)+' '+names.of(k)+' · '+display(groups.get(k)||0);
  function magnify(step){
    const z=Math.min(8,Math.max(1,zoom*step));
    setView([z,360+(x-360)*z/zoom,180+(y-180)*z/zoom]);
  }
  function move(e){
    if(!drag.current)return;
    const r=e.currentTarget.getBoundingClientRect();
    const [sx,sy,ox,oy]=drag.current;
    const dx=e.clientX-sx,dy=e.clientY-sy;
    if(Math.abs(dx)+Math.abs(dy)>4)drag.current.moved=true;
    setView([zoom,Math.min(0,Math.max(720*(1-zoom),ox+dx*720/r.width)),Math.min(0,Math.max(360*(1-zoom),oy+dy*360/r.height))]);
  }
  return <section ref={el} className={"xc-world"+(compact?" xc-world-compact":"")} aria-label="World traffic">
    <div className="xc-tools">{!compact&&<><strong>Network Intelligence</strong><span lang="fa" dir="rtl">جغرافیا و اطلاعات شبکه کاربران</span></>}
      <select aria-label="Map metric" value={metric} onChange={e=>setMetric(e.target.value)}><option value="total_bytes">Traffic</option><option value="unique_ips">Unique IPs</option></select>
      <button type="button" aria-label="Zoom in" onClick={()=>magnify(1.5)}>+</button>
      <button type="button" aria-label="Zoom out" onClick={()=>magnify(1/1.5)}>−</button>
      <button type="button" onClick={()=>{setView([1,0,0]);onSelect('')}}>Reset</button>
      <button type="button" onClick={()=>document.fullscreenElement?document.exitFullscreen():el.current.requestFullscreen?.()}>Full screen</button>
    </div>
    <div className="xc-atlas">
      <svg viewBox="0 0 720 360" role="img" aria-label="Country traffic. Use the country list to filter details."
        onPointerDown={e=>{drag.current=[e.clientX,e.clientY,x,y];e.currentTarget.setPointerCapture(e.pointerId);drag.current.code=e.target.dataset.code}}
        onPointerMove={move} onPointerCancel={()=>drag.current=null}
        onPointerUp={()=>{const d=drag.current;drag.current=null;if(d&&!d.moved&&groups.has(d.code))onSelect(d.code===selected?'':d.code)}}
        onPointerLeave={()=>setHover('')}>
        <g transform={'translate('+x+' '+y+') scale('+zoom+')'}>
          {shapes.map(({code,name,path},i)=>{
            const value=groups.get(code);
            const title=value!=null?label(code):name+' · No mapped traffic';
            return <path key={i} data-code={code} d={path} fillRule="evenodd" vectorEffect="non-scaling-stroke"
              fill={value!=null?'hsl(184 80% '+(73-45*Math.sqrt(value/peak))+'%)':'var(--text-muted)'}
              fillOpacity={value!=null?1:.22} stroke={selected&&selected===code?'#f59e0b':'var(--bg-card,#fff)'} strokeWidth={selected&&selected===code?2:.55}
              onPointerEnter={()=>setHover(title)}><title>{title}</title></path>;
          })}
        </g>
      </svg>
      <aside><b>{hover||'Traffic by country'}</b>
        {!ranked.length&&<p>No public IPs mapped in this range.</p>}
        {ranked.map(([k])=><button type="button" key={k} aria-pressed={selected===k} onClick={()=>onSelect(k===selected?'':k)}>{label(k)}</button>)}
      </aside>
    </div>
    <div className="xc-tools"><span>0</span><i className="xc-scale"/><span>{display(peak)}</span><span>Unmapped public · {size(unknown)}</span><span>Local / non-public · {size(local)}</span>
      {selected&&<button type="button" onClick={()=>onSelect('')}>Clear {selected} ×</button>}</div>
    {rows[0]?.limited&&<p role="status">Coverage limited to the top 15,000 IPs by volume.</p>}
    <p className="dash-note">{status===null?'Reading sources…':status===false?'Source status unavailable':(Object.values(status.sources||{}).map(s=>s.name+' · '+new Date(s.build*1000).toISOString().slice(0,10)).join(' / ')||'No local database loaded')} · Approximate country totals · Natural Earth 110m · <a href="https://db-ip.com/" target="_blank" rel="noreferrer">IP geolocation by DB-IP</a></p>
  </section>;
}
