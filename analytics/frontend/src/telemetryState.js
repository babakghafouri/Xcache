export function appendTelemetry(previous,incoming){
 const old=previous.data||{},point=incoming?.point;
 // Device/route changes and sampler resets must not mix separate histories.
 const changed=['scope','interface','device','selection_epoch'].some(key=>
  Object.hasOwn(incoming||{},key)&&incoming[key]!==old[key]);
 const oldPoints=changed||incoming?.available===false||(Object.hasOwn(incoming||{},'point')&&!point)?[]:(old.points||[]);
 const pointTime=point?.ts??point?.timestamp,lastTime=oldPoints.length?(oldPoints.at(-1).ts??oldPoints.at(-1).timestamp):null;
 const points=incoming?.available===false?[]:point&&pointTime!==lastTime?[...oldPoints,point].slice(-120):oldPoints;
 const data={...old,...incoming,points};
 if(incoming?.available===false||(!point&&changed))data.current=null;
 else if(point&&!incoming.current)data.current=point;
 // A zero-point delta after reset cannot retain an old current sample.
 else if(Object.hasOwn(incoming||{},'point')&&!point)data.current=null;
 return {data,error:incoming?.error||'',loading:false};
}
