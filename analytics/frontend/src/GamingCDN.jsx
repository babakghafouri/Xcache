import React from 'react';
import {Feedback,Table,useData} from './ui';
import {Metric} from './Shell';
import {num,size,pct} from './format';

export function GamingCDN({params,refresh,poll,onNavigate}) {
  const state=useData('cdns',params,refresh,true,poll);
  const rows=state.data||[];
  const totals=rows.reduce((sum,row)=>({
    bytes:sum.bytes+(row.total_bytes||0),
    hit:sum.hit+(row.hit_bytes||0),
    miss:sum.miss+(row.miss_bytes||0),
    requests:sum.requests+(row.requests||0),
  }),{bytes:0,hit:0,miss:0,requests:0});
  const providers=new Set(rows.map(row=>row.service).filter(Boolean));
  return <section className="md-card">
    <header className="md-card-header">
      <div className="md-heading">
        <h2 className="card-title">Gaming CDN inventory</h2>
        <span className="md-count">{rows.length} host mappings</span>
      </div>
      <div className="md-actions"><span className="md-range-note">Observed from XCache access logs</span><button type="button" onClick={()=>onNavigate('apps')}>Back to Apps Usage</button></div>
    </header>
    <div className="md-card-body">
      <div className="tool-cards">
        <Metric label="Identified providers" value={num(providers.size)}>Known gaming service groups</Metric>
        <Metric label="Observed CDN hosts" value={num(rows.length)}>Service and host pairs</Metric>
        <Metric label="HTTP requests" value={num(totals.requests)}>Selected time range</Metric>
        <Metric label="Byte HIT ratio" value={pct(totals.bytes?100*totals.hit/totals.bytes:0)}>{size(totals.hit)} HIT bytes</Metric>
      </div>
      <Feedback state={state}>
        <Table headers={['Provider','CDN host','Requests','Total','HIT','MISS+','Byte HIT','Unique clients']}
          rows={rows.map(row=>[
            row.service||'Unknown',
            row.host||'Unknown',
            num(row.requests),
            size(row.total_bytes),
            size(row.hit_bytes),
            size(row.miss_bytes),
            pct(row.byte_hit_ratio),
            num(row.unique_ips),
          ])}/>
        <p className="dash-note">Provider classification uses the collector's cache-ID and hostname rules. This is observed traffic, not a DNS inventory or proof that every listed hostname is currently active.</p>
      </Feedback>
    </div>
  </section>;
}
