import assert from 'node:assert/strict';
import { readFile } from 'node:fs/promises';
import test from 'node:test';

const read = (path) => readFile(new URL(path, import.meta.url), 'utf8');

test('Cache Servers shows only the saved, heartbeat-verified Status Check inventory', async () => {
  const source = await read(
    '../src/components/features/management/cache-servers/CacheServersSection.tsx'
  );
  assert.ok(source.includes("import Badge from '@components/ui/Badge';"));
  assert.ok(source.includes("import { ErrorBlock } from '@components/ui/ErrorBlock';"));
  assert.match(source, /onRetry={handleRefresh}/);
  assert.match(source, /ApiService\.getStatusCheck/);
  assert.match(source, /lastResult\?\.cacheNodes/);
  assert.match(source, /expectedCacheIps/);
  assert.match(source, /completedAtUtc/);
  assert.match(source, /expectedOnly/);
  assert.match(source, /mockMode/);
  assert.match(source, /TabPanel tabId="cache-servers"/);
  assert.doesNotMatch(source, /ApiService\.(runStatusCheck|delete|clear|set)/);
});

test('Cache Servers navigation is wired to an account-holder-gated management section', async () => {
  const nav = await read('../src/components/features/management/ManagementNav.tsx');
  const tab = await read('../src/components/features/management/ManagementTab.tsx');
  const exports = await read('../src/components/features/management/sections/index.ts');
  assert.match(nav, /'cache-servers'/);
  assert.match(nav, /tab.id !== 'settings' && !isAdmin/);
  assert.match(tab, /sessionType === 'user' && renderedSection !== 'prefill-sessions'/);
  assert.match(nav, /management\.nav\.cacheServers/);
  assert.match(tab, /case 'cache-servers'/);
  assert.match(tab, /onOpenStatusCheck/);
  assert.match(exports, /CacheServersSection/);
});

test('Cache Servers has matching English and Chinese strings', async () => {
  const [en, zh] = await Promise.all([
    read('../src/i18n/locales/en.json'),
    read('../src/i18n/locales/zh.json')
  ]);
  const english = JSON.parse(en);
  const chinese = JSON.parse(zh);
  const required = [
    'title',
    'refresh',
    'openStatusCheck',
    'lastSweep',
    'verifiedInstances',
    'expectedEndpoints',
    'remoteNodeNote',
    'mockMode',
    'loadFailed'
  ];
  for (const key of required) {
    assert.equal(
      typeof english.management.sections.cacheServers[key],
      'string',
      'English missing ' + key
    );
    assert.equal(
      typeof chinese.management.sections.cacheServers[key],
      'string',
      'Chinese missing ' + key
    );
  }
});

test('the bilingual Cache Servers architecture page is registered in the docs navigation', async () => {
  const [nav, englishPage, chinesePage] = await Promise.all([
    read('../../docs-site/nav.yml'),
    read('../../docs-site/content/cache-server-model.en.md'),
    read('../../docs-site/content/cache-server-model.zh.md')
  ]);
  assert.match(nav, /file: cache-server-model/);
  assert.match(englishPage, /read-only node protocol/);
  assert.match(chinesePage, /只读节点协议/);
});
