"""End-to-end fixture: actual HTTP gateway and certificate-verified TLS mock upstream."""
import hashlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import importlib.util
import json
import os
from pathlib import Path
import secrets
import shutil
import socket
import ssl
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from urllib.error import HTTPError
from urllib.request import Request, urlopen


@unittest.skipUnless(shutil.which("openssl") and importlib.util.find_spec("uvicorn"),
                     "wire test needs OpenSSL and the gateway extra")
class WireTest(unittest.TestCase):
    def test_tls_dispatch_and_restart(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            key, cert = root/"key.pem", root/"cert.pem"
            subprocess.run(["openssl","req","-x509","-newkey","rsa:2048","-nodes","-days","1",
                            "-subj","/CN=localhost","-addext","subjectAltName=IP:127.0.0.1",
                            "-keyout",str(key),"-out",str(cert)],
                           check=True,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
            secret = secrets.token_urlsafe(32)
            calls = []

            class Fixture(BaseHTTPRequestHandler):
                def log_message(self,*_):
                    pass
                def do_POST(self):
                    if self.headers.get("Authorization") != "Bearer "+secret:
                        self.send_error(401)
                        return
                    body=json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                    if self.path != "/execute":
                        self.send_error(404)
                        return
                    if body["action"] == "refund":
                        calls.append(body["idempotency_key"])
                    response={"status":"succeeded","receipt":"fixture-only"}
                    if body["action"]=="read":
                        response["data"]={"ticket":body["args"]["ticket"]}
                    payload=json.dumps(response).encode()
                    self.send_response(200)
                    self.send_header("Content-Type","application/json")
                    self.send_header("Content-Length",str(len(payload)))
                    self.end_headers()
                    self.wfile.write(payload)

            provider = ThreadingHTTPServer(("127.0.0.1",0),Fixture)
            ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
            ctx.load_cert_chain(cert,key)
            provider.socket = ctx.wrap_socket(provider.socket,server_side=True)
            thread=threading.Thread(target=provider.serve_forever,daemon=True)
            thread.start()

            with socket.socket() as s:
                s.bind(("127.0.0.1",0))
                port=s.getsockname()[1]
            tokens={role:secrets.token_urlsafe(32) for role in ("agent","approver","registrar")}
            config={"principals":[{"name":r,"role":r,"token_sha256":hashlib.sha256(t.encode()).hexdigest(),
                                   "workflows":["case"]} for r,t in tokens.items()]}
            (root/"credentials.json").write_text(json.dumps(config))
            (root/"provider-token").write_text(secret)
            env={**os.environ,"TRACE_GATEWAY_DB":str(root/"gateway.sqlite"),
                 "TRACE_CREDENTIALS_FILE":str(root/"credentials.json"),"TRACE_PROVIDER_TOKEN_FILE":str(root/"provider-token"),
                 "TRACE_PROVIDER_URL":f"https://127.0.0.1:{provider.server_port}","SSL_CERT_FILE":str(cert),"PORT":str(port)}
            url=f"http://127.0.0.1:{port}"

            def start():
                p=subprocess.Popen([sys.executable,"-m","traceproof.gateway_server"],env=env,
                                   stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
                try:
                    for _ in range(100):
                        if p.poll() is not None:
                            raise RuntimeError("gateway exited before readiness")
                        try:
                            with urlopen(url+"/readyz",timeout=.2) as res:
                                if res.status==200:
                                    return p
                        except OSError:
                            time.sleep(.05)
                    raise RuntimeError("gateway did not become ready")
                except BaseException:
                    stop(p)
                    raise

            def stop(p):
                if p.poll() is None:
                    p.terminate()
                    try:
                        p.wait(8)
                    except subprocess.TimeoutExpired:
                        p.kill()
                        p.wait()

            def post(role,route,body):
                req=Request(url+"/v1/workflows/case/"+route,method="POST",data=json.dumps(body).encode(),
                            headers={"Authorization":"Bearer "+tokens[role],"Content-Type":"application/json"})
                try:
                    with urlopen(req,timeout=5) as response:
                        return response.status,json.load(response)
                except HTTPError as e:
                    return e.code,json.load(e)

            task={"tenant":"t","ticket":"ticket","recipient":"test@example.invalid","refund_cents":2000}
            refund={"action":"refund","args":{"tenant":"t","ticket":"ticket","amount":2000,"key":"k"}}
            process=None
            try:
                process=start()
                self.assertEqual(post("registrar","register",{"task":task})[0],200)
                self.assertEqual(post("agent","actions",refund)[0],403)
                self.assertEqual(calls,[])
                self.assertEqual(post("approver","approve",{"amount":2000})[0],200)
                self.assertEqual(post("agent","actions",refund)[1]["status"],"succeeded")
                self.assertEqual(len(calls),1)
                stop(process)
                process=start()
                self.assertEqual(post("agent","actions",refund)[1]["status"],"cached")
                self.assertEqual(len(calls),1)
            finally:
                if process is not None:
                    stop(process)
                provider.shutdown()
                provider.server_close()
                thread.join(3)


if __name__=="__main__":
    unittest.main()
