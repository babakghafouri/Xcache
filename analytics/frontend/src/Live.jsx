import React, { useEffect, useState } from 'react';
import { liveURL } from './api';
import { num, statuses } from './format';
import { Panel, Select, Input } from './ui';
import { Events } from './Users';
function Live({ services }) { const [ip, setIp] = useState(''); const [service, setService] = useState(''); const [status, setStatus] = useState(''); const [applied, setApplied] = useState({}); const [items, setItems] = useState([]); const [connection, setConnection] = useState('در حال اتصال'); const [paused, setPaused] = useState(false); const [received, setReceived] = useState(0); useEffect(() => { if (paused) {
    setConnection('متوقف');
    return;
} let socket, timer, closed = false, delay = 1000; setItems([]); setReceived(0); function open() { setConnection('در حال اتصال'); socket = new WebSocket(liveURL(applied)); socket.onmessage = e => { try {
    const m = JSON.parse(e.data);
    if (m.type === 'ready') {
        delay = 1000;
        setConnection('متصل');
    }
    if (m.type === 'events') {
        setReceived(n => n + m.items.length);
        setItems(old => [...m.items.slice().reverse(), ...old].slice(0, 200));
    }
}
catch {
    setConnection('خطای داده');
} }; socket.onclose = () => { if (!closed) {
    setConnection('قطع؛ تلاش مجدد');
    timer = setTimeout(open, delay);
    delay = Math.min(delay * 2, 15000);
} }; socket.onerror = () => socket.close(); } open(); return () => { closed = true; clearTimeout(timer); socket?.close(); }; }, [JSON.stringify(applied), paused]); return <Panel title="Live logs / فید زنده درخواست‌ها" sub="پس از اتصال؛ ۲۰۰ رکورد آخر در حافظه مرورگر. هنگام قطع ارتباط، تاریخچه را از جدول کاربران ببینید." extra={<span className={`tag ${connection === 'متصل' ? 'hit' : 'other'}`}>{connection}</span>}><form className="filters" onSubmit={e => { e.preventDefault(); setApplied({ ip: ip.trim(), service, status }); }}><Input label="IP یا شبکه" value={ip} onChange={setIp} placeholder="192.168.1.0/24"/><Select label="سرویس" value={service} onChange={setService} options={[['', 'همه'], ...services.map(x => [x, x])]}/><Select label="وضعیت" value={status} onChange={setStatus} options={[['', 'همه'], ...statuses.map(x => [x, x])]}/><button type="submit">اعمال فیلتر</button><button type="button" onClick={() => setPaused(p => !p)}>{paused ? 'ادامه' : 'توقف'}</button><span className="muted">دریافت: {num(received)}</span></form><div className="live-counts">{[['HIT',items.filter(r=>r.cache_status==='HIT').length],['MISS+',items.filter(r=>['MISS','BYPASS','EXPIRED'].includes(r.cache_status)).length],['HTTP 4xx/5xx',items.filter(r=>r.http_status>=400).length],['Buffered',items.length]].map(([label,value])=><span className="md-pill" key={label}>{label} {num(value)}</span>)}<button type="button" onClick={()=>setItems([])}>Clear view</button></div><Events items={items}/></Panel>; }
export { Live };
