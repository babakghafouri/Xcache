import React from 'react';
import {Feedback,Table,useData} from './ui';
import {Metric} from './Shell';
import {date,num,pct,rate,size} from './format';

function ReportDate({value}) {
  return value ? date(value) : '—';
}

export function Reports({refresh=0}) {
  const params={period:'30d'};
  const summary=useData('kpi',params,refresh,true,0);
  const services=useData('services',params,refresh,true,0);
  const networks=useData('users',{...params,group:'subnet',limit:10},refresh,true,0);
  const k=summary.data||{};
  const serviceRows=services.data||[];
  const networkRows=networks.data?.items||[];

  function printReport() {
    const previous=document.title;
    document.title='XCache-30-Day-Network-Report';
    window.print();
    window.setTimeout(()=>{document.title=previous},1000);
  }

  return <section className="md-card xcc-report">
    <header className="md-card-header report-actions">
      <div className="md-heading">
        <h2 className="card-title">Bandwidth Reports · 30-day</h2>
        <span className="md-range-note">XCache operations · last 30 days</span>
      </div>
      <button type="button" className="report-print-button" onClick={printReport}>Print / Save PDF</button>
    </header>
    <div className="md-card-body">
      <div className="report-cover">
        <div>
          <span className="xcc-eyebrow">XCACHE / OPERATIONS REPORT</span>
          <h1>Network cache performance</h1>
          <p>Rolling 30-day summary based on recorded XCache HTTP access logs.</p>
        </div>
        <div className="report-window">
          <small>REPORT WINDOW</small>
          <strong><ReportDate value={k.start}/></strong>
          <span>to</span>
          <strong><ReportDate value={k.end}/></strong>
        </div>
      </div>

      <Feedback state={summary}>
        <div className="tool-cards report-metrics">
          <Metric label="Served from cache" value={size(k.hit_bytes)}>HTTP responses recorded as HIT</Metric>
          <Metric label="Upstream / MISS+" value={size(k.miss_bytes)}>MISS, BYPASS and EXPIRED responses</Metric>
          <Metric label="Byte HIT ratio" value={pct(k.byte_hit_ratio)}>Share of logged response bytes</Metric>
          <Metric label="Total HTTP requests" value={num(k.requests)}>Completed requests in this period</Metric>
          <Metric label="Unique client IPs" value={num(k.unique_ips)}>Observed source addresses</Metric>
          <Metric label="Peak observed delivery" value={rate(k.peak_bps)}>Largest completed time bucket</Metric>
        </div>
      </Feedback>

      <section className="report-section">
        <div className="report-section-title">
          <h3>Service performance</h3>
          <span>Top services by delivered bytes</span>
        </div>
        <Feedback state={services}>
          <Table headers={['Service','Requests','HIT bytes','MISS+ bytes','Byte HIT','Unique clients']}
            rows={serviceRows.slice(0,20).map(row=>[
              row.service||'Unknown',
              num(row.requests),
              size(row.hit_bytes),
              size(row.miss_bytes),
              pct(row.byte_hit_ratio),
              num(row.unique_ips),
            ])}/>
        </Feedback>
      </section>

      <section className="report-section">
        <div className="report-section-title">
          <h3>Top subscriber networks</h3>
          <span>Grouped from observed client subnets</span>
        </div>
        <Feedback state={networks}>
          <Table headers={['Network','Requests','Delivered','Byte HIT','Client IPs','Last seen']}
            rows={networkRows.map(row=>[
              row.user_key,
              num(row.requests),
              size(row.total_bytes),
              pct(row.byte_hit_ratio),
              num(row.unique_ips),
              date(row.last_seen),
            ])}/>
        </Feedback>
      </section>

      <section className="report-notes">
        <h3>How to read this report</h3>
        <p>“Served from cache” is the response-byte total explicitly marked HIT in the access log. It is a useful measure of cache delivery, not a monetary saving calculation. No transit price or cost per GB is assumed.</p>
        <p>MISS+ groups MISS, BYPASS and EXPIRED responses. The report covers completed HTTP requests recorded by this collector; HTTPS passthrough, unlogged traffic, in-progress downloads and traffic outside the configured log source are not included.</p>
        <p>Times are shown in the browser's local timezone. The source data is stored in UTC. This report is generated from the selected XCache analytics database and does not change cache files, DNS, routers or XCache settings.</p>
      </section>
      <footer className="report-footer">
        <span>XCache Analytics</span>
        <span>Generated {date(new Date().toISOString())}</span>
      </footer>
    </div>
  </section>;
}
