import assert from 'node:assert/strict';
import { readFile } from 'node:fs/promises';
import test from 'node:test';
import vm from 'node:vm';

const html = await readFile(new URL('../storage-center.html', import.meta.url), 'utf8');
const script = html.match(/<script>([\\s\\S]*?)<\\/script>/)?.[1];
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
    sessionStorage: { getItem: () => 'test-token', setItem() {} },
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
  for (const id of ['capacity', 'used', 'free', 'dns', 'dnsdetail', 'agentbadge', 'dnsbadge']) {
    assert.equal(h.get(id).textContent, 'Unknown'.includes(id) ? 'Unknown' : ({
      dnsdetail: 'Status unavailable', agentbadge: 'Unknown', dnsbadge: 'Unknown'
    }[id] ?? 'Unknown'), id + ' must not retain stale data');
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
