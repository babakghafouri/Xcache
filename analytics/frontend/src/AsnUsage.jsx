import React,{useMemo,useRef,useState} from 'react';
import {Metric} from './Shell';
import {palette,Badge,Share,Ring} from './AppVisuals';
import {aggregateAsnUsage,filterAsnUsage} from './dashboardData.js';

const number=new Intl.NumberFormat('en-US',{maximumFractionDigits:1});
const count=value=>value==null?'—':number.format(value);
function bytes(value){
 if(value==null)return '—';
 let i=0,v=value;
 while(v>=1000&&i<5){v/=1000;i++}
 return number.format(v)+' '+['B','KB','MB','GB','TB','PB'][i];
}
const percent=value=>value==null?'—':count(value)+'%';
const sum=(rows,key)=>rows.some(row=>row[key]==null)?null:rows.reduce((n,row)=>n+row[key],0);
const periods={'15m':'15 minutes','1h':'Last hour','24h':'24 hours','7d':'7 days','30d':'30 days',custom:'Custom range'};
const metrics=[['total_bytes','Delivered'],['hit_bytes','HIT'],['miss_bytes','MISS+'],['other_bytes','Other'],['requests','Requests']];
const scopedRatio=(hit,total)=>hit==null||total==null?null:total?100*hit/total:0;

function AsnBadge({row,kind='sm'}){
 return <Badge kind={kind} row={{...row,service:row.asn?row.service:'Unknown'}}/>;
}

export function AsnUsage({period,state,auto,poll,onNavigate}){
 const [mapping,setMapping]=useState('all'),[search,setSearch]=useState(''),[sort,setSort]=useState(['total_bytes',-1]),[picked,setPicked]=useState(null);
 const dialog=useRef(null);
 const {entries,knownCount,groupCount}=useMemo(()=>aggregateAsnUsage(state.data),[state.data]);
 const decorated=useMemo(()=>entries.map(row=>({...row,service:row.asn?'AS'+row.asn:'Unknown ASN',
  category:row.asn?'Autonomous system':'Unmapped',color:row.asn?palette[row.asn%palette.length]:'#9aa8bd',icon:''})),[entries]);
 const filtered=useMemo(()=>filterAsnUsage(decorated,{search,mapping,sortKey:sort[0],direction:sort[1]}),[decorated,search,mapping,sort]);
 const total=sum(filtered,'total_bytes'),hit=sum(filtered,'hit_bytes'),miss=sum(filtered,'miss_bytes'),other=sum(filtered,'other_bytes'),requests=sum(filtered,'requests');
 const listedTotal=sum(decorated,'total_bytes'),unknown=decorated.find(row=>row.asn===0);
 const unknownShare=listedTotal==null||unknown?.total_bytes===null?null:listedTotal?100*(unknown?.total_bytes||0)/listedTotal:0;
 // Shares are scoped to this filtered selection, not all ISP traffic.
 const rows=filtered.map(row=>({...row,share:total&&row.total_bytes!=null?100*row.total_bytes/total:0,
  ratio:scopedRatio(row.hit_bytes,row.total_bytes)}));
 const top=rows.filter(row=>row.asn>0&&row.total_bytes!=null).slice().sort((a,b)=>b.total_bytes-a.total_bytes)[0];
 const current=picked&&(rows.find(row=>row.asn===picked.asn)||picked);
 const pickedStillListed=picked&&rows.some(row=>row.asn===picked.asn);
 const changeSort=key=>setSort(([old,dir])=>[key,old===key?-dir:['asn','provider'].includes(key)?1:-1]);
 const pick=row=>{setPicked(row);dialog.current?.showModal()};
 const close=()=>{dialog.current?.close();setPicked(null)};
 const allCount=rows.filter(row=>row.asn>0).length;
 const headers=[['asn','AS number'],['provider','Provider'],['requests','Requests'],['hit_bytes','HIT'],['miss_bytes','MISS+'],['other_bytes','Other'],['total_bytes','Delivered']];
 return <>
  <div className="md-main apps-page asn-usage"><section className="md-card au-main">
   <header className="md-card-header"><div className="md-heading"><h1 className="card-title">ASN Usage</h1><span className="md-count">{count(knownCount)}</span><span className="md-range-note">{auto&&poll?'Live · '+poll/1000+'s':'Snapshot'}</span></div>
    <div className="md-actions"><div className="au-view" role="group" aria-label="ASN mapping filter">{[['all','All'],['known','Known ASN'],['unknown','Unknown']].map(([key,label])=><button type="button" className={'md-chip '+(mapping===key?'is-on':'')} key={key} aria-pressed={mapping===key} onClick={()=>setMapping(key)}>{label}</button>)}</div>
    <input className="au-search" type="search" value={search} onChange={e=>setSearch(e.target.value)} placeholder="Search ASN or provider" aria-label="Search ASN or provider"/>
    <button type="button" onClick={()=>onNavigate('geo')}>Geography / ASN</button></div>
   </header>
   <div className="md-card-body">
    {state.error&&<p role="alert" className="au-note">{state.error} {state.data?'Showing last successful snapshot.':''}</p>}
    {state.loading&&!state.data&&<p role="status" className="au-empty">Loading ASN traffic…</p>}
    {!state.loading&&state.data&&knownCount===0&&<p className="au-note" role="status">No known ASN in the selected range. Private, CGNAT or unmapped addresses remain Unknown; check local GeoIP ASN data if expected public addresses are missing.</p>}
    <div className="tool-cards au-cards">
     <Metric label="Selected delivery" value={state.data?bytes(total):'—'}><span className="au-tx">HIT {bytes(state.data?hit:null)}</span> <span className="au-rx">MISS+ {bytes(state.data?miss:null)}</span></Metric>
     <Metric label="Known ASN" value={state.data?count(allCount):'—'}>{state.data?count(requests)+' HTTP requests in selection':'Waiting for recorded traffic'}</Metric>
     <Metric label="Top ASN" value={top?<span className="au-top"><AsnBadge row={top}/>{top.service}</span>:'—'}>{top?top.provider+' · '+bytes(top.total_bytes):'No mapped traffic in selection'}</Metric>
     <Metric label="Unknown share" value={state.data?percent(unknownShare):'—'}>{state.data?bytes(unknown?unknown.total_bytes:0)+' of all listed bytes':'Awaiting data'}</Metric>
    </div>
    <div className="au-hero">
     {total!=null&&total>0?<Ring rows={rows} total={total} onPick={pick} label={count(rows.length)+' AS groups · '+(periods[period]||'range')}/>:<div className="asn-ring-empty" role="status">{state.data?'No recorded bytes for this selection.':'ASN traffic data unavailable.'}</div>}
     <div className="au-tiles" aria-label="ASN traffic cards">{rows.slice(0,12).map(row=><button type="button" className="au-tile" key={row.asn} style={{'--app':row.color}} onClick={()=>pick(row)}>
      <div className="au-tile-head"><AsnBadge row={row} kind="lg"/><div className="au-tile-id"><span className="au-tile-name">{row.service}</span><span className="md-pill">{row.category}</span></div></div>
      <div className="au-tile-who asn-provider" title={row.provider}>{row.provider}</div>
      <div className="au-tile-rate">{bytes(row.total_bytes)}</div>
      <div className="au-tile-sub"><span className="au-tx">HIT {bytes(row.hit_bytes)}</span> <span className="au-rx">MISS+ {bytes(row.miss_bytes)}</span></div>
      <div className="au-tile-who">Byte HIT {percent(row.ratio)} · {count(row.requests)} requests</div>
      <Share row={row}/>
     </button>)}{!rows.length&&<p className="au-empty">No matching ASN traffic.</p>}</div>
    </div>
    <div className="md-table-wrap"><table className="md-table"><thead><tr>{headers.map(([key,label])=><th key={key} scope="col" aria-sort={sort[0]===key?(sort[1]===1?'ascending':'descending'):'none'}><button type="button" onClick={()=>changeSort(key)}>{label}{sort[0]===key?(sort[1]===1?' ↑':' ↓'):''}</button></th>)}<th scope="col">Byte HIT</th><th scope="col">Share</th></tr></thead>
     <tbody>{rows.map(row=><tr key={row.asn}><td><button className="md-row-link" type="button" onClick={()=>pick(row)}><AsnBadge row={row}/>{row.service}</button></td><td>{row.provider}</td><td>{count(row.requests)}</td><td className="au-tx">{bytes(row.hit_bytes)}</td><td className="au-rx">{bytes(row.miss_bytes)}</td><td>{bytes(row.other_bytes)}</td><td>{bytes(row.total_bytes)}</td><td>{percent(row.ratio)}</td><td><span className="au-share-cell"><Share row={row}/>{percent(total==null||row.total_bytes==null?null:row.share)}</span></td></tr>)}
     {!rows.length&&<tr><td colSpan="9" className="au-empty">No traffic in this selection.</td></tr>}</tbody>
    </table></div>
    <p className="au-credit">Numbers and providers come from the selected period's top {count(groupCount)} listed geography/ASN groups (maximum 100), aggregated by AS number; they are not a complete routing-table inventory or all ISP traffic. HTTP HIT/MISS+ are delivered response bytes, not interface traffic. Unknown addresses are not assigned an AS number. Provider means ASN organisation, not necessarily the subscriber's ISP. IP counts are not added across groups to avoid double counting. {other==null?'':('Other response bytes in selection: '+bytes(other)+'.')}</p>
   </div>
  </section></div>
  <dialog ref={dialog} className="md-dialog" onClose={()=>setPicked(null)}>{current&&<><header className="md-card-header"><span className="au-name"><AsnBadge row={current}/>{current.service}</span><button type="button" onClick={close} aria-label="Close ASN details">×</button></header><div className="md-card-body"><h3>{current.provider}</h3>{!pickedStillListed&&<p className="dash-note">Last selected snapshot; this ASN is no longer in the current selection.</p>}<div className="tool-cards">{metrics.map(([key,label])=><Metric key={key} label={label} value={key==='requests'?count(current[key]):bytes(current[key])}/>)}</div><p>Byte HIT {percent(current.ratio)} · {count(current.groupCount)} listed geography groups</p><button type="button" onClick={()=>{close();onNavigate('geo')}}>Open Geography / ASN</button></div></>}</dialog>
 </>
}
