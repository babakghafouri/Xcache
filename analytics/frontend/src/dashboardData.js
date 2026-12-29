// Pure dashboard catalog and aggregation helpers, shared by UI and tests.
export const layoutSpecs=[
 ['summary','XCC overview metrics',12],['network','Network traffic',12],['traffic','Cache traffic',10],['delivery','Delivery rate',2],
 ['storage','Storage I/O',8],['capacity','Disk capacity',4],['collector','Collector pipeline',4],
 ['alerts','Active alerts',4],
 ['requests','HTTP requests',4],['resources','System resources',4],['countries','Network Intelligence',4],['geo-map','World traffic map',8],['geo-asn','ASN traffic',4,true],
 ['asn','ASN Number',4],['efficiency','Cache efficiency',4],['totals','Delivery totals',4],['apps','Apps Usage',4],
 ['flow','Cache flow',12]
];
export const layoutWidths=[2,4,6,8,10,12];
export const defaultLayout=()=>layoutSpecs.map(([id,,span,hidden=false])=>({id,span,hidden}));
export const layoutLabels=Object.fromEntries(layoutSpecs.map(([id,label])=>[id,label]));
export function normalizeLayout(value){
 const base=defaultLayout(),known=new Map(base.map(x=>[x.id,x])),seen=new Set(),out=[];
 for(const item of Array.isArray(value)?value:[]){
  if(!item||!known.has(item.id)||seen.has(item.id))continue;
  seen.add(item.id);out.push({id:item.id,span:layoutWidths.includes(item.span)?item.span:known.get(item.id).span,hidden:item.hidden===true});
 }
 const missing=base.filter(x=>!seen.has(x.id));
 return seen.has('summary')?[...out,...missing]:[base.find(x=>x.id==='summary'),...out,...missing.filter(x=>x.id!=='summary')];
}
export function restoreCard(layout,id){
 if(!layoutLabels[id]||!layout.some(card=>card.id===id&&card.hidden))return layout;
 return layout.map(card=>card.id===id?{...card,hidden:false}:card);
}

const asnNumber=raw=>{
 const asn=typeof raw==='number'?raw:typeof raw==='string'&&/^\d+$/.test(raw)?Number(raw):0;
 return Number.isInteger(asn)&&asn>0&&asn<=4294967295?asn:0;
};
const finiteMetric=value=>{
 if(typeof value!=='number'&&(typeof value!=='string'||!/^\d+(?:\.\d+)?$/.test(value)))return null;
 const n=Number(value);
 return Number.isFinite(n)&&n>=0?n:null;
};
const asnMetrics=['total_bytes','hit_bytes','miss_bytes','other_bytes','requests'];
export function aggregateAsnUsage(data){
 const rows=Array.isArray(data)?data:[],groups=new Map();
 let groupCount=0;
 for(const row of rows){
  if(!row||typeof row!=='object')continue;
  groupCount++;
  const asn=asnNumber(row.asn),isp=asn&&typeof row.isp==='string'&&row.isp.trim()&&row.isp.trim().toLowerCase()!=='unknown'?row.isp.trim():null;
  const entry=groups.get(asn)||{asn,isp:null,ispBytes:-1,groupCount:0,...Object.fromEntries(asnMetrics.map(k=>[k,0]))};
  entry.groupCount++;
  for(const key of asnMetrics){
   const value=finiteMetric(row[key]);
   // Missing data is not a measured zero. Propagate unavailability.
   entry[key]=entry[key]===null||value===null?null:entry[key]+value;
  }
  const bytes=finiteMetric(row.total_bytes)??0;
  if(isp&&(bytes>entry.ispBytes||(bytes===entry.ispBytes&&isp<entry.isp))){
   entry.isp=isp;entry.ispBytes=bytes;
  }
  groups.set(asn,entry);
 }
 const entries=[...groups.values()].sort((a,b)=>(b.total_bytes??-1)-(a.total_bytes??-1)||a.asn-b.asn)
  .map(({isp,ispBytes,...entry})=>({...entry,provider:entry.asn?(isp||'Unknown organisation'):'Unknown / unmapped'}));
 return {entries,knownCount:entries.filter(e=>e.asn>0).length,groupCount};
}
export function summarizeAsn(data){
 const {entries,knownCount,groupCount}=aggregateAsnUsage(data),unknown=entries.find(x=>x.asn===0);
 return {
  knownCount,
  entries:entries.filter(x=>x.asn>0).map(x=>({asn:x.asn,totalBytes:x.total_bytes??0,isp:x.provider})),
  unknownBytes:unknown?.total_bytes??0,
  unknownGroups:unknown?.groupCount??0,
  groupCount,
 };
}
export function filterAsnUsage(entries,{search='',mapping='all',sortKey='total_bytes',direction=-1}={}){
 const q=search.trim().toLowerCase();
 return entries.filter(row=>{
  if(mapping==='known'&&!row.asn||mapping==='unknown'&&row.asn)return false;
  const label=row.asn?'AS'+row.asn:'Unknown';
  return !q||(label+' '+row.provider).toLowerCase().includes(q);
 }).sort((a,b)=>{
  const left=a[sortKey],right=b[sortKey];
  if(left===null||right===null)return left===right?a.asn-b.asn:left===null?1:-1;
  const order=typeof left==='string'?left.localeCompare(right):left-right;
  return order*direction||a.asn-b.asn;
 });
}
