import React from 'react';
import {
  Activity,
  ArrowDownToLine,
  ArrowUpFromLine,
  HardDrive,
  RefreshCw,
  Server,
  Users,
  Zap
} from 'lucide-react';
import type {
  CacheInfo,
  ClientStat,
  DashboardStats,
  DownloadSpeedSnapshot,
  ServiceStat
} from '../../../types';
import { formatBytes, formatCount, formatPercent, formatSpeed } from '@utils/formatters';

interface XcacheNocOverviewProps {
  cacheInfo: CacheInfo | null;
  dashboardStats: DashboardStats | null;
  serviceStats: ServiceStat[];
  clientStats: ClientStat[];
  speedSnapshot: DownloadSpeedSnapshot | null;
  activeDownloadCount: number;
  isHistoricalView: boolean;
  loading: boolean;
  onRefresh: () => Promise<void>;
}

const displayBytes = (value: number | null | undefined): string =>
  value === null || value === undefined || !Number.isFinite(value) ? '—' : formatBytes(value);

const XcacheNocOverview: React.FC<XcacheNocOverviewProps> = ({
  cacheInfo,
  dashboardStats,
  serviceStats,
  clientStats,
  speedSnapshot,
  activeDownloadCount,
  isHistoricalView,
  loading,
  onRefresh
}) => {
  const period = dashboardStats?.period;
  const servedFromCache = period?.bandwidthSaved;
  const totalServed = period?.totalServed;
  const fromInternet =
    servedFromCache !== undefined && totalServed !== undefined
      ? Math.max(0, totalServed - servedFromCache)
      : undefined;
  const hitRatio = period?.hitRatio;
  const activeClients = speedSnapshot?.clientSpeeds.length ?? 0;
  const cacheUsage = cacheInfo?.usagePercent;
  const cacheFill = Number.isFinite(cacheUsage) ? Math.min(100, Math.max(0, cacheUsage ?? 0)) : 0;
  const connected = speedSnapshot?.isAvailable === true;
  const statusLabel = connected
    ? 'Live telemetry'
    : speedSnapshot
      ? 'Telemetry unavailable'
      : 'Waiting for telemetry';
  const lastUpdated = speedSnapshot?.timestampUtc
    ? new Date(speedSnapshot.timestampUtc).toLocaleTimeString()
    : 'No live sample yet';
  const topServices = [...serviceStats].sort((a, b) => b.totalBytes - a.totalBytes).slice(0, 5);
  const topClients = [...clientStats].sort((a, b) => b.totalBytes - a.totalBytes).slice(0, 5);
  const maxServiceBytes = Math.max(1, ...topServices.map((item) => item.totalBytes));
  const maxClientBytes = Math.max(1, ...topClients.map((item) => item.totalBytes));

  const metrics = [
    {
      label: 'Served from cache',
      value: displayBytes(servedFromCache),
      detail: 'Bandwidth delivered from local storage',
      icon: ArrowDownToLine,
      accent: 'success'
    },
    {
      label: 'From internet',
      value: displayBytes(fromInternet),
      detail: 'Bytes fetched from origin servers',
      icon: ArrowUpFromLine,
      accent: 'neutral'
    },
    {
      label: 'Cache hit ratio',
      value: hitRatio === undefined ? '—' : formatPercent(hitRatio),
      detail: isHistoricalView ? 'Selected time range' : 'Current reporting period',
      icon: Zap,
      accent: 'primary'
    },
    {
      label: 'Current throughput',
      value: speedSnapshot?.isAvailable ? formatSpeed(speedSnapshot.totalBytesPerSecond) : '—',
      detail: 'Live download activity',
      icon: Activity,
      accent: 'primary'
    },
    {
      label: 'Active downloads',
      value: speedSnapshot?.isAvailable ? formatCount(activeDownloadCount) : '—',
      detail: 'Currently transferring',
      icon: Server,
      accent: 'neutral'
    },
    {
      label: 'Active clients',
      value: speedSnapshot?.isAvailable ? formatCount(activeClients) : '—',
      detail: 'Clients with active transfers',
      icon: Users,
      accent: 'neutral'
    }
  ];

  return (
    <section className="xcache-noc" aria-label="Xcache network operations overview">
      <div className="xcache-noc__heading">
        <div>
          <div className="xcache-noc__eyebrow">ADMIN98 / XCACHE</div>
          <h2 className="xcache-noc__title">Xcache Control Center</h2>
          <p className="xcache-noc__subtitle">
            Cache delivery, network activity and storage health
          </p>
        </div>
        <div className="xcache-noc__actions">
          <span className={`xcache-noc__status ${connected ? 'is-online' : 'is-idle'}`}>
            <span className="xcache-noc__status-dot" />
            {statusLabel}
          </span>
          <span className="xcache-noc__updated">Updated {lastUpdated}</span>
          <button
            type="button"
            className="xcache-noc__refresh"
            onClick={() => void onRefresh()}
            disabled={loading}
            aria-label="Refresh dashboard data"
            title="Refresh dashboard data"
          >
            <RefreshCw size={16} className={loading ? 'xcache-noc__spin' : ''} />
          </button>
        </div>
      </div>

      <div className="xcache-noc__metrics">
        {metrics.map((metric) => {
          const Icon = metric.icon;
          return (
            <article className="xcache-noc__metric" key={metric.label}>
              <div className="xcache-noc__metric-top">
                <span className="xcache-noc__metric-label">{metric.label}</span>
                <span className={`xcache-noc__metric-icon tone-${metric.accent}`}>
                  <Icon size={17} />
                </span>
              </div>
              <strong className="xcache-noc__metric-value">{metric.value}</strong>
              <span className="xcache-noc__metric-detail">{metric.detail}</span>
            </article>
          );
        })}
      </div>

      <div className="xcache-noc__lower">
        <article className="xcache-noc__panel xcache-noc__storage">
          <div className="xcache-noc__panel-heading">
            <div>
              <span className="xcache-noc__panel-kicker">STORAGE</span>
              <h3>Cache capacity</h3>
            </div>
            <HardDrive size={19} />
          </div>
          <div className="xcache-noc__storage-value">
            <strong>{cacheInfo ? formatBytes(cacheInfo.usedCacheSize) : '—'}</strong>
            <span>
              {cacheInfo ? `of ${formatBytes(cacheInfo.totalCacheSize)}` : 'Capacity unavailable'}
            </span>
          </div>
          <div
            className="xcache-noc__progress"
            role="progressbar"
            aria-label="Cache capacity used"
            aria-valuemin={0}
            aria-valuemax={100}
            aria-valuenow={cacheInfo ? cacheFill : 0}
          >
            <span style={{ width: cacheInfo ? `${cacheFill}%` : '0%' }} />
          </div>
          <div className="xcache-noc__storage-meta">
            <span>{cacheInfo ? formatPercent(cacheInfo.usagePercent) + ' used' : '—'}</span>
            <span>{cacheInfo ? formatBytes(cacheInfo.freeCacheSize) + ' free' : '—'}</span>
          </div>
          <div className="xcache-noc__storage-foot">
            <span>Files in cache</span>
            <strong>{cacheInfo ? formatCount(cacheInfo.totalFiles) : '—'}</strong>
          </div>
        </article>

        <article className="xcache-noc__panel">
          <div className="xcache-noc__panel-heading">
            <div>
              <span className="xcache-noc__panel-kicker">TRAFFIC BREAKDOWN</span>
              <h3>Top services</h3>
            </div>
            <Server size={19} />
          </div>
          {topServices.length === 0 ? (
            <p className="xcache-noc__empty">
              {loading ? 'Loading service data…' : 'No service traffic in this range'}
            </p>
          ) : (
            <div className="xcache-noc__rank-list">
              {topServices.map((item) => (
                <div className="xcache-noc__rank-row" key={item.service}>
                  <div className="xcache-noc__rank-label">
                    <span>{item.service}</span>
                    <strong>{formatBytes(item.totalBytes)}</strong>
                  </div>
                  <div className="xcache-noc__rank-track">
                    <span
                      style={{
                        width: `${Math.max(2, (item.totalBytes / maxServiceBytes) * 100)}%`
                      }}
                    />
                  </div>
                </div>
              ))}
            </div>
          )}
        </article>

        <article className="xcache-noc__panel">
          <div className="xcache-noc__panel-heading">
            <div>
              <span className="xcache-noc__panel-kicker">CLIENT ACTIVITY</span>
              <h3>Top clients</h3>
            </div>
            <Users size={19} />
          </div>
          {topClients.length === 0 ? (
            <p className="xcache-noc__empty">
              {loading ? 'Loading client data…' : 'No client traffic in this range'}
            </p>
          ) : (
            <div className="xcache-noc__rank-list">
              {topClients.map((item) => (
                <div className="xcache-noc__rank-row" key={item.clientIp}>
                  <div className="xcache-noc__rank-label">
                    <span>{item.displayName || item.clientIp}</span>
                    <strong>{formatBytes(item.totalBytes)}</strong>
                  </div>
                  <div className="xcache-noc__rank-track">
                    <span
                      style={{ width: `${Math.max(2, (item.totalBytes / maxClientBytes) * 100)}%` }}
                    />
                  </div>
                </div>
              ))}
            </div>
          )}
        </article>
      </div>
    </section>
  );
};

export default XcacheNocOverview;
