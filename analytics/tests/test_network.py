from backend.network import NetworkSampler, parse_netdev, preferred

def test_netdev_and_preference():
    data=parse_netdev("eth0: 100 0 0 0 0 0 0 0 200 0 0 0 0 0 0 0\nveth1: 900 0 0 0 0 0 0 0 900 0 0 0 0 0 0 0")
    assert data=={'eth0':(100,200),'veth1':(900,900)}
    assert preferred(data)=='eth0'

def test_rates_reset_and_interface_removal():
    now=[10]
    s=NetworkSampler(clock=lambda: now[0])
    s.sample({'eth0':(100,200)},10,'a')
    assert s.snapshot()['points']==[]
    now[0]=12
    s.sample({'eth0':(300,600)},12,'b')
    assert s.snapshot()['points']==[{'ts':'b','rx_bps':800,'tx_bps':1600}]
    now[0]=13
    s.sample({'eth0':(1,2)},13,'c')
    assert not s.snapshot()['points']
    now[0]=14
    s.sample({'eth1':(10,20)},14,'d')
    assert s.snapshot('eth0')['interface']=='eth1'

def test_missing_source(tmp_path):
    s=NetworkSampler(str(tmp_path/'missing'))
    s.read()
    assert not s.snapshot()['available']


def test_stale_network_samples_and_recovery():
    now=[10.0]
    s=NetworkSampler(clock=lambda: now[0])
    s.sample({'eth0':(100,200)},now[0],'a')
    now[0]=12.0
    s.sample({'eth0':(300,600)},now[0],'b')
    now[0]=17.0
    assert s.snapshot()['available']
    assert s.snapshot()['points']==[{'ts':'b','rx_bps':800,'tx_bps':1600}]
    now[0]=17.01
    stale=s.snapshot('eth0')
    assert not stale['available']
    assert stale['points']==[] and stale['interfaces']==[]
    assert stale['interface']==''
    s.sample({'eth0':(900,1200)},now[0],'c')
    assert s.snapshot()['available'] and s.snapshot()['points']==[]
    now[0]+=1
    s.sample({'eth0':(1000,1400)},now[0],'d')
    assert s.snapshot()['points']==[{'ts':'d','rx_bps':800,'tx_bps':1600}]
