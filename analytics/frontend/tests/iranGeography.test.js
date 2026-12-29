import test from 'node:test';
import assert from 'node:assert/strict';
import {provinces,provinceFor,summarizeIran,intensity} from '../src/iranGeography.js';
import {iranProvincePaths} from '../src/IranProvincePaths.js';

const row=(region,city,total_bytes,unique_ips,extra={})=>({country:'IR',network_type:'public',region,city,total_bytes,unique_ips,...extra});
test('all 31 distinct reference province geometries have explicit English and Persian names',()=>{
 assert.equal(provinces.length,31);
 assert.equal(Object.keys(iranProvincePaths).length,31);
 assert.equal(new Set(provinces.map(p=>p.id)).size,31);
 for(const p of provinces){
  assert.match(iranProvincePaths[p.id],/^M[\d.-]+,[\d.-]+L/);
  assert.equal(provinceFor(row(p.name,'Unknown',0,0)),p.id);
  assert.equal(provinceFor(row(p.fa,'Unknown',0,0)),p.id);
 }
});
test('explicit normalized region names are recognized, never infer from city or ASN',()=>{
 for(const r of ['Ostān-e Golestān','Golestan Province','استان گلستان'])assert.equal(provinceFor(row(r,'Gorgan',1,1)),'IR-27');
 assert.equal(provinceFor(row('Unknown','Gorgan',1,1,{asn:64512})),null);
 assert.equal(provinceFor(row('Khorasan','Mashhad',1,1)),null); // old undivided region is ambiguous
 assert.equal(provinceFor(row('Tehran','Tehran',1,1,{country:'US'})),null);
 assert.equal(provinceFor(row('Tehran','Tehran',1,1,{network_type:'cgnat'})),null);
 assert.equal(provinceFor(row('IR-07','Tehran',1,1)),null); // geometry ID not a verified source subdivision code
});
test('counts and bytes are disjoint, unknowns preserved, observed city groups aggregate',()=>{
 const rows=[
 row('Golestan','Gorgan',900,4,{asn:64512,limited:true}), row('گلستان','Gorgan',100,1,{asn:64513}),
 row('Golestan','Unknown',50,2),row('Unknown','Gorgan',200,3),
 row('Golestan','Gorgan',300,4,{network_type:'cgnat'}),row('Unknown','Unknown',400,5,{country:'Unknown'}),
 row('New York','New York',500,6,{country:'US'})
 ];
 const {entries,totals,limited}=summarizeIran(rows);
 assert.equal(limited,true);
 assert.deepEqual(totals,{mapped:{total_bytes:1050,unique_ips:7},unknownProvince:{total_bytes:200,unique_ips:3},unknownCountry:{total_bytes:400,unique_ips:5},otherCountries:{total_bytes:500,unique_ips:6},nonPublic:{total_bytes:300,unique_ips:4}});
 const golestan=entries.find(p=>p.id==='IR-27');
 assert.equal(golestan.total_bytes,1050);
 assert.equal(golestan.unique_ips,7);
 assert.deepEqual(golestan.cities,[{name:'Gorgan',total_bytes:1000,unique_ips:5,unknown:false},{name:'Unknown city',total_bytes:50,unique_ips:2,unknown:true}]);
 assert.equal(entries.find(p=>p.id==='IR-07').unique_ips,0);
 assert.equal(Object.values(totals).reduce((sum,r)=>sum+r.total_bytes,0),rows.reduce((sum,r)=>sum+r.total_bytes,0));
 assert.equal(Object.values(totals).reduce((sum,r)=>sum+r.unique_ips,0),rows.reduce((sum,r)=>sum+r.unique_ips,0));
});
test('empty map and non-positive values cannot invent observed traffic',()=>{
 const empty=summarizeIran([]);
 assert.equal(empty.entries.length,31);
 assert.ok(empty.entries.every(p=>p.total_bytes===0&&p.unique_ips===0));
 assert.equal(intensity(0,0),0);
 assert.equal(intensity(1,100),1);
 assert.equal(intensity(100,100),5);
 const invalid=summarizeIran([row('Tehran','',Infinity,-4)]);
 assert.deepEqual(invalid.totals.mapped,{total_bytes:0,unique_ips:0});
});
