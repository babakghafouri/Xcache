import React,{useEffect,useState} from 'react';
import {get} from './api';

export function ShutdownControl({disabled,post,onAccepted,onBusy,refreshKey}){
 const [power,setPower]=useState(null),[powerError,setPowerError]=useState(""),[powerBusy,setPowerBusy]=useState(false),[challenge,setChallenge]=useState(null),[typed,setTyped]=useState(""),[recovery,setRecovery]=useState(false),[requested,setRequested]=useState(false);
 useEffect(()=>{
  let stopped=false,request=null;
  async function refresh(){
   if(request)return;
   request=new AbortController();
   try{const data=await get("appliance/power/status",{},request.signal);if(!stopped)setPower(data)}
   catch(e){if(!stopped)setPower(null)}finally{request=null}
  }
  refresh();const timer=setInterval(refresh,5000);
  return()=>{stopped=true;clearInterval(timer);request?.abort()}
 },[refreshKey]);
 async function preparePower(){
  if(disabled||powerBusy)return;
  setPowerBusy(true);onBusy(true);setPowerError("");setTyped("");setRecovery(false);
  try{setChallenge(await post("power/challenge",{}));}catch(e){setPowerError(e.message)}finally{setPowerBusy(false);onBusy(false)}
 }
 async function shutDown(){
  if(disabled||powerBusy||!challenge||!recovery||typed!=="SHUTDOWN")return;
  setPowerBusy(true);onBusy(true);setPowerError("");
  try{const job=await post("power/shutdown",{nonce:challenge.nonce,confirmation:typed,out_of_band:recovery});setRequested(true);setChallenge(null);onAccepted(job);}
  catch(e){setPowerError(e.message+". Check recent operations before retrying.");setChallenge(null)}finally{setPowerBusy(false);onBusy(false)}
 }
 return <section className="ops-action-card ops-tone-danger"><h3>Server shutdown</h3>
    <p>Shutdown stops all services and disconnects the web panel. You must be able to power on through ESXi, iLO or physical console.</p>
    <button className="ops-danger-button" type="button" disabled={disabled||!power?.supported||power?.busy||powerBusy||!!challenge||requested} onClick={preparePower}>Shut down</button>
    {!power?.supported&&<p role="status">Shutdown unavailable: root must opt in and the reviewed startup guard must be ready.</p>}
    {power?.job&&<p>Last power request: {power.job.state}{power.job.power_state?' ('+power.job.power_state+')':''}. This is not proof of actual power loss.</p>}
    {powerError&&<p role="alert">{powerError}</p>}
    {requested&&<p role="status">Shutdown request accepted. Actual power-off cannot be verified in the web panel.</p>}
    {challenge&&<div role="group" aria-label="Confirm shutdown">
      <p>Confirm both steps within 60 seconds.</p>
      <label className="field"><input type="checkbox" checked={recovery} onChange={e=>setRecovery(e.target.checked)}/> I have independent ESXi/iLO/physical power-on access.</label>
      <label className="field">Type SHUTDOWN <input value={typed} onChange={e=>setTyped(e.target.value)} autoComplete="off"/></label>
      <button className="ops-danger-button" type="button" disabled={disabled||powerBusy||!recovery||typed!=='SHUTDOWN'} onClick={shutDown}>Request shutdown</button>
      <button type="button" disabled={powerBusy} onClick={()=>setChallenge(null)}>Cancel</button>
    </div>}</section>;
}
