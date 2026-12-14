import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { RefreshCw, Server } from 'lucide-react';
import { Badge } from '@components/ui/Badge';
import { Button } from '@components/ui/Button';
import { Card } from '@components/ui/Card';
import { GroupHeading } from '@components/ui/GroupHeading';
import { TabPanel } from '@components/features/management/TabPanel';
import ApiService, { type StatusCheckStatusResponse } from '@services/api.service';
import { useMockMode } from '@contexts/useMockMode';
import { useReaderClock } from '@hooks/useReaderClock';
import { formatTimestamp } from '@utils/dateTimeFormat';
import { isAbortError } from '@utils/error';

interface CacheServersSectionProps {
  onOpenStatusCheck: () => void;
}

const CacheServersSection: React.FC<CacheServersSectionProps> = ({ onOpenStatusCheck }) => {
  const { t } = useTranslation();
  const { mockMode } = useMockMode();
  const clock = useReaderClock();
  const [status, setStatus] = useState<StatusCheckStatusResponse | null>(null);
  const [isLoading, setIsLoading] = useState(true);
  const [isRefreshing, setIsRefreshing] = useState(false);
  const [loadError, setLoadError] = useState(false);
  const requestIdRef = useRef(0);

  const loadSnapshot = useCallback(
    async (signal?: AbortSignal): Promise<void> => {
      const requestId = ++requestIdRef.current;
      if (mockMode) {
        setStatus(null);
        setLoadError(false);
        setIsLoading(false);
        setIsRefreshing(false);
        return;
      }

      setIsRefreshing(true);
      try {
        const response = await ApiService.getStatusCheck(signal);
        if (signal?.aborted || requestId !== requestIdRef.current) return;
        setStatus(response);
        setLoadError(false);
      } catch (error: unknown) {
        if (signal?.aborted || isAbortError(error) || requestId !== requestIdRef.current) return;
        setLoadError(true);
      } finally {
        if (!signal?.aborted && requestId === requestIdRef.current) {
          setIsLoading(false);
          setIsRefreshing(false);
        }
      }
    },
    [mockMode]
  );

  useEffect(() => {
    const controller = new AbortController();
    void loadSnapshot(controller.signal);
    return () => {
      controller.abort();
      requestIdRef.current += 1;
    };
  }, [loadSnapshot]);
  const lastResult = status?.lastResult ?? null;
  const verifiedNodes = useMemo(
    () =>
      [...(lastResult?.cacheNodes ?? [])]
        .filter((node) => node.ips.length > 0)
        .sort((left, right) => left.servedBy.localeCompare(right.servedBy)),
    [lastResult?.cacheNodes]
  );
  const expectedIps = useMemo(
    () =>
      [...new Set(lastResult?.expectedCacheIps ?? [])].sort((left, right) =>
        left.localeCompare(right)
      ),
    [lastResult?.expectedCacheIps]
  );
  const verifiedIps = useMemo(
    () => new Set(verifiedNodes.flatMap((node) => node.ips)),
    [verifiedNodes]
  );
  const lastSweep = lastResult?.completedAtUtc
    ? formatTimestamp(lastResult.completedAtUtc, { ...clock, style: 'stamp', forceYear: true })
    : t('management.sections.cacheServers.never');
  const expectedSource = lastResult?.expectedIpSource ?? 'none';

  const handleRefresh = useCallback(() => {
    void loadSnapshot();
  }, [loadSnapshot]);

  return (
    <TabPanel tabId="cache-servers">
      <div className="mb-6">
        <GroupHeading
          label={t('management.sections.cacheServers.title')}
          actions={
            <div className="flex flex-wrap items-center gap-2">
              <Button
                variant="subtle"
                color="secondary"
                size="sm"
                leftSection={<RefreshCw className="h-4 w-4" />}
                loading={isRefreshing}
                disabled={mockMode}
                onClick={handleRefresh}
              >
                {t('management.sections.cacheServers.refresh')}
              </Button>
              <Button variant="subtle" color="secondary" size="sm" onClick={onOpenStatusCheck}>
                {t('management.sections.cacheServers.openStatusCheck')}
              </Button>
            </div>
          }
        />

        <Card>
          {mockMode ? (
            <p className="text-sm text-themed-muted">
              {t('management.sections.cacheServers.mockMode')}
            </p>
          ) : isLoading ? (
            <p className="text-sm text-themed-muted" role="status">
              {t('management.sections.cacheServers.loading')}
            </p>
          ) : loadError ? (
            <div className="flex flex-wrap items-center justify-between gap-3" role="alert">
              <p className="text-sm text-themed-error">
                {t('management.sections.cacheServers.loadFailed')}
              </p>
              <Button variant="subtle" color="secondary" size="sm" onClick={handleRefresh}>
                {t('management.sections.cacheServers.refresh')}
              </Button>
            </div>
          ) : (
            <>
              <div className="flex flex-wrap items-center justify-between gap-3">
                <div>
                  <p className="text-xs font-medium text-themed-muted">
                    {t('management.sections.cacheServers.lastSweep')}
                  </p>
                  <p className="mt-1 text-sm font-semibold text-themed-primary tabular-nums">
                    {lastSweep}
                  </p>
                </div>
                <Badge variant={status?.isRunning ? 'waiting' : 'neutral'}>
                  {status?.isRunning
                    ? t('management.sections.cacheServers.sweepRunning')
                    : t('management.sections.cacheServers.snapshot')}
                </Badge>
              </div>

              <div className="mt-6">
                <div className="mb-3 flex items-center gap-2">
                  <Server className="h-4 w-4 text-themed-muted" />
                  <h4 className="text-sm font-semibold text-themed-primary">
                    {t('management.sections.cacheServers.verifiedInstances')}
                  </h4>
                  <Badge variant={verifiedNodes.length > 0 ? 'success' : 'neutral'}>
                    {verifiedNodes.length}
                  </Badge>
                </div>
                {verifiedNodes.length === 0 ? (
                  <p className="text-sm text-themed-muted">
                    {lastResult
                      ? t('management.sections.cacheServers.noVerifiedInstances')
                      : t('management.sections.cacheServers.noSweep')}
                  </p>
                ) : (
                  <div className="grid gap-3 md:grid-cols-2">
                    {verifiedNodes.map((node) => (
                      <Card key={node.servedBy || node.ips.join('|')} padding="md">
                        <div className="flex flex-wrap items-start justify-between gap-3">
                          <div className="min-w-0">
                            <p className="break-all text-sm font-semibold text-themed-primary">
                              {node.servedBy ||
                                t('management.sections.cacheServers.unknownResponder')}
                            </p>
                            <p className="mt-1 text-xs text-themed-muted">
                              {t('management.sections.cacheServers.servedBy')}
                            </p>
                          </div>
                          <Badge variant="success">
                            {t('management.sections.cacheServers.verified')}
                          </Badge>
                        </div>
                        <div className="mt-3 flex flex-wrap gap-2">
                          {node.ips.map((ip) => (
                            <span
                              key={ip}
                              className="rounded-md bg-themed-tertiary px-2 py-1 text-xs font-mono tabular-nums text-themed-primary"
                            >
                              {ip}
                            </span>
                          ))}
                        </div>
                        {lastResult?.completedAtUtc && (
                          <p className="mt-3 text-xs text-themed-muted">
                            {t('management.sections.cacheServers.lastVerifiedAt', {
                              time: lastSweep
                            })}
                          </p>
                        )}
                      </Card>
                    ))}
                  </div>
                )}
              </div>

              <div className="mt-6 border-t border-themed-primary pt-4">
                <h4 className="text-sm font-semibold text-themed-primary">
                  {t('management.sections.cacheServers.expectedEndpoints')}
                </h4>
                <p className="mt-1 text-xs text-themed-muted">
                  {t('management.sections.cacheServers.expectedSource', {
                    source: t('management.sections.cacheServers.source.' + expectedSource)
                  })}
                </p>
                {expectedIps.length === 0 ? (
                  <p className="mt-3 text-sm text-themed-muted">
                    {t('management.sections.cacheServers.noExpectedEndpoints')}
                  </p>
                ) : (
                  <>
                    <p className="mt-2 text-xs text-themed-muted">
                      {t('management.sections.cacheServers.expectedEndpointsNote')}
                    </p>
                    <div className="mt-3 flex flex-wrap gap-2">
                      {expectedIps.map((ip) => (
                        <span key={ip} className="inline-flex items-center gap-2">
                          <span className="rounded-md bg-themed-tertiary px-2 py-1 text-xs font-mono tabular-nums text-themed-primary">
                            {ip}
                          </span>
                          <Badge variant={verifiedIps.has(ip) ? 'success' : 'neutral'}>
                            {verifiedIps.has(ip)
                              ? t('management.sections.cacheServers.verified')
                              : t('management.sections.cacheServers.expectedOnly')}
                          </Badge>
                        </span>
                      ))}
                    </div>
                  </>
                )}
              </div>
            </>
          )}
        </Card>

        <Card className="mt-4">
          <div className="flex flex-wrap items-start gap-3">
            <Badge variant="info">{t('management.sections.cacheServers.readOnly')}</Badge>
            <p className="flex-1 text-sm text-themed-muted">
              {t('management.sections.cacheServers.remoteNodeNote')}
            </p>
          </div>
        </Card>
      </div>
    </TabPanel>
  );
};

export default CacheServersSection;
