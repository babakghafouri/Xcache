import React,{lazy,Suspense,useEffect,useState,useMemo} from 'react';
import {createRoot} from 'react-dom/client';
import '@fontsource/vazirmatn/400.css';
import '@fontsource/vazirmatn/600.css';
import '@fontsource/vazirmatn/700.css';
import '@fontsource/jetbrains-mono/600.css';
import '@fontsource/oxanium/400.css';
import '@fontsource/oxanium/600.css';
import '@fontsource/oxanium/700.css';
import '@fontsource/orbitron/700.css';
import './style.css';
import './mikrodash.css';
import './dashboard.css';
import './control-center.css';
import {Topbar} from './Shell';
import {pageFromHash,pageHash,pageMeta,hasTimeRange,needsServiceSummary} from './navigation.js';
import {Input,useData} from './ui';
import {TelemetryProvider} from './Telemetry';
import {useProductRelease,ProductReleaseNotice} from './ProductRelease';
const LiveInsights=lazy(()=>import('./LiveInsights').then(m=>({default:m.LiveInsights})));
const AppsUsage=lazy(()=>import('./AppsUsage').then(m=>({default:m.AppsUsage})));
const AsnUsage=lazy(()=>import('./AsnUsage').then(m=>({default:m.AsnUsage})));
const GamingCDN=lazy(()=>import('./GamingCDN').then(m=>({default:m.GamingCDN})));
const Dashboard=lazy(()=>import('./Overview').then(m=>({default:m.Dashboard})));
const Geography=lazy(()=>import('./Overview').then(m=>({default:m.Geography})));
const Users=lazy(()=>import('./Users').then(m=>({default:m.Users})));
const Live=lazy(()=>import('./Live').then(m=>({default:m.Live})));
const Collector=lazy(()=>import('./Collector').then(m=>({default:m.Collector})));
const Settings=lazy(()=>import('./Settings').then(m=>({default:m.Settings})));
const Assistant=lazy(()=>import('./Assistant').then(m=>({default:m.Assistant})));

const ApplianceOperations=lazy(()=>import('./ApplianceOperations').then(m=>({default:m.ApplianceOperations})));
const UpdateCenter=lazy(()=>import('./UpdateCenter').then(m=>({default:m.UpdateCenter})));
const Information=lazy(()=>import('./Information').then(m=>({default:m.Information})));
const ControlCenter=lazy(()=>import('./ControlCenter').then(m=>({default:m.ControlCenter})));
const periods=[['15m','15 minutes'],['1h','Last hour'],['24h','24 hours'],['7d','7 days'],['30d','30 days'],['custom','Custom']];
const localInput=d=>new Date(d.getTime()-d.getTimezoneOffset()*60000).toISOString().slice(0,16);
function App(){
 const release=useProductRelease();
 const [period,setPeriod]=useState('1h'),[start,setStart]=useState(localInput(new Date(Date.now()-86400000))),[end,setEnd]=useState(localInput(new Date())),[custom,setCustom]=useState(null),[refresh,setRefresh]=useState(0),[tab,setTab]=useState(()=>pageFromHash(window.location.hash)),[theme,setTheme]=useState(()=>localStorage.getItem('xcache-theme')==='dark'?'dark':'light'),[auto,setAuto]=useState(true),[rangeError,setRangeError]=useState('');
 useEffect(()=>{document.documentElement.dataset.theme=theme;localStorage.setItem('xcache-theme',theme)},[theme]);
 useEffect(()=>{document.documentElement.lang='en';document.documentElement.dir='ltr';document.title='XCacheDash | '+pageMeta(tab)[1]},[tab]);
 useEffect(()=>{const sync=()=>setTab(pageFromHash(window.location.hash));window.addEventListener('hashchange',sync);return()=>window.removeEventListener('hashchange',sync)},[]);
 function navigate(id){
  const hash=pageHash(id);if(!hash)return;
  if(window.location.hash!==hash)window.location.hash=hash;
  setTab(id);
 }
 const params=useMemo(()=>period==='custom'?(custom||{period:'24h'}):{period},[period,custom]);
 const live=auto&&period!=='custom',poll=live?(['15m','1h'].includes(period)?5000:15000):0;
 const k=useData('kpi',params,refresh,['overview','apps','users'].includes(tab),poll),s=useData('services',params,refresh,needsServiceSummary(tab),poll),g=useData('geography',params,refresh,['geo','overview','asn'].includes(tab),poll),u=useData('users',{...params,limit:5},refresh,tab==='overview',poll);
 const names=(s.data||[]).map(r=>r.service);
 function changePeriod(v){setPeriod(v);if(v==='custom'&&!custom)setCustom({period:'custom',start:new Date(start).toISOString(),end:new Date(end).toISOString()})}
 function apply(e){e.preventDefault();const a=new Date(start),b=new Date(end);if(!Number.isFinite(+a)||!Number.isFinite(+b)||b<=a||b-a>90*86400000||+b>Date.now()+300000){setRangeError('Choose a valid range of at most 90 days, not in the future.');return}setRangeError('');setCustom({period:'custom',start:a.toISOString(),end:b.toISOString()})}
 return <div className="md-shell" dir="ltr"><Topbar tab={tab} onNavigate={navigate} theme={theme} toggleTheme={()=>setTheme(x=>x==='light'?'dark':'light')} onRefresh={()=>setRefresh(x=>x+1)} auto={auto} setAuto={setAuto} error={s.error} sourceReady={s.data!=null&&!s.loading} sourceObserved={needsServiceSummary(tab)}/>
 <main className="md-main md-workspace">{tab!=='updates'&&<ProductReleaseNotice release={release} onNavigate={navigate}/>} {hasTimeRange(tab)&&<section className="md-card md-range"><div className="md-card-header"><div className="md-heading"><h1 className="card-title">{pageMeta(tab)[1]}</h1><div className="md-tabs" role="group" aria-label="Dashboard time range">{periods.map(([v,label])=><button key={v} className={period===v?'selected':''} aria-pressed={period===v} onClick={()=>changePeriod(v)}>{label}</button>)}</div></div><span className="md-range-note">HTTP analytics · UTC storage</span></div>{period==='custom'&&<form className="filters md-card-body" onSubmit={apply}><Input label="From (local)" type="datetime-local" value={start} onChange={setStart}/><Input label="To (local)" type="datetime-local" value={end} onChange={setEnd}/><button type="submit">Apply range</button>{rangeError&&<span className="error">{rangeError}</span>}</form>}</section>}
 <Suspense fallback={<p className="md-card md-page-loading" role="status">Loading page…</p>}>
 {tab==='overview'&&<TelemetryProvider enabled={auto} refresh={refresh} scope="primary-network"><Dashboard kpi={k} services={s} geo={g} users={u} params={params} live={live} auto={auto} poll={poll} refresh={refresh} onNavigate={navigate}/></TelemetryProvider>}
 {tab==='insights'&&<TelemetryProvider enabled={auto} refresh={refresh} scope="appliance"><LiveInsights key={JSON.stringify(params)} params={params} refresh={refresh} poll={poll} auto={auto} onNavigate={navigate}/></TelemetryProvider>}
 {tab==='apps'&&<AppsUsage period={period} params={params} refresh={refresh} poll={poll} state={s} kpi={k} onNavigate={navigate}/>}
 {tab==='asn'&&<AsnUsage period={period} state={g} auto={auto} poll={poll} onNavigate={navigate}/>}
 {tab==='cdns'&&<GamingCDN params={params} refresh={refresh} poll={poll} onNavigate={navigate}/>}
 {tab==='users'&&<Users params={params} refresh={refresh} poll={poll} services={names} kpi={k}/>}
 {tab==='geo'&&<Geography state={g}/>}
 {tab==='live'&&<Live services={names}/>}
 {tab==='collector'&&<Collector refresh={refresh} poll={auto?5000:0}/>}
 {tab==='control'&&<ControlCenter/>}
 {tab==='settings'&&<Settings onNavigate={navigate}/>}
 {tab==='operations'&&<ApplianceOperations/>}
 {tab==='updates'&&<UpdateCenter release={release}/>}
 {tab==='information'&&<Information/>}
 {tab==='assistant'&&<Assistant/>}
 </Suspense>
 <footer className="md-foot">HTTP response bytes and completion-time rates; not physical link utilization or HTTPS passthrough. <span lang="fa" dir="rtl">آمار بر اساس پاسخ‌های ثبت‌شده در لاگ کش است.</span> <a className="geo-attribution" href="https://db-ip.com/db/lite.php" target="_blank" rel="noopener noreferrer">IP geolocation by DB-IP Lite</a></footer></main></div>
}
createRoot(document.getElementById('root')).render(<App/>);
