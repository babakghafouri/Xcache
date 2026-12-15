export const num = (n = 0) => new Intl.NumberFormat('fa-IR', { maximumFractionDigits: 1 }).format(n ?? 0);
function scaled(n, units){let i=0; n=n??0; while(n>=1000&&i<units.length-1){n/=1000;i++;}return num(n)+' '+units[i];}
export const size=n=>scaled(n,['B','KB','MB','GB','TB','PB']);
export const rate=n=>scaled(n,['bps','Kbps','Mbps','Gbps','Tbps']);
export const pct=n=>num(n)+'٪';
export const date=v=>v?new Date(v).toLocaleString('fa-IR',{hour12:false}):'—';
export const clock=v=>new Date(v).toLocaleTimeString('fa-IR',{hour:'2-digit',minute:'2-digit',hour12:false});
export const statuses=['HIT','MISS','BYPASS','EXPIRED','STALE','UPDATING','REVALIDATED','UNKNOWN'];

// Display legacy alert labels without changing stored historical records.
export const brandAlertText = value => typeof value === 'string' ? value.replace(/^LANCache filesystem\b/i, 'XCache filesystem') : value;
