"""Local acceptance checks with a fresh temporary database and fictional identities."""
import concurrent.futures
import http.cookiejar
import importlib
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from fractions import Fraction

from policy import MASTER, STAGES, decide

class Client:
    def __init__(self,base):
        self.base=base
        self.opener=urllib.request.build_opener(urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()))
        self.csrf=""
    def request(self,path,data=None,expected=200):
        headers={"Content-Type":"application/json","X-CSRF-Token":self.csrf} if data is not None else {}
        req=urllib.request.Request(self.base+path,data=json.dumps(data).encode() if data is not None else None,headers=headers)
        try: response=self.opener.open(req,timeout=10)
        except urllib.error.HTTPError as err: response=err
        with response:
            content=response.read()
            assert response.status==expected,(path,response.status,expected,content[:500])
            return json.loads(content) if content and response.headers.get("Content-Type","").startswith("application/json") else content
    def login(self,email,password):
        self.csrf=self.request("/api/login",{"email":email,"password":password})["csrf"]

def checks(base,app):
    assert decide(1,{"stage":85},True,True)["result"]=="competency"
    assert decide(1,{"stage":Fraction("84.99")},True,True)["result"]=="participation"
    assert decide(1,{"stage":Fraction("84.999")},True,True)["result"]=="participation"
    assert decide(6,{k:100 for k in MASTER}|{"capstone":79},True,True)["result"]=="participation"
    assert decide(6,{k:100 for k in MASTER}|{"concepts":69},True,True)["result"]=="participation"
    assert decide(6,{k:100 for k in MASTER},False,True)["result"]=="participation"
    assert decide(6,{k:100 for k in MASTER},True,True)["result"]=="competency"
    password="fictional-long-test-pass"
    with app.tx(True) as db:
        for name,role in [("Admin","admin"),("Alice","learner"),("Bob","learner"),("Examiner","examiner")]:
            db.execute("INSERT INTO users(email,name,role,password) VALUES(?,?,?,?)",(name.lower()+"@example.test",name,role,app.password_hash(password)))
        db.execute("UPDATE questions SET status='approved',evidence='Fictional QA only'")
        for stage in range(1,7):
            cfg=app.DEFAULT[stage].copy();cfg["wait_hours"]=0
            db.execute("UPDATE configs SET data=? WHERE stage=?",(app.encode(cfg),stage))
    admin,alice,bob,examiner=(Client(base) for _ in range(4))
    for client,name in [(admin,"admin"),(alice,"alice"),(bob,"bob"),(examiner,"examiner")]:
        client.login(name+"@example.test",password)
    def grant(uid,stage,modules):
        for module in modules:
            admin.request("/api/admin/action/completion",{"learner":uid,"stage":stage,"module":module,"reference":"Synthetic completion ledger"})
    def start(client,stage):
        return client.request(f"/api/start/{stage}",{})
    def solve(client,attempt,success=True,critical=True):
        aid=attempt["id"]
        assert all("answer" not in q and "rationale" not in q for q in attempt["questions"])
        with app.tx() as db:
            source=app.decode(db.execute("SELECT snapshot FROM attempts WHERE id=?",(aid,)).fetchone()[0])
        for q in source:
            answer="Worked synthetic analysis for verification." if q["kind"]=="written" else q["answer"]
            if not success and q["kind"]=="single":
                answer=[(answer[0]+1)%len(q["choices"])]
            if not success and q["kind"]=="number": answer="0"
            attempt=client.request("/api/attempt/"+aid,{"qid":q["id"],"answer":answer,"revision":attempt["revision"],"client_score":1000})
        client.request("/api/attempt/"+aid,{"qid":source[0]["id"],"answer":source[0]["answer"],"revision":0},409)
        submitted=client.request("/api/attempt/"+aid,{"revision":attempt["revision"],"submit":True})
        if submitted["state"]=="review":
            form=examiner.request("/api/admin/grade/"+aid)
            examiner.request("/api/admin/grade/"+aid,{item["id"]:{"dimensions":dict.fromkeys(app.DIMENSIONS,4 if success else 1),"passes_critical":critical,"note":"Synthetic examiner feedback."} for item in form})
        return client.request("/api/attempt/"+aid)
    def issue(attempt):
        return admin.request("/api/admin/action/issue",{"id":attempt["id"],"reference":"Synthetic identity check"})["code"]
    alice.request("/api/start/1",{},403)
    grant(2,1,STAGES[1][:1]);alice.request("/api/start/1",{},403)
    for stage,modules in STAGES.items():grant(2,stage,modules)
    grant(3,1,STAGES[1])
    alice.request("/api/start/6",{},403)
    with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
        attempt_a,attempt_b=pool.map(lambda client:start(client,1),(alice,bob))
    assert attempt_a["id"]!=attempt_b["id"]
    assert start(alice,1)["id"]==attempt_a["id"]
    bob.request("/api/attempt/"+attempt_a["id"],expected=404)
    bob.request("/api/admin",expected=403)
    reconnect=Client(base);reconnect.login("alice@example.test",password)
    assert reconnect.request("/api/attempt/"+attempt_a["id"])["id"]==attempt_a["id"]
    invalid=alice.request("/api/attempt/"+attempt_a["id"],{"revision":0,"qid":"another-item","answer":[0]},422)
    with app.tx(True) as db:
        db.execute("UPDATE attempts SET deadline=? WHERE id=?",(app.now()-1,attempt_b["id"]))
    expired=bob.request("/api/attempt/"+attempt_b["id"])
    assert expired["result"]["result"]=="incomplete"
    admin.request("/api/admin/action/issue",{"id":attempt_b["id"],"reference":"Expiry should fail"},409)
    passed=solve(alice,attempt_a)
    assert passed["result"]["result"]=="competency"
    code=issue(passed);assert code.startswith("test-")
    assert issue(passed)==code
    assert bob.request("/api/credential/"+code+"/pdf",expected=404)
    assert alice.request("/api/credential/"+code+"/pdf").startswith(b"%PDF")
    public=Client(base)
    assert public.request("/api/verify/"+code)["name"] is None
    alice.request("/api/credential/"+code+"/privacy",{"show":True})
    assert public.request("/api/verify/"+code)["name"]=="Alice"
    public.request("/api/verify/not-real",expected=404)
    for stage in range(2,6):
        passed=solve(alice,start(alice,stage));assert passed["result"]["result"]=="competency"
        issue(passed)
    master=solve(alice,start(alice,6),critical=False)
    assert master["result"]["display"]=="100.00" and master["result"]["result"]=="participation"
    master_pass=solve(alice,start(alice,6))
    assert master_pass["result"]["result"]=="competency"
    mc=issue(master_pass)
    assert public.request("/api/verify/"+mc)["status"]=="valid"
    admin.request("/api/admin/action/revoke",{"id":code,"reason":"Synthetic revocation."})
    assert public.request("/api/verify/"+code)["status"]=="revoked"
    alice.request("/api/start/6",{},403)
    for i in range(2):
        loss=solve(bob,start(bob,1),success=False)
        assert loss["result"]["result"]=="participation"
        participation=issue(loss)
        assert public.request("/api/verify/"+participation)["kind"]=="participation"
    bob.request("/api/start/1",{},409)
    appeal=bob.request("/api/appeal/"+loss["id"],{"message":"Request independent review of this synthetic result."})
    admin.request("/api/admin/action/resolve-appeal",{"id":appeal["id"],"resolution":"Reviewed with the documented rubric."})
    assert bob.request("/api/appeals")[0]["state"]=="closed"
    assert b"retakes" in admin.request("/api/admin/report")
    assert admin.request("/api/admin/items")
    print("PASS: eligibility, concurrency, reconnect, server deadline, attempt isolation, score gates, examiner review, QR PDF, privacy, issue idempotency, revocation, retakes and appeals.")

def main():
    with tempfile.TemporaryDirectory() as root:
        with socket.socket() as sock:
            sock.bind(("127.0.0.1",0));port=sock.getsockname()[1]
        base=f"http://127.0.0.1:{port}"
        os.environ.update(SFA_MODE="test",SFA_DATABASE=str(Path(root)/"qa.sqlite3"),SFA_PUBLIC_URL=base)
        app=importlib.import_module("app")
        server=subprocess.Popen([sys.executable,"-m","uvicorn","app:app","--host","127.0.0.1","--port",str(port),"--log-level","warning"],cwd=Path(__file__).parent)
        try:
            for _ in range(100):
                try:
                    with urllib.request.urlopen(base,timeout=.25):break
                except OSError:time.sleep(.05)
            checks(base,app)
        finally:
            server.terminate()
            server.wait(timeout=10)
if __name__=="__main__":main()
