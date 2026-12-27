export async function get(path, params = {}, signal) {
    const q = new URLSearchParams(Object.entries(params).filter(([, v]) => v !== '' && v != null));
    const r = await fetch('/api/'+path+'?'+q, { signal, cache: 'no-store', credentials: 'same-origin' });
    if (!r.ok) throw new Error('خطا در دریافت اطلاعات ('+r.status+')');
    return r.json();
}
export function liveURL(params) {
    const q = new URLSearchParams(Object.entries(params).filter(([, v]) => v));
    return (location.protocol === 'https:' ? 'wss:' : 'ws:')+'//'+location.host+'/api/live?'+q;
}

export function telemetryURL(params = {}) {
    const q = new URLSearchParams(Object.entries(params).filter(([, v]) => v !== '' && v != null));
    return (location.protocol === 'https:' ? 'wss:' : 'ws:')+'//'+location.host+'/api/telemetry?'+q;
}

export async function put(path, body) {
    const r = await fetch('/api/' + path, {
        method: 'PUT',
        headers: {'Content-Type': 'application/json', 'X-XCache-Operation': '1'},
        body: JSON.stringify(body),
        cache: 'no-store',
        credentials: 'same-origin',
    });
    if (!r.ok) {
        let message = 'خطا در ذخیره تنظیمات (' + r.status + ')';
        try { const data = await r.json(); if (data.detail) message = data.detail; } catch {}
        throw new Error(message);
    }
    return r.json();
}

// Configuration archives are bounded by the local host agent. Do not treat
// a login page, proxy error, empty response or oversized body as a ZIP.
const CONFIG_BACKUP_LIMIT = 2 * 1024 * 1024;
export async function fetchBackupArchive(id, fetcher = fetch) {
    if (typeof id !== 'string' || !/^[a-f0-9]{32}$/.test(id)) {
        throw new Error('Invalid backup ID');
    }
    const response = await fetcher('/api/appliance/backups/' + id, {
        credentials: 'same-origin', cache: 'no-store',
        headers: {'Accept': 'application/zip'},
    });
    if (!response.ok) throw new Error('Download failed (HTTP ' + response.status + ')');
    const type = (response.headers.get('Content-Type') || '').split(';')[0].trim().toLowerCase();
    if (type !== 'application/zip') throw new Error('Download failed: server did not return a ZIP archive');
    const declared = response.headers.get('Content-Length');
    if (declared != null && Number(declared) > CONFIG_BACKUP_LIMIT) {
        throw new Error('Download failed: archive exceeds 2 MiB limit');
    }
    const blob = await response.blob();
    if (blob.size < 4 || blob.size > CONFIG_BACKUP_LIMIT) {
        throw new Error('Download failed: invalid archive size');
    }
    const prefix = new Uint8Array(await blob.slice(0, 4).arrayBuffer());
    if (prefix[0] !== 0x50 || prefix[1] !== 0x4b || prefix[2] !== 0x03 || prefix[3] !== 0x04) {
        throw new Error('Download failed: invalid ZIP signature');
    }
    return {blob, filename: 'xcache-config-' + id + '.zip'};
}
