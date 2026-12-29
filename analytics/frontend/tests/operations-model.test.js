import test from 'node:test';
import assert from 'node:assert/strict';
import {componentStatus,operationComponents,summarizeOperations,jobStatus,operationLabels} from '../src/operationsModel.js';

test('component states preserve the observed status with accessible label and requested color class',()=>{
 for(const [raw,tone,label] of [
  ['running','running','Running'],['active','active','Active'],['failed','danger','Failed'],
  ['inactive','danger','Stopped (inactive)'],['exited','danger','Stopped (exited)'],
  ['activating','transition','Activating'],['starting','transition','Starting'],['unknown','neutral','Unknown'],
  ['missing','neutral','Not detected'],['__proto__','neutral','Unknown'],
 ]){
  assert.equal(componentStatus(raw).tone,tone);
  assert.equal(componentStatus(raw).label,label);
  assert.ok(componentStatus(raw).icon);
 }
});

test('maintenance uses XCache display names but preserves the only allowed restart identifiers',()=>{
 const result=operationComponents({
  units:{'xcache-lancache.service':'active','xcache-analytics.service':'activating','xcache-autotune.service':'unknown'},
  containers:{lancache:'running','lancache-analytics-collector-1':'running','lancache-analytics-backend-1':'failed','lancache-analytics-frontend-1':'exited','lancache-analytics-clickhouse-1':'missing'},
  restart_targets:['lancache','collector','analytics'],
 });
 assert.equal(result.units[0].target,'lancache'); // Actual API identifier, not branding alias.
 assert.equal(operationLabels[result.units[0].target],'XCache');
 assert.equal(result.containers.find(row=>row.id==='lancache').target,null); // No duplicate cache restart.
 assert.equal(result.containers.find(row=>row.id.includes('collector')).target,'collector');
 assert.equal(result.containers.find(row=>row.id.includes('backend')).target,null); // Not approved by agent.
 assert.deepEqual(summarizeOperations(result).map(row=>[row.tone,row.count]),[
  ['running',2],['active',1],['danger',2],['transition',1],['neutral',2],
 ]);
 assert.equal(jobStatus('succeeded').label,'Succeeded');
 assert.equal(jobStatus('reboot_requested').tone,'transition');
 assert.equal(jobStatus('failed').tone,'danger');
});
