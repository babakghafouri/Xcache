from backend.geo_local import LocalGeo, summarize


def test_private_and_shared_are_not_mapped(tmp_path):
    provider = LocalGeo(tmp_path)
    for ip in ('10.0.0.1', '100.64.1.1', 'fd00::1', '::ffff:100.64.1.2'):
        row = summarize([dict(client_ip=ip, country='US', asn=1)], provider)[0]
        assert row['country'] == 'Unknown' and not row['asn']
        assert row['network_type'] != 'public'


def test_historical_unknown_and_aggregation(tmp_path):
    provider = LocalGeo(tmp_path)

    class City:
        def get_with_prefix_len(self, ip):
            return {'country': {'iso_code': 'IR'}}, 24

    provider.readers['City'] = City()
    rows = summarize([dict(client_ip=ip, total_bytes=50, hit_bytes=20,
                           country='Unknown', requests=2, hit_requests=1)
                      for ip in ('8.8.8.8', '2606:4700:4700::1111')], provider)
    assert len(rows) == 1
    assert rows[0]['country'] == 'IR'
    assert rows[0]['unique_ips'] == 2
    assert rows[0]['byte_hit_ratio'] == 40
    assert rows[0]['request_hit_ratio'] == 50
    assert 'client_ip' not in rows[0]
