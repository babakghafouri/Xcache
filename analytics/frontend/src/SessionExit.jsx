import React,{useEffect,useState} from 'react';

export function SessionExit(){
  const [busy,setBusy]=useState(false),[error,setError]=useState('');
  useEffect(()=>{
    let active=true;
    async function check(){
      try{
        const response=await fetch('/auth/session',{cache:'no-store',credentials:'same-origin'});
        if(active&&response.status===401)location.replace('/login');
      }catch{}
    }
    const timer=setInterval(check,60000);
    window.addEventListener('focus',check);
    return()=>{active=false;clearInterval(timer);window.removeEventListener('focus',check)};
  },[]);
  async function signOut(){
    if(busy)return;
    setBusy(true);setError('');
    try{
      const response=await fetch('/auth/logout',{method:'POST',cache:'no-store',credentials:'same-origin'});
      if(response.status!==204)throw Error();
      location.replace('/login');
    }catch{setError('Sign out failed. Retry.');setBusy(false)}
  }
  return <><button className="md-icon md-sign-out" type="button" onClick={signOut} disabled={busy} title="Sign out" aria-label="Sign out"><svg aria-hidden="true" width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round"><path d="M10 4H5v16h5m5-12 4 4-4 4m4-4H9"/></svg><span>{busy?'Signing out…':'Sign out'}</span></button>{error&&<span role="alert" className="error">{error}</span>}</>;
}
