// Pure dashboard catalog and aggregation helpers, shared by UI and tests.
export const layoutSpecs=[
 ['summary','XCC overview metrics',12],['network','Network traffic',12],['traffic','Cache traffic',10],['delivery','Delivery rate',2],
 ['storage','Storage I/O',8],['capacity','Disk capacity',4],['collector','Collector pipeline',4],
 ['alerts','Active alerts',4],
 ['requests','HTTP requests',4],['resources','System resources',4],['countries','Top countries',4],
 ['asn','ASN Number',4],['efficiency','Cache efficiency',4],['totals','Delivery totals',4],['apps','Apps Usage',4],
 ['flow','Cache flow',12]
];
export const layoutWidths=[2,4,6,8,10,12];
export const defaultLayout=()=>layoutSpecs.map(([id,,span])=>({id,span,hidden:false}));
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

export function summarizeAsn(data){
 const rows=Array.isArray(data)?data:[],groups=new Map();
 let unknownBytes=0,unknownGroups=0;
 for(const row of rows){
  if(!row||typeof row!=='object')continue;
  const raw=row.asn,asn=typeof raw==='number'?raw:typeof raw==='string'&&/^\d+$/.test(raw)?Number(raw):0;
  const rawBytes=row.total_bytes,bytes=Number(rawBytes);
  const total=Number.isFinite(bytes)&&bytes>=0?bytes:0;
  if(!Number.isInteger(asn)||asn<1||asn>4294967295){unknownBytes+=total;unknownGroups++;continue}
  const isp=typeof row.isp==='string'&&row.isp.trim()&&row.isp.trim().toLowerCase()!=='unknown'?row.isp.trim():null;
  const entry=groups.get(asn)||{asn,totalBytes:0,isp:null,ispBytes:-1};
  entry.totalBytes+=total;
  if(isp&&(total>entry.ispBytes||(total===entry.ispBytes&&isp<entry.isp))){
   entry.isp=isp;entry.ispBytes=total;
  }
  groups.set(asn,entry);
 }
 const entries=[...groups.values()].sort((a,b)=>b.totalBytes-a.totalBytes||a.asn-b.asn)
  .map(({asn,totalBytes,isp})=>({asn,totalBytes,isp:isp||'Unknown organisation'}));
 return {knownCount:entries.length,entries,unknownBytes,unknownGroups,groupCount:rows.length};
}
