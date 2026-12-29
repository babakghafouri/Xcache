import test from 'node:test';
import assert from 'node:assert/strict';
import {pages,navigationGroups,contextualPages,pageMeta,pageFromHash,pageHash,hasTimeRange,hasAutoRefresh,hasGlobalRefresh,needsServiceSummary} from '../src/navigation.js';

test('compact menu contains only unique primary destinations; every route remains reachable',()=>{
 const keys=navigationGroups.flatMap(g=>g.keys);
 assert.deepEqual(navigationGroups.map(g=>g.label),['Monitoring','Analytics','Management']);
 assert.equal(keys.length,14);assert.equal(new Set(keys).size,keys.length);
 assert.equal(keys.includes('cdns'),false);assert.equal(contextualPages.cdns,'apps');
 assert.ok(keys.includes(contextualPages.cdns));
 assert.deepEqual(new Set([...keys,...Object.keys(contextualPages)]),new Set(pages.map(([id])=>id)));
 assert.equal(pageMeta('geo')[1],'Geography');assert.equal(pageMeta('asn')[1],'ASN Usage');
 assert.equal(keys.includes('reports'),false);assert.equal(pageHash('reports'),null);
});
test('canonical hashes and legacy descriptive links resolve without route loss',()=>{
 for(const [id] of pages)assert.equal(pageFromHash(pageHash(id)),id);
 assert.equal(pageFromHash(''),'overview');
 assert.equal(pageFromHash('#/gaming-cdn'),'cdns');
 for(const removed of ['#reports','#30-day-report','#bandwidth-reports'])assert.equal(pageFromHash(removed),'overview');
 assert.equal(pageFromHash('#dashboard'),'overview');
 assert.equal(pageFromHash('#update-center'),'updates');
 assert.equal(pageFromHash('#information'),'information');
 assert.equal(pageFromHash('#geography-asn'),'geo');
 assert.equal(pageFromHash('#unknown'),'overview');
 assert.equal(pageFromHash('#%xx'),'overview');
 assert.equal(pageHash('constructor'),null);
});
test('controls exist only where meaningful',()=>{
 assert.ok(hasTimeRange('cdns')&&hasTimeRange('insights')&&hasTimeRange('asn'));
 for(const id of ['reports','operations','updates','information','live','collector','settings'])assert.equal(hasTimeRange(id),false);
 for(const id of ['reports','operations','updates','information','live','settings'])assert.equal(hasAutoRefresh(id),false);
 assert.equal(hasAutoRefresh('collector'),true);assert.equal(hasGlobalRefresh('reports'),false);
 for(const id of ['operations','updates','information','settings','live'])assert.equal(hasGlobalRefresh(id),false);
 assert.equal(needsServiceSummary('apps'),true);assert.equal(needsServiceSummary('reports'),false);
});
