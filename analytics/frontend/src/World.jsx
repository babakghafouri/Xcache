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
// Use the largest exterior ring so overseas territories do not displace labels.
function centre(shape){
 let best=0,point;
 for(const ring of shape.path.split('M').slice(1)){
  const coords=ring.slice(0,-1).split('L').map(p=>p.split(',').map(Number));
  let a=0,x=0,y=0;
  coords.forEach(([u,v],i)=>{const [s,t]=coords[(i+1)%coords.length],cross=u*t-s*v;a+=cross;x+=(u+s)*cross;y+=(v+t)*cross});
  if(Math.abs(a)>best){best=Math.abs(a);point=[x/(3*a),y/(3*a)]}
 }
 return point;
}
const anchors=new Map(shapes.filter(s=>s.code).map(s=>[s.code,centre(s)]));
const names=new Intl.DisplayNames(['en'],{type:'region'});
const flag=code=>String.fromCodePoint(...[...code].map(x=>127397+x.charCodeAt(0)));
export function World({rows,selected,onSelect,compact=false}){
  const [metric,setMetric]=useState('unique_ips'),[view,setView]=useState([1,0,0]);
  const [hover,setHover]=useState(''),[status,setStatus]=useState(null);
  const el=useRef(),drag=useRef(),[zoom,x,y]=view;
  useEffect(()=>{
    const a=new AbortController();
    get('network-intelligence/sources',{},a.signal).then(setStatus).catch(()=>{if(!a.signal.aborted)setStatus(false)});
    return ()=>a.abort();
  },[]);
  const [list,setList]=useState(false),[asn,filter]=useState('');
  const networks=[...new Set(rows.filter(r=>r.asn).map(r=>String(r.asn)))].sort();
  const active=networks.includes(asn)?asn:'';
  const groups=new Map();
  let local=0,unknown=0;
  for(const row of rows){
    if(active&&String(row.asn)!==active)continue;
    if(row.network_type && row.network_type!=='public'){local+=row.total_bytes;continue}
    if(!/^[A-Z]{2}$/.test(row.country)){unknown+=row.total_bytes;continue}
    groups.set(row.country,(groups.get(row.country)||0)+row[metric]);
  }
  const ranked=[...groups].sort((a,b)=>b[1]-a[1]);
  const peak=Math.max(1,ranked[0]?.[1]||0);
  const display=v=>metric==='total_bytes'?size(v):v.toLocaleString('en-US')+(v===1?' IP':' IPs');
  const total=ranked.reduce((sum,[,v])=>sum+v,0);
  const focus=groups.has(selected)?anchors.get(selected):null;
  const pins=[];
  for(const [code,value] of ranked){
    const p=anchors.get(code);if(!p)continue;
    const [u,v]=p,px=x+u*zoom,py=y+v*zoom;
    if(px<0||px>720||py<0||py>360)continue;
    const caption=metric==='unique_ips'?value.toLocaleString('en-US'):display(value);
    const width=caption.length*5+6;
    if(pins.some(q=>Math.abs(q.u-u)*zoom<(width+q.width)/2&&Math.abs(q.v-v)*zoom<14))continue;
    pins.push({code,u,v,caption,width});
  }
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
      <button type="button" aria-pressed={!list} onClick={()=>setList(false)}>Map</button>
      <button type="button" aria-pressed={list} onClick={()=>setList(true)}>Country list</button>
      <b>{display(total)} mapped</b>
      <select aria-label="Client network" value={active} onChange={e=>{filter(e.target.value);onSelect('')}}><option value="">All clients</option>{networks.map(id=><option key={id} value={id}>AS{id}</option>)}</select>
      <select aria-label="Map metric" value={metric} onChange={e=>setMetric(e.target.value)}><option value="total_bytes">Traffic</option><option value="unique_ips">Unique IPs</option></select>
      <button type="button" aria-label="Zoom in" onClick={()=>magnify(1.5)}>+</button>
      <button type="button" aria-label="Zoom out" onClick={()=>magnify(1/1.5)}>−</button>
      <button type="button" onClick={()=>{setView([1,0,0]);onSelect('')}}>Reset</button>
      <button type="button" onClick={()=>document.fullscreenElement?document.exitFullscreen():el.current.requestFullscreen?.()}>Full screen</button>
    </div>
    <div className={"xc-atlas "+(list?"xc-list":"xc-map")}>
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
              fill={value!=null?'hsl(195 84% '+(32+29*Math.sqrt(value/peak))+'%)':'#20344d'}
              fillOpacity={value!=null?1:1} stroke={selected&&selected===code?'#f59e0b':value!=null?'#65d9ff':'#324963'} strokeWidth={selected&&selected===code?2:.55}
              onPointerEnter={()=>setHover(title)}><title>{title}</title></path>;
          })}
          <g pointerEvents="none">
            {focus&&pins.filter(p=>p.code!==selected).slice(0,20).map(({u,v,code})=><path key={code} d={'M'+focus.join(',')+' Q'+(focus[0]+u)/2+','+Math.max(4,Math.min(focus[1],v)-Math.abs(u-focus[0])*.18)+' '+u+','+v} fill="none" stroke="#52d8ff" strokeOpacity=".6" strokeWidth={1/zoom}/>)}
            {pins.map(({code,u,v,caption})=><g key={code} transform={'translate('+u+' '+v+') scale('+1/zoom+')'}><circle r="2" fill="#9ceaff"/><text y="-4" textAnchor="middle" fill="#ffb5d7" fontSize="9" fontWeight="700" stroke="#071727" strokeWidth="2" paintOrder="stroke">{caption}</text></g>)}
          </g>
        </g>
      </svg>
      <aside><b>{hover||'Traffic by country'}</b>
        {!ranked.length&&<p>No public IPs mapped in this range.</p>}
        {ranked.map(([k])=><button type="button" key={k} aria-pressed={selected===k} onClick={()=>onSelect(k===selected?'':k)}>{label(k)}</button>)}
      </aside>
    </div>
    {focus&&!list&&<p className="dash-note">Comparison with {names.of(selected)} · arcs do not represent network routes.</p>}
    <div className="xc-tools"><span>0</span><i className="xc-scale"/><span>{display(peak)}</span><span>Unmapped public · {size(unknown)}</span><span>Local / non-public · {size(local)}</span>
      {selected&&<button type="button" onClick={()=>onSelect('')}>Clear {selected} ×</button>}</div>
    {rows[0]?.limited&&<p role="status">Coverage limited to the top 15,000 IPs by volume.</p>}
    <p className="dash-note">{status===null?'Reading sources…':status===false?'Source status unavailable':(Object.values(status.sources||{}).map(s=>s.name+' · '+new Date(s.build*1000).toISOString().slice(0,10)).join(' / ')||'No local database loaded')} · Approximate country totals · Natural Earth 110m · <a href="https://db-ip.com/" target="_blank" rel="noreferrer">IP geolocation by DB-IP</a></p>
  </section>;
}
