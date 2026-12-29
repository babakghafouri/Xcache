// Presentation only: keep backend operation and service identifiers unchanged.
export const operationLabels={
 lancache:'XCache',analytics:'XCache Analytics',clickhouse:'ClickHouse',
 collector:'Collector',backend:'Backend',frontend:'Frontend',
 configuration:'Configuration',host:'Server',dashboard:'Dashboard password',storage:'Cache storage',
};
const hostServices={
 'xcache-autotune.service':{label:'XCache Auto Tuning',description:'Adaptive kernel and network settings'},
 'xcache-lancache.service':{label:'XCache cache service',description:'Cache engine and data lifecycle',target:'lancache'},
 'xcache-analytics.service':{label:'XCache Analytics service',description:'Collector, database and dashboard',target:'analytics'},
};
const containers={
 lancache:{label:'XCache cache engine',description:'Managed by the cache service'},
 'lancache-analytics-clickhouse-1':{label:'ClickHouse',description:'Analytics database',target:'clickhouse'},
 'lancache-analytics-collector-1':{label:'Collector',description:'HTTP access log ingestion',target:'collector'},
 'lancache-analytics-backend-1':{label:'Backend',description:'Analytics API',target:'backend'},
 'lancache-analytics-frontend-1':{label:'Frontend',description:'Web dashboard',target:'frontend'},
};
const stateSpec={
 running:['running','Running','▶'],
 active:['active','Active','●'],
 failed:['danger','Failed','!'],
 inactive:['danger','Stopped (inactive)','■'],
 exited:['danger','Stopped (exited)','■'],
 stopped:['danger','Stopped','■'],
 dead:['danger','Dead','!'],
 activating:['transition','Activating','◷'],
 starting:['transition','Starting','◷'],
 created:['transition','Created','◷'],
 restarting:['transition','Restarting','◷'],
 reloading:['transition','Reloading','◷'],
 deactivating:['transition','Stopping','◷'],
 removing:['transition','Removing','◷'],
 paused:['transition','Paused','Ⅱ'],
 missing:['neutral','Not detected','?'],
 unknown:['neutral','Unknown','?'],
};
export const statusGroups=[
 {tone:'running',label:'Running',icon:'▶'},
 {tone:'active',label:'Active',icon:'●'},
 {tone:'danger',label:'Stopped / failed',icon:'!'},
 {tone:'transition',label:'Transitioning',icon:'◷'},
 {tone:'neutral',label:'Unknown / missing',icon:'?'},
];
export function componentStatus(value){
 const [tone,label,icon]=typeof value==='string'&&Object.hasOwn(stateSpec,value)?stateSpec[value]:stateSpec.unknown;
 return {tone,label,icon};
}
export function operationComponents(snapshot){
 const allowed=new Set(Array.isArray(snapshot?.restart_targets)?snapshot.restart_targets:[]);
 function group(values,definitions,kind){
  return Object.entries(values||{}).map(([id,value])=>{
   const meta=Object.hasOwn(definitions,id)?definitions[id]:{label:'Unrecognised '+kind,description:'Status only'};
   return {id,kind,label:meta.label,description:meta.description,
    target:meta.target&&allowed.has(meta.target)?meta.target:null,status:componentStatus(value)};
  });
 }
 return {
  units:group(snapshot?.units,hostServices,'host service'),
  containers:group(snapshot?.containers,containers,'container'),
 };
}
export function summarizeOperations(components){
 const all=[...components.units,...components.containers];
 return statusGroups.map(group=>({...group,count:all.filter(item=>item.status.tone===group.tone).length}));
}
export function jobStatus(state){
 const states={
  queued:['transition','Queued','◷'],running:['transition','In progress','◷'],
  reboot_requested:['transition','Reboot requested','◷'],shutdown_requested:['transition','Shutdown requested','◷'],succeeded:['running','Succeeded','✓'],
  failed:['danger','Failed','!'],interrupted:['neutral','Interrupted','?'],
 };
 const [tone,label,icon]=typeof state==='string'&&Object.hasOwn(states,state)?states[state]:stateSpec.unknown;
 return {tone,label,icon};
}
