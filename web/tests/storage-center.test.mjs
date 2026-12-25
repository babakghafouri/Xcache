import assert from 'node:assert/strict';
import { readFile } from 'node:fs/promises';
import test from 'node:test';
import vm from 'node:vm';

const html = await readFile(new URL('../storage-center.html', import.meta.url), 'utf8');
const script = html.match(/<script>([\s\S]*?)<\/script>/)?.[1];
assert.ok(script, 'storage center inline script must exist');

class Element {
  textContent = '';
  style = {};
  children = [];
  append(...items) { this.children.push(...items); }
  replaceChildren(...items) { this.children = items; }
}

function harness(fetch) {
  const elements = new Map();
  const get = id => {
    if (!elements.has(id)) elements.set(id, new Element());
    return elements.get(id);
  };
  const context = {
    document: { getElementById: get, createElement: () => new Element() },
    sessionStorage: { getItem: () => '', setItem() {} },
    setTimeout() {},
    fetch
  };
  vm.runInNewContext(script, context);
  return { refresh: context.refresh, get };
}

function response(path) {
  const payloads = {
    '/api/v1/storage/summary': { mounted: true, size_bytes: 1000, used_bytes: 200, available_bytes: 800 },
    '/api/v1/storage/devices': { blockdevices: [], system_ancestors: [], root_ancestry_status: 'unknown', root_source: '' },
    '/api/v1/dns/unbound': { active: true, statistics_available: false },
    '/api/v1/health': { ok: true }
  };
  return { ok: true, statusText: 'OK', json: async () => payloads[path] };
}

test('failed current refresh clears every previously displayed metric and status', async () => {
  const h = harness(() => Promise.reject(new Error('offline')));
  for (const [id, value] of Object.entries({
    capacity: '9 TB', used: '8 TB', free: '1 TB', dns: 'Running',
    dnsdetail: 'old', agentbadge: 'Healthy', dnsbadge: 'Healthy'
  })) h.get(id).textContent = value;
  h.get('usagebar').style.width = '88%';
  await h.refresh();
  const expected = {
    capacity: 'Unknown', used: 'Unknown', free: 'Unknown', dns: 'Unknown',
    dnsdetail: 'Status unavailable', agentbadge: 'Unknown', dnsbadge: 'Unknown'
  };
  for (const [id, value] of Object.entries(expected)) {
    assert.equal(h.get(id).textContent, value, id + ' must not retain stale data');
  }
  assert.equal(h.get('usagebar').style.width, '0%');
  assert.match(h.get('message').textContent, /metrics have been cleared/);
});

test('older concurrent refresh cannot overwrite the newest response', async () => {
  const batches = [[], []];
  let call = 0;
  const h = harness(path => new Promise((resolve, reject) => {
    const batch = Math.floor(call / 4);
    call += 1;
    batches[batch].push({ path, resolve: () => resolve(response(path)), reject });
  }));
  const older = h.refresh();
  const newer = h.refresh();
  assert.equal(batches[1].length, 4);
  batches[1].forEach(item => item.resolve());
  await newer;
  batches[0].forEach(item => item.resolve());
  await older;
  assert.equal(h.get('capacity').textContent, '1.0 KB');
  assert.equal(h.get('used').textContent, '200.0 B');
  assert.equal(h.get('dns').textContent, 'Running');
  assert.equal(h.get('agentbadge').textContent, 'Healthy');
});

test('device eligibility reasons render as text without interpreting API data as HTML', async () => {
  const devicePath = '<img src=x onerror=alert(1)>';
  const payloads = {
    '/api/v1/storage/summary': { mounted: false },
    '/api/v1/storage/devices': {
      blockdevices: [{
        path: devicePath, type: 'disk', size: 1024, children: [],
        storage_eligibility: { status: 'unknown', reasons: ['signature_scan_unknown'] }
      }],
      system_ancestors: [], root_ancestry_status: 'unknown', root_source: '',
      stable_aliases: {}
    },
    '/api/v1/dns/unbound': { active: false, statistics_available: false },
    '/api/v1/health': { ok: true }
  };
  const h = harness(async path => ({
    ok: true, statusText: 'OK', json: async () => payloads[path]
  }));

  await h.refresh();

  const row = h.get('devices').children[0];
  const name = row.children[0].children[0];
  const metadata = row.children[0].children[1];
  assert.equal(name.textContent, devicePath);
  assert.match(metadata.textContent, /Eligibility: unknown \(signature_scan_unknown\)/);
  assert.doesNotMatch(script, /\.innerHTML\s*=/);
});

test('root system protection marker is inherited by descendant devices', async () => {
  const payloads = {
    '/api/v1/storage/summary': { mounted: false },
    '/api/v1/storage/devices': {
      blockdevices: [{
        path: '/dev/sda', type: 'disk', size: 1000, children: [{
          path: '/dev/sda1', type: 'part', size: 900, children: []
        }]
      }],
      system_ancestors: ['/dev/sda1', '/dev/sda'],
      root_ancestry_status: 'observed', root_source: '/dev/sda1', stable_aliases: {}
    },
    '/api/v1/dns/unbound': { active: false, statistics_available: false },
    '/api/v1/health': { ok: true }
  };
  const h = harness(async path => ({
    ok: true, statusText: 'OK', json: async () => payloads[path]
  }));

  await h.refresh();

  const rows = h.get('devices').children;
  assert.match(rows[0].children[0].children[0].textContent, /SYSTEM DISK/);
  assert.match(rows[1].children[0].children[0].textContent, /SYSTEM DISK/);
});
