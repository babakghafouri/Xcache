import React,{createContext,useContext,useEffect,useMemo,useState} from 'react';
import {get,telemetryURL} from './api';
const NetworkContext=createContext(null),ResourcesContext=createContext(null),StorageContext=createContext(null);
const empty=()=>({data:null,error:'',loading:true});
function snapshotState(value){return {data:value||null,error:value?.error||'',loading:false};}
function appendState(previous,incoming){
 const old=previous.data||{},point=incoming?.point,oldPoints=old.points||[];
 const pointTime=point?.ts??point?.timestamp,lastTime=oldPoints.length?(oldPoints[oldPoints.length-1].ts??oldPoints[oldPoints.length-1].timestamp):null;
 const points=point&&pointTime!==lastTime?[...oldPoints,point].slice(-120):(incoming?.available===false?[]:oldPoints);
 const data={...old,...incoming,points};if(point&&!incoming.current)data.current=point;
 return {data,error:incoming?.error||'',loading:false};
}
function errorMessage(reason){
 return reason?.message||'Telemetry request failed';
}
export function TelemetryProvider({children,enabled=true,refresh=0}){
 const [network,setNetwork]=useState(empty),[resources,setResources]=useState(empty),[storage,setStorage]=useState(empty);
 const [networkInterface,setNetworkInterface]=useState(''),[storageDevice,setStorageDevice]=useState(''),[connection,setConnection]=useState('connecting'),[connectionError,setConnectionError]=useState('');
 useEffect(()=>{
  if(!enabled){setConnection('paused');return}
  let socket,retryTimer,handshakeTimer,pollTimer,closed=false,delay=1000,inFlight=false,activeController=null,fallbackActive=true;
  const stopPolling=()=>{
   fallbackActive=false;
   if(pollTimer){clearInterval(pollTimer);pollTimer=null;}
   activeController?.abort();activeController=null;
  };
  const pollRest=async()=>{
   if(closed||!fallbackActive||inFlight)return;
   inFlight=true;
   const controller=new AbortController();activeController=controller;
   try{
    const results=await Promise.allSettled([
     get('network',{interface:networkInterface},controller.signal),
     get('resources',{},controller.signal),
     get('storage-io',{device:storageDevice},controller.signal),
    ]);
    if(closed||!fallbackActive)return;
    const setters=[setNetwork,setResources,setStorage],names=['network','resources','storage'];
    let succeeded=0;const failures=[];
    results.forEach((result,index)=>{
     if(result.status==='fulfilled'){
      setters[index](snapshotState(result.value));succeeded++;
     }else if(result.reason?.name!=='AbortError'){
      failures.push(names[index]+': '+errorMessage(result.reason));
      setters[index](previous=>({...previous,loading:false,error:errorMessage(result.reason)}));
     }
    });
    if(succeeded){
     setConnection('polling');
     setConnectionError(failures.length?'Partial REST telemetry: '+failures.join('; '):'WebSocket unavailable; using authenticated REST polling every 2 seconds.');
    }else{
     setConnection('reconnecting');
     setConnectionError(failures.join('; ')||'REST telemetry is unavailable');
    }
   }finally{
    inFlight=false;
    if(activeController===controller)activeController=null;
   }
  };
  const startPolling=()=>{
   fallbackActive=true;
   if(!pollTimer){pollRest();pollTimer=setInterval(pollRest,2000);}
  };
  const connect=()=>{
   if(closed)return;
   try{socket=new WebSocket(telemetryURL({interface:networkInterface,device:storageDevice}));}
   catch(error){
    setConnection('reconnecting');setConnectionError('WebSocket could not start: '+errorMessage(error));
    startPolling();retryTimer=setTimeout(connect,delay);delay=Math.min(delay*2,15000);return;
   }
   const current=socket;
   handshakeTimer=setTimeout(()=>{
    if(!closed&&current===socket&&current.readyState!==WebSocket.CLOSED){
     setConnectionError('WebSocket did not deliver its ready frame within 8 seconds.');
     try{current.close()}catch{}
    }
   },8000);
   current.onmessage=event=>{
    let message;try{message=JSON.parse(event.data)}catch{return}
    if(message.type==='ready'){
     clearTimeout(handshakeTimer);stopPolling();
     setNetwork(snapshotState(message.network));setResources(snapshotState(message.resources));setStorage(snapshotState(message.storage));
     setConnection('connected');setConnectionError('');delay=1000;
    }else if(message.type==='sample'){
     setNetwork(old=>appendState(old,message.network));setResources(old=>appendState(old,message.resources));setStorage(old=>appendState(old,message.storage));
    }
   };
   current.onclose=event=>{
    clearTimeout(handshakeTimer);
    if(!closed){
     const reason=event.reason?': '+event.reason:'';
     setConnection('reconnecting');setConnectionError('WebSocket closed ('+event.code+')'+reason);
     startPolling();retryTimer=setTimeout(connect,delay);delay=Math.min(delay*2,15000);
    }
   };
   current.onerror=()=>{
    setConnectionError('WebSocket transport error; falling back to REST polling.');
    try{current.close()}catch{}
   };
  };
  setConnection('connecting');setConnectionError('');
  setNetwork(s=>({...s,loading:true,error:''}));setResources(s=>({...s,loading:true,error:''}));setStorage(s=>({...s,loading:true,error:''}));
  startPolling();
  connect();
  return ()=>{closed=true;clearTimeout(retryTimer);clearTimeout(handshakeTimer);stopPolling();socket?.close();};
 },[enabled,networkInterface,storageDevice,refresh]);
 const networkValue=useMemo(()=>({...network,interface:networkInterface,setInterface:setNetworkInterface,connection,connectionError}),[network,networkInterface,connection,connectionError]);
 const resourcesValue=useMemo(()=>({...resources,connection,connectionError}),[resources,connection,connectionError]);
 const storageValue=useMemo(()=>({...storage,device:storageDevice,setDevice:setStorageDevice,connection,connectionError}),[storage,storageDevice,connection,connectionError]);
 return <NetworkContext.Provider value={networkValue}><ResourcesContext.Provider value={resourcesValue}><StorageContext.Provider value={storageValue}>{children}</StorageContext.Provider></ResourcesContext.Provider></NetworkContext.Provider>;
}
export const useNetworkTelemetry=()=>useContext(NetworkContext)||empty();
export const useResourcesTelemetry=()=>useContext(ResourcesContext)||empty();
export const useStorageTelemetry=()=>useContext(StorageContext)||empty();
