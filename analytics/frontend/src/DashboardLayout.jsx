import React,{useEffect,useState} from 'react';
import {defaultLayout,layoutLabels as labels,layoutWidths as widths,normalizeLayout,restoreCard} from './dashboardData.js';
const KEY='xcache-dashboard-layout-v1';
export {normalizeLayout} from './dashboardData.js';
function load(){try{return normalizeLayout(JSON.parse(localStorage.getItem(KEY)))}catch{return defaultLayout()}}
export function DashboardLayout({children}){
 const [items,setItems]=useState(load),[editing,setEditing]=useState(false),[catalogOpen,setCatalogOpen]=useState(false),[drag,setDrag]=useState(null);
 useEffect(()=>{try{localStorage.setItem(KEY,JSON.stringify(items))}catch{}},[items]);
 const cards={};React.Children.forEach(children,c=>{if(React.isValidElement(c))cards[c.key]=c});
 const change=(id,patch)=>setItems(old=>old.map(x=>x.id===id?{...x,...patch}:x));
 const move=(from,to)=>{if(!from||from===to)return;setItems(old=>{const a=old.findIndex(x=>x.id===from),b=old.findIndex(x=>x.id===to);if(a<0||b<0)return old;const next=[...old];next.splice(b,0,next.splice(a,1)[0]);return next})};
 const visible=items.filter(x=>!x.hidden&&cards[x.id]),hidden=items.filter(x=>x.hidden&&cards[x.id]);
 return <><div className="md-card layout-toolbar"><div><strong>Dashboard layout</strong>{editing&&<small>Drag handles or use arrows. Changes are saved in this browser.</small>}</div><div className="layout-actions">
 {editing&&<button type="button" onClick={()=>setItems(defaultLayout())}>Reset layout</button>}
 <button type="button" aria-expanded={catalogOpen} aria-controls="card-catalog" onClick={()=>setCatalogOpen(open=>!open)}>Add Card</button>
 <button type="button" aria-pressed={editing} onClick={()=>{setEditing(v=>!v);setDrag(null)}}>{editing?'Done':'Customize dashboard'}</button>
 </div>{catalogOpen&&<section id="card-catalog" className="layout-catalog" aria-label="Card catalog">
 <div className="layout-catalog-head"><div><strong>Card catalog</strong><small role="status">{hidden.length?hidden.length+' card'+(hidden.length===1?'':'s')+' available to add':'All cards already added'}</small></div>
 <button type="button" onClick={()=>setCatalogOpen(false)}>Close catalog</button></div>
 <div className="layout-catalog-grid">{items.map(x=><div className="layout-catalog-item" key={x.id}>
 <span>{labels[x.id]}</span><button type="button" disabled={!x.hidden} aria-label={(x.hidden?'Add ':'Already added ')+labels[x.id]} onClick={()=>setItems(old=>restoreCard(old,x.id))}>{x.hidden?'Add':'Added'}</button>
 </div>)}</div>
 </section>}</div>
 <div className={'overview-grid md-dashboard layout-grid'+(editing?' layout-editing':'')}>
 {visible.map((x,i)=><div key={x.id} data-card={x.id} data-span={x.span} className={'layout-item'+(drag===x.id?' layout-dragging':'')} style={{'--card-span':x.span}} onDragOver={e=>{if(editing&&drag){e.preventDefault();e.dataTransfer.dropEffect='move'}}} onDrop={e=>{if(!editing||!drag)return;e.preventDefault();move(drag,x.id);setDrag(null)}}>
 {editing&&<div className="layout-controls"><button type="button" className="layout-handle" draggable onDragStart={e=>{e.dataTransfer.setData('text/plain',x.id);e.dataTransfer.effectAllowed='move';setDrag(x.id)}} onDragEnd={()=>setDrag(null)} aria-label={'Drag '+labels[x.id]} title="Drag to reorder">⠿</button><span>{labels[x.id]}</span>
 <button type="button" disabled={i===0} onClick={()=>move(x.id,visible[i-1].id)} aria-label={'Move '+labels[x.id]+' earlier'}>↑</button>
 <button type="button" disabled={i===visible.length-1} onClick={()=>move(x.id,visible[i+1].id)} aria-label={'Move '+labels[x.id]+' later'}>↓</button>
 <select aria-label={'Width '+labels[x.id]} value={x.span} onChange={e=>change(x.id,{span:Number(e.target.value)})}>{widths.map(w=><option key={w} value={w}>{w}/12</option>)}</select>
 <button type="button" onClick={()=>change(x.id,{hidden:true})} aria-label={'Hide '+labels[x.id]}>×</button></div>}
 {cards[x.id]}</div>)}
 {!visible.length&&<p className="layout-empty">All cards hidden. Use Add Card to restore cards.</p>}
 </div></>
}
