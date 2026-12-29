import test from 'node:test';
import assert from 'node:assert/strict';
import {fetchBackupArchive} from '../src/api.js';
const id='b'.repeat(32);
const zip=Buffer.from('UEsDBBQAAAAIAAAAIVwEbyxINgAAADYAAAANAAAAbWFuaWZlc3QuanNvbqtWKk7OSM1NVLIy1AEy8wtSlayUkvPz0jLTS4sSSzLz83Tz83IqFUpSi0sU0jIrSkqLUpVqAVBLAQIUAxQAAAAIAAAAIVwEbyxINgAAADYAAAANAAAAAAAAAAAAAACAAQAAAABtYW5pZmVzdC5qc29uUEsFBgAAAAABAAEAOwAAAGEAAAAAAA==','base64');

test('explicit backup download fetches one authenticated same-origin ZIP and uses a safe filename',async()=>{
 let calls=0;
 const {blob,filename}=await fetchBackupArchive(id,async(url,options)=>{
  calls++;
  assert.equal(url,'/api/appliance/backups/'+id);
  assert.equal(options.credentials,'same-origin');
  assert.equal(options.cache,'no-store');
  assert.equal(options.headers.Accept,'application/zip');
  return new Response(zip,{headers:{'Content-Type':'application/zip','Content-Length':String(zip.length)}});
 });
 assert.equal(calls,1);
 assert.equal(filename,'xcache-config-'+id+'.zip');
 assert.deepEqual(Buffer.from(await blob.arrayBuffer()),zip);
});

test('reject invalid ID, HTTP/proxy errors, invalid MIME, bad signature and archive limits',async()=>{
 await assert.rejects(fetchBackupArchive('../.env',async()=>assert.fail('Must not fetch invalid ID')),/Invalid backup ID/);
 for(const [response,error] of [
  [new Response('no',{status:401}),/HTTP 401/],
  [new Response('<html>login</html>',{headers:{'Content-Type':'text/html'}}),/not return a ZIP/],
  [new Response('not-a-zip',{headers:{'Content-Type':'application/zip'}}),/invalid ZIP signature/],
  [new Response('',{headers:{'Content-Type':'application/zip'}}),/invalid archive size/],
  [new Response(zip,{headers:{'Content-Type':'application/zip','Content-Length':String(2*1024*1024+1)}}),/exceeds 2 MiB/],
  [new Response(Buffer.alloc(2*1024*1024+1),{headers:{'Content-Type':'application/zip'}}),/invalid archive size/],
 ]){
  await assert.rejects(fetchBackupArchive(id,async()=>response),error);
 }
});
