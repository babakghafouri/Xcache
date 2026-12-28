import React,{useEffect,useState} from 'react';
import {get} from './api';
import {num,size} from './format';

export function Assistant(){
  const [period,setPeriod]=useState('1h'),[question,setQuestion]=useState(''),[data,setData]=useState(null);
  const [consent,setConsent]=useState(false),[busy,setBusy]=useState(false),[err,setErr]=useState(''),[answer,setAnswer]=useState('');
  useEffect(()=>{const c=new AbortController();setData(null);setAnswer('');setConsent(false);setErr('');
    get('assistant/context',{period},c.signal).then(setData).catch(e=>{if(e.name!=='AbortError')setErr(e.message)});
    return()=>c.abort();
  },[period]);
  async function submit(e){e.preventDefault();if(!consent||!data?.configured||busy)return;setBusy(true);setErr('');setAnswer('');setConsent(false);
    try{const r=await fetch('/api/assistant/ask',{method:'POST',credentials:'same-origin',cache:'no-store',
      headers:{'Content-Type':'application/json','X-XCache-AI':'1'},body:JSON.stringify({question,period,consent:true})});
      const v=await r.json();if(!r.ok)throw Error(typeof v.detail==='string'?v.detail:'Request failed');setAnswer(v.answer);
    }catch(e){setErr(e.message)}finally{setBusy(false)}
  }
  const h=data?.context?.http;
  return <section className="md-card">
    <header className="md-card-header"><div className="md-heading"><h2 className="card-title">XCache AI Assistant</h2><p className="muted">Read-only analysis of real HTTP traffic and system counters.</p></div></header>
    <div className="md-card-body">
      <label>Time range <select value={period} disabled={busy} onChange={e=>setPeriod(e.target.value)}><option value="15m">15 minutes</option><option value="1h">Last hour</option><option value="24h">Last 24 hours</option></select></label>
      {h&&<div className="live-counts"><span className="md-pill">HIT {size(h.hit_bytes)}</span><span className="md-pill">MISS+ {size(h.miss_bytes)}</span><span className="md-pill">Requests {num(h.requests)}</span><span className="md-pill">HTTP 5xx {num(h.errors_5xx)}</span></div>}
      {data&&<details><summary>Preview the aggregate context sent to OpenAI</summary><pre style={{whiteSpace:'pre-wrap',overflowWrap:'anywhere'}}>{JSON.stringify(data.context,null,2)}</pre></details>}
      {!data&& !err&&<p role="status">Reading statistics…</p>}
      {data&&!data.configured&&<p className="dash-note">Local statistics are available. AI is disabled until an administrator configures XCACHE_OPENAI_API_KEY on the server. No data has been sent to an AI provider.</p>}
      <form onSubmit={submit}>
        <label htmlFor="assistant-question">Ask about this cache</label>
        <textarea id="assistant-question" value={question} onChange={e=>setQuestion(e.target.value)} maxLength={500} rows={4} disabled={busy} placeholder="Why is the HIT rate low? Which service has most HTTP errors?" style={{width:'100%',resize:'vertical'}}/>
        <p className="muted">Only aggregate service counts, bytes, errors and resource metrics are shared. Do not enter subscriber IPs, URLs, email addresses or API keys. Your OpenAI account is billed per request.</p>
        <label><input type="checkbox" checked={consent} disabled={!data?.configured||busy} onChange={e=>setConsent(e.target.checked)}/> Send this question and the aggregate context to OpenAI</label>
        <div><button type="submit" disabled={!data?.configured||!consent||!question.trim()||busy}>{busy?'Analyzing…':'Ask assistant'}</button></div>
      </form>
      {err&&<p role="alert" className="error">{err}</p>}
      {answer&&<article aria-live="polite" style={{whiteSpace:'pre-wrap',overflowWrap:'anywhere'}}>{answer}</article>}
    </div>
  </section>;
}
