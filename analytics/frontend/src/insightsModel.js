// Read-only interpretations of existing HTTP and host telemetry. No inferred ISP totals.
export const finite=(v)=>typeof v==='number'&&Number.isFinite(v)&&v>=0;
export const percent=v=>finite(v)&&v<=100?v:null;
export const stamp=p=>Date.parse(p?.ts??p?.timestamp??'');
export const MAX_SAMPLE_AGE_MS=10000;
export const SUSTAIN_MS=10000;
export const MAX_GAP_MS=2500;

export function trafficTotals(row){
 if(!row||!finite(row.total_bytes))return null;
 const total=row.total_bytes,hit=row.hit_bytes,miss=row.miss_bytes,other=row.other_bytes;
 // Avoid silently turning missing/invalid or inconsistent counters into zeros.
 const consistent=[hit,miss,other].every(finite)&&Math.abs(hit+miss+other-total)<=Math.max(Number.EPSILON,total*Number.EPSILON*4);
 return {total,hit:consistent?hit:null,miss:consistent?miss:null,other:consistent?other:null,
  hitShare:consistent&&total>0?100*hit/total:null,requests:finite(row.requests)?row.requests:null};
}
export function deliveredSavings(row){
 const counts=trafficTotals(row);
 if(!counts)return null;
 const start=Date.parse(row.start),end=Date.parse(row.end),seconds=(end-start)/1000;
 return {...counts,start,end,duration:finite(seconds)&&seconds>0?seconds:null,
  averageHitBps:counts.hit!==null&&finite(seconds)&&seconds>0?counts.hit*8/seconds:null};
}
export function trafficNodes(rows,nameKey,maxNodes=12){
 if(!Array.isArray(rows))return [];
 return rows.map(row=>{
  const totals=trafficTotals(row);
  return totals&&typeof row[nameKey]==='string'?{...totals,name:row[nameKey]||'Unknown',rawName:row[nameKey]}:null;
 }).filter(Boolean).sort((a,b)=>b.total-a.total||a.name.localeCompare(b.name)).slice(0,maxNodes);
}
export function freshPoint(state,now=Date.now(),auto=true){
 if(!auto||state?.error||state?.loading||state?.data?.available!==true)return null;
 if(!['connected','polling'].includes(state.connection))return null;
 const data=state.data;
 const p=data.current??data.points?.at(-1);
 const age=now-stamp(p);
 return Number.isFinite(age)&&age>=-5000&&age<=MAX_SAMPLE_AGE_MS?p:null;
}
export function pressure(state,key,warn,now=Date.now(),auto=true){
 const p=freshPoint(state,now,auto);
 const value=percent(p?.[key]);
 if(value===null)return {label:auto?'Unknown':'Paused',tone:'neutral',value:null};
 if(value<warn)return {label:'Below threshold',tone:'running',value};
 const points=state.data.points||[];
 // Only points contiguous with the current observation, at least ten elapsed
 // seconds above threshold; gaps/reset/missing values break the candidate run.
 let since=stamp(p),previous=since;
 for(let i=points.length-1;i>=0;i--){
  const q=points[i],t=stamp(q);
  if(!Number.isFinite(t)||t>previous||previous-t>MAX_GAP_MS||percent(q[key])===null||q[key]<warn)break;
  since=t;previous=t;
 }
 return stamp(p)-since>=SUSTAIN_MS
  ?{label:'Sustained pressure',tone:'transition',value}
  :{label:'High sample · observing',tone:'active',value};
}
export function observedRates(state,fields,now=Date.now(),auto=true){
 const p=freshPoint(state,now,auto);
 const values=fields.map(k=>finite(p?.[k])?p[k]:null);
 if(values.some(v=>v===null))return {label:auto?'Unknown':'Paused',tone:'neutral',values};
 return {label:values.every(v=>v===0)?'No measured load':'Rates observed',tone:values.every(v=>v===0)?'neutral':'active',values};
}
export function capacityStatus(state){
 const value=state?.data?.available===true&&!state.error&&!state.loading?percent(state.data.used_pct):null;
 if(value===null)return {label:'Unknown',tone:'neutral',value};
 return value>=95?{label:'Low free space',tone:'danger',value}:value>=85?{label:'Space pressure',tone:'transition',value}:{label:'Below threshold',tone:'running',value};
}
