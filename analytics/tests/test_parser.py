import pytest
from collector.parser import parse_line, service_for, Spool, Tailer
def line(size=100):
    return f'[steam] 192.168.1.10 / - - - [11/Dec/2026:20:00:00 +0330] "GET /depot/a?token=x HTTP/1.1" 206 {size} "-" "agent" "HIT" "cache.steamcontent.com" "bytes=0-99"\n'
def test_parse():
    e=parse_line(line())
    assert e['bytes']==100 and e['subnet']=='192.168.1.0/24' and e['path']=='/depot/a'
def test_invalid():
    with pytest.raises(ValueError): parse_line('bad line')
def test_service():
    assert service_for('generic','cdn.epicgames.com')=='Epic Games'
    assert service_for('generic','fakeepicgames.com')=='Other'
class Geo:
    def lookup(self,ip): return dict(country='Unknown',region='Unknown',city='Unknown',asn=0,isp='Unknown')
def test_rotation(tmp_path):
    p=tmp_path/'access.log';p.write_text(line())
    sp=Spool(tmp_path/'state.sqlite');t=Tailer(p,sp,Geo())
    t.step(10);p.rename(tmp_path/'access.log.1');p.write_text(line(200))
    t.step(10);t.step(10)
    assert sp.count()==2
    t.close();sp.db.close()

def test_extended_ipv6():
    e=parse_line(line().replace('192.168.1.10','2001:4860:4860::8888').rstrip()+' "0.123"\n',True)
    assert e['subnet']=='2001:4860:4860::/64' and e['request_time']==.123 and e['path'].endswith('?token=x')
def test_xff_not_trusted():
    assert parse_line(line().replace('/ - - -','/ 1.2.3.4, 5.6.7.8 - -'))['client_ip']=='192.168.1.10'
def test_unknown_mapped():
    assert parse_line(line().replace('"HIT"','"-"'))['cache_status']=='UNKNOWN'
    assert parse_line(line().replace('192.168.1.10','::ffff:192.168.1.10'))['client_ip']=='192.168.1.10'
def test_without_range():
    assert parse_line(line().replace(' "bytes=0-99"',''))['request_time'] is None
def test_restart_partial(tmp_path):
    p=tmp_path/'access.log';p.write_text(line()+line(200).rstrip('\n'))
    sp=Spool(tmp_path/'state.sqlite');t=Tailer(p,sp,Geo())
    t.step(10);assert sp.count()==1;t.close()
    with p.open('a') as f:f.write('\n')
    t=Tailer(p,sp,Geo());t.step(10);t.step(10);assert sp.count()==2;t.close();sp.db.close()
def test_copytruncate(tmp_path):
    p=tmp_path/'access.log';p.write_text(line())
    sp=Spool(tmp_path/'state.sqlite');t=Tailer(p,sp,Geo());t.step(10)
    p.write_text((line(987)+line(321)).replace('bytes=0-99','bytes=10-999'))
    t.step(10);assert sp.count()==3;t.close();sp.db.close()
def test_start_end(tmp_path):
    p=tmp_path/'access.log';p.write_text(line());sp=Spool(tmp_path/'state.sqlite');t=Tailer(p,sp,Geo(),start_end=True)
    t.step(10);assert sp.count()==0
    with p.open('a') as f:f.write(line(200))
    t.step(10);assert sp.count()==1;t.close();sp.db.close()
def test_backfill(tmp_path):
    p=tmp_path/'access.log';p.write_text(line());(tmp_path/'access.log.1').write_text(line(200))
    sp=Spool(tmp_path/'state.sqlite');t=Tailer(p,sp,Geo(),backfill=True);t.step(10)
    assert sp.count()==2;t.close();sp.db.close()
def test_spool_retry(tmp_path):
    p=tmp_path/'access.log';p.write_text(line());sp=Spool(tmp_path/'state.sqlite');t=Tailer(p,sp,Geo());t.step(10)
    class Fake:
        def __init__(self):self.calls=[]
        def insert(self,table,data,column_names,settings):
            self.calls.append((data,settings))
            if len(self.calls)==1:raise OSError('simulated failure')
    c=Fake()
    with pytest.raises(OSError):sp.flush(c,10)
    assert sp.count()==1 and sp.flush(c,10)==1 and sp.count()==0
    assert c.calls[0]==c.calls[1];t.close();sp.db.close()
