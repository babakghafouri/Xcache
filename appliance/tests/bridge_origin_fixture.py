#!/usr/bin/env python3
"""Disposable TEST-NET DNS and HTTP/TLS origin, used only by bridge CI."""
import http.server
import socket
import ssl
import struct
import sys
import threading

ORIGIN = "192.0.2.2"
HOST = "192.0.2.1"
PAYLOAD = b"XCache disposable bridge fixture\n" * 256


class Handler(http.server.BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    def do_GET(self):
        import re
        data=PAYLOAD
        range_header=self.headers.get("Range","")
        match=re.fullmatch(r"bytes=(\d+)-(\d*)",range_header)
        if match:
            start=int(match.group(1)); end=min(len(data)-1,int(match.group(2)) if match.group(2) else len(data)-1)
            if start> end:
                self.send_error(416);return
            self.send_response(206);self.send_header("Content-Range",f"bytes {start}-{end}/{len(data)}")
            data=data[start:end+1]
        else:
            self.send_response(200)
        self.send_header("Content-Length",str(len(data))); self.send_header("Cache-Control","public, max-age=3600")
        self.send_header("Content-Type","application/octet-stream");self.send_header("ETag",'"xcache-fixture"')
        self.end_headers();self.wfile.write(data)
    def log_message(self,*args): pass


def dns():
    sock=socket.socket(socket.AF_INET,socket.SOCK_DGRAM);sock.bind((HOST,53))
    while True:
        data,peer=sock.recvfrom(4096)
        try:
            if len(data)<17:continue
            qid,flags,qd,_,_,_=struct.unpack("!6H",data[:12])
            if qd!=1:continue
            offset=12;labels=[]
            while data[offset]:
                n=data[offset];offset+=1
                if n>63:raise ValueError()
                labels.append(data[offset:offset+n].decode("ascii").lower());offset+=n
            offset+=1
            typ,cls=struct.unpack("!HH",data[offset:offset+4]);end=offset+4
            name=".".join(labels)
            ip={"archive.ubuntu.com":ORIGIN,"fixture.tls.example":ORIGIN,"self.fixture.example":HOST}.get(name)
            if not ip:
                # Forward ordinary image startup DNS (cache-domain source)
                # via the CI VM's existing resolver, not the synthetic origin.
                names=[]
                with open("/etc/resolv.conf") as f:
                    names=[line.split()[1] for line in f if line.startswith("nameserver ") and len(line.split())>=2]
                for address in names:
                    try:
                        family=socket.AF_INET6 if ":" in address else socket.AF_INET
                        with socket.socket(family,socket.SOCK_DGRAM) as upstream:
                            upstream.settimeout(2)
                            upstream.sendto(data,(address,53));reply,_=upstream.recvfrom(4096)
                        sock.sendto(reply,peer);break
                    except OSError:
                        continue
                continue
            answer=b""
            if ip and typ==1 and cls==1:
                answer=b"\xc0\x0c"+struct.pack("!HHIH",1,1,0,4)+socket.inet_aton(ip)
            code=0 if ip else 3
            header=struct.pack("!6H",qid,0x8180|code,1,1 if answer else 0,0,0)
            sock.sendto(header+data[12:end]+answer,peer)
        except (ValueError,UnicodeError,IndexError,struct.error):
            continue


def main():
    if sys.argv[1:]==["--dns"]:
        dns();return
    server=http.server.ThreadingHTTPServer((ORIGIN,80),Handler)
    tls=http.server.ThreadingHTTPServer((ORIGIN,443),Handler)
    context=ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER);context.load_cert_chain(sys.argv[1],sys.argv[2])
    tls.socket=context.wrap_socket(tls.socket,server_side=True)
    threading.Thread(target=tls.serve_forever,daemon=True).start()
    server.serve_forever()


if __name__=="__main__":main()
