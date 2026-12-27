import test from 'node:test';
import assert from 'node:assert/strict';
import {trafficTotals,deliveredSavings,trafficNodes,freshPoint,pressure,observedRates,capacityStatus} from '../src/insightsModel.js';

const row={total_bytes:1000,hit_bytes:600,miss_bytes:300,other_bytes:100,requests:12};
const now=Date.parse('2026-12-27T00:00:20Z');
const at=(seconds,value,key='cpu_pct')=>({ts:new Date(now+seconds*1000).toISOString(),[key]:value});
const status=(points,current=points.at(-1),connection='connected')=>({connection,loading:false,error:'',data:{available:true,points,current}});

test('local delivery and exact range, no invented ISP metric or forecast',()=>{
 const data=deliveredSavings({...row,start:'2026-12-27T00:00:00Z',end:'2026-12-27T00:01:00Z'});
 assert.equal(data.hit,600);assert.equal(data.hitShare,60);assert.equal(data.averageHitBps,80);
 assert.equal(data.duration,60);assert.equal(data.forecast,undefined);assert.equal(data.ispShare,undefined);
 assert.equal(deliveredSavings(row).averageHitBps,null);
});
test('missing counters, inconsistent counters and empty ranges stay explicit',()=>{
 assert.equal(trafficTotals({...row,hit_bytes:null}).hit,null);
 assert.equal(trafficTotals({...row,other_bytes:99}).hitShare,null);
 assert.equal(trafficTotals({...row,total_bytes:null}),null);
 const empty=deliveredSavings({total_bytes:0,hit_bytes:0,miss_bytes:0,other_bytes:0,requests:0,start:'2026-12-27T00:00:00Z',end:'2026-12-27T00:01:00Z'});
 assert.equal(empty.hitShare,null);assert.equal(empty.averageHitBps,0);
});
test('map shows actual observed ranked service/domain groups including Unknown',()=>{
 const nodes=trafficNodes([{...row,service:'Steam'},{...row,service:'',total_bytes:20,hit_bytes:5,miss_bytes:5,other_bytes:10},{...row,service:'bad',total_bytes:null}],'service');
 assert.deepEqual(nodes.map(r=>r.name),['Steam','Unknown']);
 assert.equal(nodes[1].hitShare,25);assert.equal(nodes[1].rawName,'');
 assert.equal(trafficNodes([{...row,host:'updates.example'}],'host',1)[0].name,'updates.example');
});
test('only fresh connected telemetry is diagnostic; pause/stale/error are Unknown',()=>{
 const s=status([at(0,20)]);
 assert.equal(freshPoint(s,now).cpu_pct,20);
 assert.equal(freshPoint(s,now+11000),null);
 assert.equal(freshPoint(s,now,false),null);
 assert.equal(freshPoint({...s,error:'offline'},now),null);
 assert.equal(freshPoint({...s,connection:'reconnecting'},now),null);
 assert.equal(pressure(s,'iowait_pct',10,now).label,'Unknown');
});
test('high readings only become sustained with ten seconds of continuous valid samples',()=>{
 const high=Array.from({length:11},(_,i)=>at(i-10,90));
 assert.equal(pressure(status(high),'cpu_pct',85,now).label,'Sustained pressure');
 assert.equal(pressure(status(high.slice(1)),'cpu_pct',85,now).label,'High sample · observing');
 assert.equal(pressure(status(high.filter((p,i)=>![4,5,6].includes(i))),'cpu_pct',85,now).label,'High sample · observing');
 assert.equal(pressure(status(high.map((p,i)=>i===4?{...p,cpu_pct:null}:p)),'cpu_pct',85,now).label,'High sample · observing');
 assert.equal(pressure(status([at(0,40)]),'cpu_pct',85,now).label,'Below threshold');
 assert.equal(pressure(status([at(0,110)]),'cpu_pct',85,now).label,'Unknown');
});
test('network no measured load is distinct from missing rates; capacity is a separate measurement',()=>{
 const net=values=>status([{ts:new Date(now).toISOString(),rx_bps:values[0],tx_bps:values[1]}]);
 assert.equal(observedRates(net([0,0]),['rx_bps','tx_bps'],now).label,'No measured load');
 assert.equal(observedRates(net([0,null]),['rx_bps','tx_bps'],now).label,'Unknown');
 assert.equal(observedRates(net([100,0]),['rx_bps','tx_bps'],now).label,'Rates observed');
 assert.equal(capacityStatus({data:{available:true,used_pct:98}}).label,'Low free space');
 assert.equal(capacityStatus({data:{available:false,used_pct:0}}).label,'Unknown');
});
