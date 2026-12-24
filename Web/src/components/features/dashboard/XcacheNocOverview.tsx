import React from 'react';
import { useTranslation } from 'react-i18next';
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
import { useFormattedDateTime } from '@hooks/useFormattedDateTime';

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
  const { t } = useTranslation();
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
  const cacheFill = Number.isFinite(cacheUsage)
    ? Math.min(100, Math.max(0, cacheUsage as number))
    : null;
  const connected = speedSnapshot?.isAvailable === true;
  const statusLabel = connected
    ? t('dashboard.xcacheNoc.status.live')
    : speedSnapshot
      ? t('dashboard.xcacheNoc.status.unavailable')
      : t('dashboard.xcacheNoc.status.waiting');
  const formattedLastUpdated = useFormattedDateTime(speedSnapshot?.timestampUtc);
  const lastUpdated = speedSnapshot?.timestampUtc
    ? formattedLastUpdated
    : t('dashboard.xcacheNoc.status.noSample');
  const topServices = [...serviceStats].sort((a, b) => b.totalBytes - a.totalBytes).slice(0, 5);
  const topClients = [...clientStats].sort((a, b) => b.totalBytes - a.totalBytes).slice(0, 5);
  const maxServiceBytes = Math.max(1, ...topServices.map((item) => item.totalBytes));
  const maxClientBytes = Math.max(1, ...topClients.map((item) => item.totalBytes));

  const metrics = [
    {
      label: t('dashboard.xcacheNoc.metrics.servedFromCache'),
      value: displayBytes(servedFromCache),
      detail: t('dashboard.xcacheNoc.metrics.servedFromCacheDetail'),
      icon: ArrowDownToLine,
      accent: 'success'
    },
    {
      label: t('dashboard.xcacheNoc.metrics.fromInternet'),
      value: displayBytes(fromInternet),
      detail: t('dashboard.xcacheNoc.metrics.fromInternetDetail'),
      icon: ArrowUpFromLine,
      accent: 'neutral'
    },
    {
      label: t('dashboard.xcacheNoc.metrics.cacheHitRatio'),
      value: hitRatio === undefined ? '—' : formatPercent(hitRatio),
      detail: isHistoricalView
        ? t('dashboard.xcacheNoc.metrics.selectedTimeRange')
        : t('dashboard.xcacheNoc.metrics.currentReportingPeriod'),
      icon: Zap,
      accent: 'primary'
    },
    {
      label: t('dashboard.xcacheNoc.metrics.currentThroughput'),
      value: speedSnapshot?.isAvailable ? formatSpeed(speedSnapshot.totalBytesPerSecond) : '—',
      detail: t('dashboard.xcacheNoc.metrics.liveDownloadActivity'),
      icon: Activity,
      accent: 'primary'
    },
    {
      label: t('dashboard.xcacheNoc.metrics.activeDownloads'),
      value: speedSnapshot?.isAvailable ? formatCount(activeDownloadCount) : '—',
      detail: t('dashboard.xcacheNoc.metrics.currentlyTransferring'),
      icon: Server,
      accent: 'neutral'
    },
    {
      label: t('dashboard.xcacheNoc.metrics.activeClients'),
      value: speedSnapshot?.isAvailable ? formatCount(activeClients) : '—',
      detail: t('dashboard.xcacheNoc.metrics.clientsWithActiveTransfers'),
      icon: Users,
      accent: 'neutral'
    }
  ];

  return (
    <section className="xcache-noc" aria-label={t('dashboard.xcacheNoc.ariaLabel')}>
      <div className="xcache-noc__heading">
        <div>
          <div className="xcache-noc__eyebrow">{t('dashboard.xcacheNoc.eyebrow')}</div>
          <h2 className="xcache-noc__title">{t('dashboard.xcacheNoc.title')}</h2>
          <p className="xcache-noc__subtitle">{t('dashboard.xcacheNoc.subtitle')}</p>
        </div>
        <div className="xcache-noc__actions">
          <span className={`xcache-noc__status ${connected ? 'is-online' : 'is-idle'}`}>
            <span className="xcache-noc__status-dot" />
            {statusLabel}
          </span>
          <span className="xcache-noc__updated">
            {t('dashboard.xcacheNoc.updated', { time: lastUpdated })}
          </span>
          <button
            type="button"
            className="xcache-noc__refresh"
            onClick={() => void onRefresh()}
            disabled={loading}
            aria-label={t('dashboard.xcacheNoc.refresh')}
            title={t('dashboard.xcacheNoc.refresh')}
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
              <span className="xcache-noc__panel-kicker">
                {t('dashboard.xcacheNoc.storage.section')}
              </span>
              <h3>{t('dashboard.xcacheNoc.storage.capacity')}</h3>
            </div>
            <HardDrive size={19} />
          </div>
          <div className="xcache-noc__storage-value">
            <strong>{cacheInfo ? formatBytes(cacheInfo.usedCacheSize) : '—'}</strong>
            <span>
              {cacheInfo
                ? t('dashboard.xcacheNoc.storage.ofTotal', {
                    total: formatBytes(cacheInfo.totalCacheSize)
                  })
                : t('dashboard.xcacheNoc.storage.unavailable')}
            </span>
          </div>
          {cacheFill !== null ? (
            <div
              className="xcache-noc__progress"
              role="progressbar"
              aria-label={t('dashboard.xcacheNoc.storage.capacityUsed')}
              aria-valuemin={0}
              aria-valuemax={100}
              aria-valuenow={cacheFill}
            >
              <span style={{ width: `${cacheFill}%` }} />
            </div>
          ) : (
            <p className="xcache-noc__empty">
              {t('dashboard.xcacheNoc.storage.unavailable')}
            </p>
          )}
          <div className="xcache-noc__storage-meta">
            <span>
              {cacheFill !== null
                ? t('dashboard.xcacheNoc.storage.used', {
                    value: formatPercent(cacheFill)
                  })
                : t('dashboard.xcacheNoc.storage.unavailable')}
            </span>
            <span>
              {cacheInfo
                ? t('dashboard.xcacheNoc.storage.free', {
                    value: formatBytes(cacheInfo.freeCacheSize)
                  })
                : '—'}
            </span>
          </div>
          <div className="xcache-noc__storage-foot">
            <span>{t('dashboard.xcacheNoc.storage.filesInCache')}</span>
            <strong>{cacheInfo ? formatCount(cacheInfo.totalFiles) : '—'}</strong>
          </div>
        </article>

        <article className="xcache-noc__panel">
          <div className="xcache-noc__panel-heading">
            <div>
              <span className="xcache-noc__panel-kicker">
                {t('dashboard.xcacheNoc.services.section')}
              </span>
              <h3>{t('dashboard.xcacheNoc.services.title')}</h3>
            </div>
            <Server size={19} />
          </div>
          {topServices.length === 0 ? (
            <p className="xcache-noc__empty">
              {loading
                ? t('dashboard.xcacheNoc.services.loading')
                : t('dashboard.xcacheNoc.services.empty')}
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
              <span className="xcache-noc__panel-kicker">
                {t('dashboard.xcacheNoc.clients.section')}
              </span>
              <h3>{t('dashboard.xcacheNoc.clients.title')}</h3>
            </div>
            <Users size={19} />
          </div>
          {topClients.length === 0 ? (
            <p className="xcache-noc__empty">
              {loading
                ? t('dashboard.xcacheNoc.clients.loading')
                : t('dashboard.xcacheNoc.clients.empty')}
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
