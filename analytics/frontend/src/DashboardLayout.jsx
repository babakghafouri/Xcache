import React,{useEffect,useState} from 'react';
const KEY='xcache-dashboard-layout-v1';
const specs=[
 ['summary','XCC overview metrics',12],['network','Network traffic',12],['traffic','Cache traffic',10],['delivery','Delivery rate',2],
 ['storage','Storage I/O',8],['capacity','Disk capacity',4],['collector','Collector pipeline',4],
 ['alerts','Active alerts',4],
 ['requests','HTTP requests',4],['resources','System resources',4],['countries','Network Intelligence',4],['geo-map','World traffic map',8],['geo-asn','ASN traffic',4,true],
 ['efficiency','Cache efficiency',4],['totals','Delivery totals',4],['apps','Apps Usage',4],
 ['flow','Cache flow',12]
];
const widths=[2,4,6,8,10,12];
const defaults=()=>specs.map(([id,label,span,hidden=false])=>({id,span,hidden}));
const labels=Object.fromEntries(specs.map(([id,label])=>[id,label]));
export function normalizeLayout(value){
 const base=defaults(), known=new Map(base.map(x=>[x.id,x])),seen=new Set(),out=[];
 for(const item of Array.isArray(value)?value:[]){
  if(!item||!known.has(item.id)||seen.has(item.id))continue;
  seen.add(item.id);out.push({id:item.id,span:widths.includes(item.span)?item.span:known.get(item.id).span,hidden:item.hidden===true});
 }
 const missing=base.filter(x=>!seen.has(x.id));
 return seen.has('summary') ? [...out,...missing] : [base.find(x=>x.id==='summary'),...out,...missing.filter(x=>x.id!=='summary')];
}
function load(){try{return normalizeLayout(JSON.parse(localStorage.getItem(KEY)))}catch{return defaults()}}
export function DashboardLayout({children}){
 const [items,setItems]=useState(load),[editing,setEditing]=useState(false),[drag,setDrag]=useState(null),[catalog,setCatalog]=useState(false);
 useEffect(()=>{try{localStorage.setItem(KEY,JSON.stringify(items))}catch{}},[items]);
 const cards={};React.Children.forEach(children,c=>{if(React.isValidElement(c))cards[c.key]=c});
 const change=(id,patch)=>setItems(old=>old.map(x=>x.id===id?{...x,...patch}:x));
 const move=(from,to)=>{if(!from||from===to)return;setItems(old=>{const a=old.findIndex(x=>x.id===from),b=old.findIndex(x=>x.id===to);if(a<0||b<0)return old;const next=[...old];next.splice(b,0,next.splice(a,1)[0]);return next})};
 const visible=items.filter(x=>!x.hidden&&cards[x.id]),hidden=items.filter(x=>x.hidden&&cards[x.id]);
 return <><div className="md-card layout-toolbar"><div><strong>Dashboard layout</strong>{editing&&<small>Drag handles or use arrows. Changes are saved in this browser.</small>}</div><div className="layout-actions">
 <button type="button" className="layout-add" aria-expanded={catalog} aria-controls="dashboard-card-library" onClick={()=>setCatalog(v=>!v)}>＋ Add card{hidden.length>0&&<span className="layout-count">{hidden.length}</span>}</button>
 {editing&&<button type="button" onClick={()=>setItems(defaults())}>Reset layout</button>}
 <button type="button" aria-pressed={editing} onClick={()=>{setEditing(v=>!v);setDrag(null)}}>{editing?'Done':'Customize dashboard'}</button>
 </div>{catalog&&<section id="dashboard-card-library" className="layout-catalog" aria-label="Card library"><div className="layout-catalog-head"><strong>Card library</strong><small>{hidden.length} available · {visible.length} on dashboard</small></div><div className="layout-catalog-grid">{items.filter(x=>cards[x.id]).map(x=><div className={'layout-catalog-card'+(x.hidden?' is-available':'')} key={x.id}><div><strong>{labels[x.id]}</strong><small>{x.span}/12 width</small></div><button type="button" disabled={!x.hidden} aria-label={x.hidden?'Add '+labels[x.id]:labels[x.id]+' already added'} onClick={()=>change(x.id,{hidden:false})}>{x.hidden?'＋ Add':'Added'}</button></div>)}</div>{!hidden.length&&<p className="dash-note">All available cards are on your dashboard. Hide a card to make it available again.</p>}</section>}</div>
 <div className={'overview-grid md-dashboard layout-grid'+(editing?' layout-editing':'')}>
 {visible.map((x,i)=><div key={x.id} data-card={x.id} data-span={x.span} className={'layout-item'+(drag===x.id?' layout-dragging':'')} style={{'--card-span':x.span}} onDragOver={e=>{if(editing&&drag){e.preventDefault();e.dataTransfer.dropEffect='move'}}} onDrop={e=>{if(!editing||!drag)return;e.preventDefault();move(drag,x.id);setDrag(null)}}>
 {editing&&<div className="layout-controls"><button type="button" className="layout-handle" draggable onDragStart={e=>{e.dataTransfer.setData('text/plain',x.id);e.dataTransfer.effectAllowed='move';setDrag(x.id)}} onDragEnd={()=>setDrag(null)} aria-label={'Drag '+labels[x.id]} title="Drag to reorder">⠿</button><span>{labels[x.id]}</span>
 <button type="button" disabled={i===0} onClick={()=>move(x.id,visible[i-1].id)} aria-label={'Move '+labels[x.id]+' earlier'}>↑</button>
 <button type="button" disabled={i===visible.length-1} onClick={()=>move(x.id,visible[i+1].id)} aria-label={'Move '+labels[x.id]+' later'}>↓</button>
 <select aria-label={'Width '+labels[x.id]} value={x.span} onChange={e=>change(x.id,{span:Number(e.target.value)})}>{widths.map(w=><option key={w} value={w}>{w}/12</option>)}</select>
 <button type="button" onClick={()=>change(x.id,{hidden:true})} aria-label={'Hide '+labels[x.id]}>×</button></div>}
 {cards[x.id]}</div>)}
 {!visible.length&&<p className="layout-empty">All cards hidden. Use Add card to restore your dashboard.</p>}
 </div></>
}
