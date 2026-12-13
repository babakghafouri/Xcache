import React from 'react';
import { num, size } from './format';
import { Metric } from './Shell';
import { Panel, Feedback, useData } from './ui';

const replayLabels = {
  disabled: 'غیرفعال',
  not_initialized: 'راه‌اندازی نشده',
  in_progress: 'در حال بازپخش',
  bytes_complete_queue_pending: 'خواندن فایل تمام شده؛ صف در انتظار',
  bytes_complete_queue_drained: 'تکمیل‌شده',
  invalid: 'checkpoint نامعتبر',
};
const statusLabels = {
  healthy: 'سالم',
  warning: 'هشدار',
  stale: 'Heartbeat قدیمی',
  degraded: 'عملکرد تنزل‌یافته',
  unknown: 'نامشخص',
};
function Status({value}) {
  const tone = value === 'healthy' || value === 'bytes_complete_queue_drained' ? 'hit'
    : value === 'warning' || value === 'in_progress' || value === 'bytes_complete_queue_pending' ? 'miss' : 'other';
  return <span className={'tag '+tone}>{statusLabels[value] || replayLabels[value] || value || 'نامشخص'}</span>;
}
function Progress({value}) {
  const pct = Number.isFinite(Number(value)) ? Math.max(0, Math.min(100, Number(value))) : 0;
  return <div className="collector-progress" role="progressbar" aria-label="پیشرفت بازپخش تاریخچه" aria-valuemin={0} aria-valuemax={100} aria-valuenow={pct}>
    <span style={{width:pct+'%'}} />
  </div>;
}
export function Collector({refresh=0,poll=0}) {
  const state = useData('collector', {}, refresh, true, poll);
  const data = state.data || {};
  const replay = data.replay || {};
  const queuePct = data.queue_utilization_pct;
  return <Panel title="سلامت Collector" sub="وضعیت دریافت لاگ، صف پایدار SQLite و بازپخش تاریخچه" extra={<Status value={data.status}/>}>
    <Feedback state={state}>
      <div className="tool-cards collector-metrics">
        <Metric label="وضعیت Collector" value={<Status value={data.status}/>}>بر اساس heartbeat و spool</Metric>
        <Metric label="آخرین heartbeat" value={data.heartbeat_age_seconds == null ? '—' : num(data.heartbeat_age_seconds)+'s'}>حد مجاز: {num(data.heartbeat_max_age_seconds)}s</Metric>
        <Metric label="ردیف‌های صف" value={data.queue_rows == null ? '—' : num(data.queue_rows)}>{data.queue_limit_rows == null ? 'ظرفیت نامشخص' : 'ظرفیت '+num(data.queue_limit_rows)}</Metric>
        <Metric label="مصرف ظرفیت صف" value={queuePct == null ? '—' : num(queuePct)+'%'}>میزان اشغال spool</Metric>
      </div>
      <section className="collector-section">
        <div className="collector-section-head"><div><h3>بازپخش تاریخچه</h3><p>پیشرفت خواندن فایل‌های قبلی و تخلیه صف مشترک</p></div><Status value={replay.state}/></div>
        <Progress value={replay.progress_pct}/>
        <div className="collector-values">
          <div><small>پیشرفت</small><strong>{replay.progress_pct == null ? '—' : num(replay.progress_pct)+'%'}</strong></div>
          <div><small>خوانده‌شده</small><strong>{replay.offset_bytes == null ? '—' : size(replay.offset_bytes)}</strong></div>
          <div><small>کل هدف</small><strong>{replay.target_bytes == null ? '—' : size(replay.target_bytes)}</strong></div>
          <div><small>باقی‌مانده</small><strong>{replay.remaining_bytes == null ? '—' : size(replay.remaining_bytes)}</strong></div>
          <div><small>وضعیت تخلیه صف</small><strong>{replay.queue_drained == null ? '—' : replay.queue_drained ? 'تخلیه‌شده' : 'دارای رکورد'}</strong></div>
          <div><small>پایگاه وضعیت</small><strong>{data.state_db_available ? 'در دسترس' : 'در دسترس نیست'}</strong></div>
        </div>
      </section>
      <section className="collector-section">
        <div className="collector-section-head"><div><h3>هشدارهای تشخیصی</h3><p>پیام‌های واقعی گزارش‌شده توسط Collector</p></div><span className="md-pill">{num((data.warnings || []).length)} مورد</span></div>
        {(data.warnings || []).length ? <ul className="collector-warnings">{data.warnings.map((warning,i)=><li key={i}>{warning}</li>)}</ul> : <p className="collector-ok">هشداری از Collector دریافت نشده است.</p>}
      </section>
      <p className="dash-note">این صفحه فقط داده‌های تشخیصی را می‌خواند؛ هیچ تغییری در صف، checkpoint یا فایل‌های لاگ ایجاد نمی‌کند.</p>
    </Feedback>
  </Panel>;
}
