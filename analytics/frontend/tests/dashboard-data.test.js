import test from 'node:test';
import assert from 'node:assert/strict';
import {defaultLayout,normalizeLayout,restoreCard,summarizeAsn,aggregateAsnUsage,filterAsnUsage} from '../src/dashboardData.js';

test('legacy saved layouts retain order, widths, hidden state and add new ASN card once',()=>{
 const legacy=[{id:'summary',span:12,hidden:false},{id:'flow',span:8,hidden:true},{id:'network',span:6,hidden:false},{id:'network',span:12},{id:'obsolete',span:12}];
 const layout=normalizeLayout(legacy);
 assert.deepEqual(layout.slice(0,3),legacy.slice(0,3));
 assert.equal(layout.filter(c=>c.id==='asn').length,1);
 assert.equal(layout.find(c=>c.id==='asn').hidden,false);
 assert.equal(new Set(layout.map(c=>c.id)).size,layout.length);
 assert.ok(!layout.some(c=>c.id==='obsolete'));
});

test('restore a card without adding duplicates or losing selected width/order',()=>{
 const defaults=defaultLayout();
 const hidden=defaults.map(c=>c.id==='flow'?{...c,span:6,hidden:true}:c);
 const added=restoreCard(hidden,'flow');
 assert.equal(added.length,hidden.length);
 assert.deepEqual(added.map(c=>c.id),hidden.map(c=>c.id));
 assert.deepEqual(added.find(c=>c.id==='flow'),{id:'flow',span:6,hidden:false});
 assert.equal(restoreCard(added,'flow'),added);
 assert.equal(restoreCard(added,'not-a-card'),added);
});

test('ASN aggregates actual listed groups by number, counts each ASN once, handles Unknown',()=>{
 const result=summarizeAsn([
  {asn:64512,isp:'Test organisation',total_bytes:120},
  {asn:'64512',isp:'Small alternate label',total_bytes:30},
  {asn:64513,isp:'Unknown',total_bytes:800},
  {asn:0,isp:'Unknown',total_bytes:90},
  {asn:null,total_bytes:10},
  {asn:'not-an-asn',total_bytes:20},
 ]);
 assert.equal(result.knownCount,2);
 assert.deepEqual(result.entries,[{asn:64513,isp:'Unknown organisation',totalBytes:800},{asn:64512,isp:'Test organisation',totalBytes:150}]);
 assert.equal(result.unknownBytes,120);
 assert.equal(result.unknownGroups,3);
 assert.equal(result.groupCount,6);
});

test('no GeoIP mapping does not invent an ASN',()=>{
 for(const data of [null,[],[{asn:0,total_bytes:100},{asn:-1,total_bytes:25},{asn:4294967296,total_bytes:5}]]){
  const result=summarizeAsn(data);
  assert.equal(result.knownCount,0);
  assert.deepEqual(result.entries,[]);
 }
});

test('ASN usage combines delivered and HIT/MISS metrics using actual grouped bytes, not distinct clients',()=>{
 const rows=aggregateAsnUsage([
  {asn:123,isp:'ISP A',total_bytes:1000,hit_bytes:800,miss_bytes:200,other_bytes:0,requests:10,unique_ips:3},
  {asn:123,isp:'ISP A',total_bytes:500,hit_bytes:100,miss_bytes:300,other_bytes:100,requests:4,unique_ips:3},
  {asn:456,isp:'ISP B',total_bytes:200,hit_bytes:0,miss_bytes:200,other_bytes:0,requests:1},
  {asn:0,isp:'Unknown',total_bytes:50,hit_bytes:10,miss_bytes:40,other_bytes:0,requests:1},
 ]);
 assert.equal(rows.knownCount,2);
 assert.equal(rows.groupCount,4);
 assert.deepEqual(rows.entries[0],{asn:123,groupCount:2,total_bytes:1500,hit_bytes:900,miss_bytes:500,other_bytes:100,requests:14,provider:'ISP A'});
 assert.equal(rows.entries.find(row=>row.asn===0).provider,'Unknown / unmapped');
 assert.ok(!('unique_ips' in rows.entries[0]));
 assert.deepEqual(filterAsnUsage(rows.entries,{mapping:'known'}).map(r=>r.asn),[123,456]);
 assert.deepEqual(filterAsnUsage(rows.entries,{mapping:'unknown'}).map(r=>r.asn),[0]);
 assert.deepEqual(filterAsnUsage(rows.entries,{search:'as456'}).map(r=>r.asn),[456]);
 assert.deepEqual(filterAsnUsage(rows.entries,{search:'ISP A'}).map(r=>r.asn),[123]);
 assert.deepEqual(filterAsnUsage(rows.entries,{mapping:'known',sortKey:'asn',direction:1}).map(r=>r.asn),[123,456]);
});

test('missing ASN metrics remain unavailable, not fabricated zeros',()=>{
 const {entries}=aggregateAsnUsage([{asn:123,total_bytes:100,hit_bytes:60},{asn:123,total_bytes:50}]);
 assert.equal(entries[0].total_bytes,150);
 assert.equal(entries[0].hit_bytes,null);
 assert.equal(entries[0].miss_bytes,null);
});
