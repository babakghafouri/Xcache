// Canonical page identifiers are stable. Keep contextual pages addressable.
export const pages=[
 ['overview','Traffic overview','▦'],['insights','Live Map / Insights','⌘'],
 ['apps','Apps Usage','◷'],['cdns','Gaming CDN','◫'],['users','Clients','◎'],
 ['geo','Geography','◉'],['asn','ASN Usage','◉'],['live','Live logs','≋'],
 ['collector','Collector health','◈'],['reports','Bandwidth Reports','▤'],
 ['settings','Alert settings','⚙'],['operations','XCache Maintenance','⏻'],['updates','Update Center','⇧'],['information','Information','ⓘ'],['control','Control Center','⌘'],['assistant','AI Assistant','✧'],
];
export const navigationGroups=[
 {id:'monitoring',label:'Monitoring',keys:['overview','insights','live','collector']},
 {id:'analytics',label:'Analytics',keys:['apps','users','geo','asn','reports']},
 {id:'management',label:'Management',keys:['operations','updates','information','control','assistant','settings']},
];
export const contextualPages={cdns:'apps'};
const pageIds=new Set(pages.map(([id])=>id));
const aliases={
 dashboard:'overview','traffic-overview':'overview','live-map':'insights',
 'apps-usage':'apps','gaming-cdn':'cdns',clients:'users',
 geography:'geo','geography-asn':'geo','asn-usage':'asn','live-logs':'live',
 'collector-health':'collector','30-day-report':'reports','bandwidth-reports':'reports',
 'alert-settings':'settings','xcache-maintenance':'operations','update-center':'updates','control-center':'control','ai-assistant':'assistant',
};
const rangePages=new Set(['overview','insights','apps','cdns','users','geo','asn']);
const autoPages=new Set([...rangePages,'collector']);
const refreshPages=new Set([...autoPages,'reports']);
const summaryPages=new Set(['overview','apps','users','live']);
export const isPage=id=>pageIds.has(id);
export const pageMeta=id=>pages.find(([key])=>key===id)||pages[0];
export const hasTimeRange=id=>rangePages.has(id);
export const hasAutoRefresh=id=>autoPages.has(id);
export const hasGlobalRefresh=id=>refreshPages.has(id);
export const needsServiceSummary=id=>summaryPages.has(id);

export function pageFromHash(hash){
 if(typeof hash!=='string')return 'overview';
 let candidate=hash.replace(/^#/,'').replace(/^\//,'').split('?')[0];
 try{candidate=decodeURIComponent(candidate).toLowerCase()}catch{return 'overview'}
 if(isPage(candidate))return candidate;
 return Object.hasOwn(aliases,candidate)?aliases[candidate]:'overview';
}
export function pageHash(id){
 return isPage(id)?'#'+id:null;
}
