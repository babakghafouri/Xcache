import test from 'node:test';
import assert from 'node:assert/strict';
import {appendTelemetry} from '../src/telemetryState.js';

test('route/device switch or epoch reset never mixes old measurements',()=>{
 const old={data:{scope:'appliance',interface:'ens192',selection_epoch:1,available:true,
                  current:{ts:'a',rx_bps:100},points:[{ts:'a',rx_bps:100}]}};
 const changed=appendTelemetry(old,{scope:'appliance',interface:'bond0.10',selection_epoch:2,available:true,point:null});
 assert.deepEqual(changed.data.points,[]);assert.equal(changed.data.current,null);
 const next=appendTelemetry(changed,{scope:'appliance',interface:'bond0.10',selection_epoch:2,available:true,point:{ts:'b',rx_bps:2}});
 assert.deepEqual(next.data.points,[{ts:'b',rx_bps:2}]);assert.equal(next.data.current.rx_bps,2);
 const sameDeviceReset=appendTelemetry(next,{scope:'appliance',interface:'bond0.10',selection_epoch:3,available:true,point:null});
 assert.deepEqual(sameDeviceReset.data.points,[]);assert.equal(sameDeviceReset.data.current,null);
 const unavailable=appendTelemetry(next,{scope:'appliance',available:false,interface:'',point:null,error:'Unknown'});
 assert.deepEqual(unavailable.data.points,[]);assert.equal(unavailable.data.current,null);
});
