import os
COLUMNS = ('ts','event_id','ingest_seq','cache_id','client_ip','subnet','method','path',
           'http_status','bytes','cache_status','host','service','country','region','city',
           'asn','isp','request_time')
def connect():
    import clickhouse_connect
    return clickhouse_connect.get_client(host=os.getenv('CH_HOST','clickhouse'),
        username=os.getenv('CH_USER','analytics'), password=os.environ['CH_PASSWORD'],
        database=os.getenv('CH_DATABASE','analytics'), connect_timeout=5,
        send_receive_timeout=25, autogenerate_session_id=False)
