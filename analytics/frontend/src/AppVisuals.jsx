import React from 'react';

const fmt=new Intl.NumberFormat('en-US',{maximumFractionDigits:1});
const bytes=n=>{let i=0,v=Number(n)||0;while(v>=1000&&i<5){v/=1000;i++}return fmt.format(v)+' '+['B','KB','MB','GB','TB','PB'][i]};
const catalog={'Steam':['Gaming','#1689b9','steam'],'Epic Games':['Gaming','#6c7589','epic-games'],'Riot Games':['Gaming','#d32943','riot-games'],'PlayStation':['Gaming','#3979df','playstation'],'Xbox':['Gaming','#16853b','xbox'],'Blizzard':['Gaming','#0099dc','battle-net'],'Windows Update':['Updates','#0085cc','windows-update'],'EA':['Gaming','#e34743','ea'],'Ubisoft':['Gaming','#7255c6','ubisoft'],'GOG':['Gaming','#9b55d1','gog'],'Nintendo':['Gaming','#e90027','nintendo'],'Other':['Unclassified','#9aa8bd','']};
export const palette=['#0099cc','#407cf0','#f58a26','#f4ac25','#e94153','#14a3a3','#7968d8'];
function meta(name){return catalog[name]||['Other services',palette[Array.from(name).reduce((a,c)=>a+c.charCodeAt(0),0)%palette.length],'']}
export function decorate(r,total){const [category,color,icon]=meta(r.service);return {...r,category,color,icon,share:total?100*r.total_bytes/total:0}}
export function Badge({row,kind='sm'}){return <span className={'app-badge app-badge-'+kind} style={{'--app':row.color}}>{row.icon?<img className={'app-logo app-logo-'+kind} src={'/app-icons/'+row.icon+'.svg'} alt=""/>:<span className={'app-logo is-mono app-logo-'+kind}>{row.service.slice(0,2).toUpperCase()}</span>}</span>}
export function Share({row}){return <span className="au-share" style={{'--app':row.color}}><span style={{width:Math.min(100,row.share)+'%'}}/></span>}
export function Ring({rows,total,onPick,label,orbit=true}){
 const radius=85,circ=2*Math.PI*radius;let cursor=0;
 const arcs=rows.filter(r=>r.total_bytes>0).map(r=>{const fraction=Math.min(Math.max(0,1-cursor),r.total_bytes/Math.max(1,total));const start=cursor;cursor+=fraction;return {r,start,fraction}});
 return <div className="au-ring-wrap"><svg className="au-ring" viewBox="0 0 200 200" aria-label="Traffic share"><circle className="au-ring-track" cx="100" cy="100" r={radius}/>{arcs.map(({r,start,fraction})=><circle key={r.service} className="au-ring-arc" cx="100" cy="100" r={radius} stroke={r.color} strokeDasharray={Math.max(0,circ*fraction-2)+' '+circ} strokeDashoffset={-circ*start}/>)}</svg><div className="au-ring-centre"><div className="au-ring-value">{bytes(total)}</div><div className="au-ring-label">{label}</div></div><div className="au-orbit">{orbit&&arcs.filter(a=>a.fraction>=.04).slice(0,6).map(({r,start,fraction})=>{const a=(start+fraction/2)*Math.PI*2-Math.PI/2;return <button key={r.service} className="au-orbit-item" title={r.service} style={{left:(50+42.5*Math.cos(a))+'%',top:(50+42.5*Math.sin(a))+'%'}} onClick={()=>onPick(r)}><Badge row={r} kind="md"/></button>})}</div></div>
}
