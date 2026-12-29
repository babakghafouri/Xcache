import React,{useMemo,useState} from 'react';
import {num,size} from './format';
import {useData} from './ui';
import {iranProvincePaths,iranProvinceLabels,iranViewBox} from './IranProvincePaths';
import {summarizeIran,intensity} from './iranGeography';
import './iran-geography.css';

const numeric = v=>num(v??0);
const bytes = v=>size(v??0);
const display=(g,metric)=>metric==='unique_ips'?numeric(g.unique_ips)+' IPs':bytes(g.total_bytes);

function SplitMetric({label,data}){
 return <div className="iran-geo-metric"><small>{label}</small><strong>{bytes(data.total_bytes)}</strong><span>{numeric(data.unique_ips)} unique IPs</span></div>;
}

export function IranGeography({rows,selected,onSelect}){
 const [metric,setMetric]=useState('total_bytes');
 const sourceState=useData('network-intelligence/sources',{});
 const sourceNames=Object.values(sourceState.data?.sources||{}).map(s=>s.name).filter(Boolean);
 const {entries,totals,limited}=useMemo(()=>summarizeIran(rows),[rows]);
 const ranked=useMemo(()=>entries.filter(p=>p.unique_ips>0||p.total_bytes>0).sort((a,b)=>b[metric]-a[metric]||b.total_bytes-a.total_bytes||a.name.localeCompare(b.name)),[entries,metric]);
 const peak=Math.max(0,...ranked.map(p=>p[metric]));
 const active=entries.find(p=>p.id===selected);
 // Draw a few static province labels; ranking and tooltips expose all regions without overlap.
 const labels=[];for(const p of active?[active,...ranked.filter(p=>p.id!==active.id)]:ranked){
  const [x,y]=iranProvinceLabels[p.id];if(labels.length<5&&!labels.some(q=>Math.hypot(x-q.x,y-q.y)<115)){labels.push({p,x,y})}
 }
 function select(id){onSelect(id===selected?'':id)}
 function label(p){return p.name+' · '+display(p,metric)}
 const hasMapped=ranked.length>0;
 return <section className="iran-geo" aria-label="Iran traffic by province">
  <header className="iran-geo-header"><div><h3>Iran · traffic by province</h3><p>Approximate local GeoIP regions · observed XCache traffic only</p></div>
   <div className="iran-geo-toggle" role="group" aria-label="Map metric"><button type="button" aria-pressed={metric==='total_bytes'} onClick={()=>setMetric('total_bytes')}>Traffic</button><button type="button" aria-pressed={metric==='unique_ips'} onClick={()=>setMetric('unique_ips')}>Unique IPs</button></div>
  </header>
  <div className="iran-geo-metrics">
   <SplitMetric label="Iran · assigned provinces" data={totals.mapped}/>
   <SplitMetric label="Iran · unknown / unmatched province" data={totals.unknownProvince}/>
   <SplitMetric label="Unknown country" data={totals.unknownCountry}/>
   <SplitMetric label="Other countries" data={totals.otherCountries}/>
   <SplitMetric label="Local / non-public or unclassified" data={totals.nonPublic}/>
  </div>
  <div className="iran-geo-grid">
   <div className="iran-geo-map">
    <svg viewBox={iranViewBox} role="group" aria-label="Iran province traffic map">
     {entries.map(p=><path key={p.id} data-province={p.name} d={iranProvincePaths[p.id]} className={'iran-geo-shape heat-'+intensity(p[metric],peak)+(p.id===selected?' is-selected':'')} role="button" tabIndex={0} aria-pressed={p.id===selected} aria-label={label(p)} onClick={()=>select(p.id)} onKeyDown={e=>{if(e.key==='Enter'||e.key===' '){e.preventDefault();select(p.id);}}}><title>{p.name+' · '+p.fa+' · '+bytes(p.total_bytes)+' · '+numeric(p.unique_ips)+' unique IPs'}</title></path>)}
     <g className="iran-geo-labels" aria-hidden="true">{labels.map(({p,x,y})=><text key={p.id} x={x} y={y}>{p.name}</text>)}</g>
    </svg>
    <div className="iran-geo-legend"><span>Relative intensity · {metric==='unique_ips'?'Unique IPs':'Traffic'}</span><span className="iran-geo-swatches">{[0,1,2,3,4,5].map(level=><i key={level} className={'heat-'+level} />)}</span><span>0 → {peak?display({total_bytes:peak,unique_ips:peak},metric):'No observations'}</span></div>
    <p className="iran-geo-footnote">Boundary illustration: <a href="https://www.naturalearthdata.com/" target="_blank" rel="noreferrer">Natural Earth</a> · projected SVG by Hamid Yarali (<a href="/iran-map-NOTICE.txt" target="_blank" rel="noreferrer">MIT notice</a>). Select a province to filter observed cities and the table below.</p>
   </div>
   <aside className="iran-geo-list">
    <div className="iran-geo-list-head"><h4>Observed provinces</h4>{selected&&<button type="button" onClick={()=>onSelect('')}>Clear province</button>}</div>
    {!hasMapped?<p className="dash-note" role="status">No explicit Iranian province was reported by the local GeoIP database in this range. Unassigned traffic is shown above.</p>:<div className="iran-geo-ranking" aria-label="Province ranking">
     {ranked.map(p=><button type="button" key={p.id} className="iran-geo-rank" aria-pressed={p.id===selected} onClick={()=>select(p.id)} title={p.name}>
      <div className="iran-geo-rank-main"><span>{p.name} <small lang="fa" dir="rtl">{p.fa}</small></span><strong>{display(p,metric)}</strong></div>
      <span className="iran-geo-bar"><i style={{width:(peak?100*p[metric]/peak:0)+'%'}}/></span>
      <span className="iran-geo-rank-meta">{bytes(p.total_bytes)} · {numeric(p.unique_ips)} IPs</span>
     </button>)}
    </div>}
    {active&&<section className="iran-geo-cities" aria-label={'Observed cities in '+active.name}>
     <h4>Observed cities · {active.name}</h4>
     {active.cities.length?<div className="iran-geo-city-list">{active.cities.map(city=><div key={city.name}><span>{city.name}</span><strong>{bytes(city.total_bytes)}</strong><small>{numeric(city.unique_ips)} IPs</small></div>)}</div>:<p className="dash-note">No observed city in this province in the selected range.</p>}
    </section>}
   </aside>
  </div>
  <p className="iran-geo-footnote" role="note">GeoIP locations are approximate and may reflect a network gateway rather than a subscriber's location. Cities are listed from the local data, not plotted as precise pins. ASN/ISP registration does not determine a province or city. Unknown region names are never guessed. {limited?'Coverage is limited to the top 15,000 observed IPs by volume.':'Counts refer to observed IP addresses, not people.'}</p>
  <p className="iran-geo-footnote">Local source status: {sourceState.error?'unavailable':sourceState.loading?'reading…':sourceNames.join(' / ')||'No local database reported'} · <a href="https://db-ip.com/" target="_blank" rel="noreferrer">IP geolocation by DB-IP</a></p>
 </section>;
}
