import argparse
import csv
import hashlib
import hmac
import io
import json
import os
import secrets
import sqlite3
import time
from contextlib import contextmanager
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from fractions import Fraction
from pathlib import Path
from urllib.parse import urlsplit

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, Response
from reportlab.graphics.barcode import qr
from reportlab.graphics.shapes import Drawing
from reportlab.graphics import renderPDF
from reportlab.pdfgen.canvas import Canvas

from bank import BANK
from policy import DEFAULT, DIMENSIONS, MASTER, POLICY_REVISION, STAGES, TITLES, decide

ROOT=Path(__file__).resolve().parent
DB=os.environ.get("SFA_DATABASE",str(ROOT/"certification.sqlite3"))
MODE=os.environ.get("SFA_MODE","production")
PUBLIC=os.environ.get("SFA_PUBLIC_URL","http://localhost:8000").rstrip("/")
if MODE not in {"test","production"} or (MODE=="production" and urlsplit(PUBLIC).scheme!="https"):
    raise RuntimeError("Use an HTTPS SFA_PUBLIC_URL for production or explicit SFA_MODE=test locally")
app=FastAPI(docs_url=None,redoc_url=None,openapi_url=None)
SCHEMA="""
CREATE TABLE IF NOT EXISTS deployment(mode TEXT PRIMARY KEY);
CREATE TABLE IF NOT EXISTS users(id INTEGER PRIMARY KEY,email TEXT UNIQUE,name TEXT NOT NULL,role TEXT NOT NULL,password TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS sessions(token TEXT PRIMARY KEY,user_id INTEGER NOT NULL REFERENCES users(id),csrf TEXT NOT NULL,expires INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS login_limits(bucket TEXT PRIMARY KEY,hits INTEGER NOT NULL,expires INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS completions(user_id INTEGER NOT NULL REFERENCES users(id),stage INTEGER,module TEXT,reference TEXT NOT NULL,PRIMARY KEY(user_id,stage,module));
CREATE TABLE IF NOT EXISTS questions(id TEXT PRIMARY KEY, data TEXT NOT NULL, status TEXT NOT NULL, evidence TEXT);
CREATE TABLE IF NOT EXISTS configs(stage INTEGER PRIMARY KEY,data TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS accommodations(user_id INTEGER NOT NULL REFERENCES users(id),stage INTEGER NOT NULL,extra INTEGER NOT NULL,max_attempts INTEGER,wait_hours INTEGER,reason TEXT NOT NULL,PRIMARY KEY(user_id,stage));
CREATE TABLE IF NOT EXISTS attempts(id TEXT PRIMARY KEY,user_id INTEGER NOT NULL REFERENCES users(id),stage INTEGER NOT NULL,
 state TEXT NOT NULL,started INTEGER NOT NULL,deadline INTEGER NOT NULL,submitted INTEGER,revision INTEGER NOT NULL DEFAULT 0,
 snapshot TEXT NOT NULL,settings TEXT NOT NULL,answers TEXT NOT NULL DEFAULT '{}',grades TEXT NOT NULL DEFAULT '{}',result TEXT);
CREATE UNIQUE INDEX IF NOT EXISTS one_active ON attempts(user_id,stage) WHERE state IN ('active','review');
CREATE TABLE IF NOT EXISTS credentials(code TEXT PRIMARY KEY,attempt_id TEXT UNIQUE NOT NULL REFERENCES attempts(id),user_id INTEGER NOT NULL REFERENCES users(id),
 stage INTEGER NOT NULL,kind TEXT NOT NULL,name TEXT NOT NULL,title TEXT NOT NULL,issued INTEGER NOT NULL,status TEXT NOT NULL,show_name INTEGER NOT NULL DEFAULT 0);
CREATE TABLE IF NOT EXISTS appeals(id TEXT PRIMARY KEY,attempt_id TEXT NOT NULL REFERENCES attempts(id),user_id INTEGER NOT NULL REFERENCES users(id),
 message TEXT NOT NULL,state TEXT NOT NULL,resolution TEXT);
CREATE UNIQUE INDEX IF NOT EXISTS one_open_appeal ON appeals(attempt_id) WHERE state='open';
CREATE TABLE IF NOT EXISTS audit(id INTEGER PRIMARY KEY,at INTEGER,actor INTEGER,action TEXT,target TEXT,details TEXT);
"""

def now(): return int(time.time())
def record(row): return dict(row) if row else None
def encode(value): return json.dumps(value,ensure_ascii=False,separators=(",",":"))
def decode(value): return json.loads(value)
def fail(code,message): raise HTTPException(code,message)
def secret(): return secrets.token_urlsafe(24)
def digest(value): return hashlib.sha256(value.encode()).hexdigest()
def password_hash(value, salt=None):
    salt=salt or secrets.token_hex(16)
    key=hashlib.scrypt(value.encode(),salt=bytes.fromhex(salt),n=2**15,r=8,p=1,maxmem=64*1024*1024)
    return f"{salt}:{key.hex()}"

@contextmanager
def tx(write=False):
    db=sqlite3.connect(DB,timeout=10)
    db.row_factory=sqlite3.Row
    db.execute("PRAGMA foreign_keys=ON")
    try:
        if write: db.execute("BEGIN IMMEDIATE")
        yield db
        db.commit()
    except BaseException:
        db.rollback()
        raise
    finally: db.close()

def initialise():
    with tx() as db:
        db.executescript(SCHEMA)
        db.execute("BEGIN IMMEDIATE")
        saved=db.execute("SELECT mode FROM deployment").fetchone()
        if saved and saved["mode"]!=MODE:
            raise RuntimeError("Test and production databases must be separate")
        if not saved: db.execute("INSERT INTO deployment VALUES(?)",(MODE,))
        for stage,cfg in DEFAULT.items():
            db.execute("INSERT OR IGNORE INTO configs VALUES(?,?)",(stage,encode(cfg)))
        for question in BANK:
            db.execute("INSERT OR IGNORE INTO questions VALUES(?,?,?,NULL)",(question["id"],encode(question),"draft"))
    os.chmod(DB,0o600)

initialise()

def audit(db,user,action,target,details=""):
    db.execute("INSERT INTO audit(at,actor,action,target,details) VALUES(?,?,?,?,?)",(now(),user,action,str(target),details))

def auth(db,req,roles=None):
    token=req.cookies.get("sf_assessment")
    row=db.execute("""SELECT u.id,u.name,u.email,u.role,s.csrf FROM users u JOIN sessions s ON s.user_id=u.id
                       WHERE s.token=? AND s.expires>?""",(digest(token) if token else "",now())).fetchone()
    if not row: fail(401,"Sign in to continue.")
    if roles and row["role"] not in roles: fail(403,"This action requires a different role.")
    if req.method!="GET" and not hmac.compare_digest(req.headers.get("x-csrf-token",""),row["csrf"]):
        fail(403,"Session verification failed.")
    return row

async def body(req):
    raw=await req.body()
    if len(raw)>100_000: fail(413,"Request is too large.")
    try:
        data=json.loads(raw)
    except (ValueError,UnicodeError): fail(400,"Invalid JSON.")
    if not isinstance(data,dict): fail(400,"Expected a JSON object.")
    return data

def require_text(value,max_length):
    if not isinstance(value,str) or not value.strip() or len(value)>max_length: fail(422,"Provide a valid text value.")
    return value.strip()

def int_range(value,lo,hi):
    if type(value) is not int or not lo<=value<=hi: fail(422,f"Expected an integer from {lo} to {hi}.")
    return value

@app.middleware("http")
async def headers(req, call_next):
    if req.method not in {"GET","HEAD"} and req.url.path.startswith("/api/"):
        if req.headers.get("origin") not in {None,PUBLIC} or not req.headers.get("content-type","").startswith("application/json"):
            return Response("Request origin or content type rejected.",403)
        length=req.headers.get("content-length","0")
        if not length.isdecimal() or len(length)>8: return Response("Invalid content length.",400)
        if int(length)>100_000: return Response("Request too large.",413)
    resp=await call_next(req)
    resp.headers["Cache-Control"]="no-store"
    resp.headers["X-Content-Type-Options"]="nosniff"
    resp.headers["X-Frame-Options"]="DENY"
    resp.headers["Referrer-Policy"]="no-referrer"
    resp.headers["Content-Security-Policy"]="default-src 'self'; script-src 'self'; style-src 'self'; object-src 'none'; frame-ancestors 'none'; base-uri 'none'"
    if MODE=="production": resp.headers["Strict-Transport-Security"]="max-age=31536000"
    return resp

@app.get("/")
def home(): return FileResponse(ROOT/"index.html")

@app.get("/assets/{name}")
def assets(name:str):
    if name not in {"app.js","style.css"}: fail(404,"Not found.")
    return FileResponse(ROOT/name)

@app.post("/api/login")
async def login(req:Request):
    payload=await body(req)
    email=require_text(payload.get("email"),200).lower()
    password=require_text(payload.get("password"),160)
    bucket=digest((req.client.host if req.client else "-")+"|"+email)
    with tx(True) as db:
        db.execute("DELETE FROM login_limits WHERE expires<=?",(now(),))
        limit=db.execute("SELECT hits FROM login_limits WHERE bucket=?",(bucket,)).fetchone()
        if limit and limit["hits"]>=8: fail(429,"Wait before trying to sign in again.")
        db.execute("INSERT INTO login_limits VALUES(?,1,?) ON CONFLICT(bucket) DO UPDATE SET hits=hits+1",(bucket,now()+900))
        user=db.execute("SELECT * FROM users WHERE email=?",(email,)).fetchone()
    salt=user["password"].split(":")[0] if user else "0"*32
    candidate=password_hash(password,salt)
    if not user or not hmac.compare_digest(candidate,user["password"]): fail(401,"Sign-in details did not match.")
    token,csrf=secret(),secret()
    with tx(True) as db:
        db.execute("DELETE FROM sessions WHERE expires<=?",(now(),))
        db.execute("DELETE FROM login_limits WHERE bucket=?",(bucket,))
        db.execute("INSERT INTO sessions VALUES(?,?,?,?)",(digest(token),user["id"],csrf,now()+43200))
    from fastapi.responses import JSONResponse
    res=JSONResponse({"name":user["name"],"role":user["role"],"csrf":csrf})
    res.set_cookie("sf_assessment",token,max_age=43200,secure=MODE=="production",httponly=True,samesite="lax")
    return res

@app.post("/api/logout")
def logout(req:Request):
    with tx(True) as db:
        auth(db,req)
        db.execute("DELETE FROM sessions WHERE token=?",(digest(req.cookies["sf_assessment"]),))
    response=Response(status_code=204)
    response.delete_cookie("sf_assessment")
    return response

@app.get("/api/me")
def me(req:Request):
    with tx() as db: return {**dict(auth(db,req)),"mode":MODE}

def eligibility(db,user,stage):
    if stage==6:
        if any(not eligibility(db,user,n)[0] for n in STAGES):
            return False,"All five stages’ learning records must be confirmed."
        passed=db.execute("SELECT COUNT(DISTINCT stage) FROM credentials WHERE user_id=? AND stage<=5 AND kind='competency' AND status='valid'",(user,)).fetchone()[0]
        return passed==5, "Five valid competency certificates are required."
    done={r["module"] for r in db.execute("SELECT module FROM completions WHERE user_id=? AND stage=?",(user,stage))}
    return set(STAGES[stage])<=done,f"{len(done)} / {len(STAGES[stage])} learning modules confirmed."

def settings(db,stage,user):
    cfg=decode(db.execute("SELECT data FROM configs WHERE stage=?",(stage,)).fetchone()["data"])
    accommodation=db.execute("SELECT * FROM accommodations WHERE user_id=? AND stage=?",(user,stage)).fetchone()
    if accommodation:
        cfg["minutes"]+=accommodation["extra"]
        for source,key in [("max_attempts","attempts"),("wait_hours","wait_hours")]:
            if accommodation[source] is not None: cfg[key]=accommodation[source]
    return cfg

def basket(db,stage,cfg):
    rows=[decode(row["data"]) for row in db.execute("SELECT data FROM questions WHERE status='approved'")]
    pool=[q for q in rows if q["stage"]==stage]
    if MODE=="production" and len(pool)<(300 if stage==6 else 100):
        fail(409,"The examiner-approved bank has not reached the required launch size.")
    rng=secrets.SystemRandom()
    rng.shuffle(pool)
    if MODE=="test": chosen=pool
    elif stage==6:
        # Fixed joint distribution: concepts/application/problem solving/architecture/strategy/capstone.
        quotas=((2,0,0,0),(0,2,1,0),(0,2,2,0),(0,1,3,0),(0,0,2,1),(0,0,0,4))
        chosen=[]
        for layer,targets in zip(MASTER,quotas):
            for label,count in zip(("foundational","intermediate","advanced","expert"),targets):
                group=[q for q in pool if q["layer"]==layer and q["difficulty"]==label
                       and (layer!="capstone" or q["kind"]=="written")]
                if len(group)<count: fail(409,"Master bank cannot satisfy the approved blueprint.")
                if layer=="problem_solving" and label=="advanced":
                    group.sort(key=lambda q:not q["critical"])
                chosen.extend(group[:count])
        if not any(q["critical"] for q in chosen): fail(409,"Master form requires critical safety items.")
    else:
        # Draw one item per taught module before drawing additional eligible items.
        chosen=[]
        for module in STAGES[stage]:
            group=[q for q in pool if q["module"]==module]
            if not group: fail(409,"Stage bank does not cover every required module.")
            chosen.append(group[0])
        extras=[q for q in pool if q not in chosen]
        if not any(q["kind"]=="written" for q in chosen):
            written=next((q for q in extras if q["kind"]=="written"),None)
            if not written: fail(409,"Stage form requires a practical written task.")
            chosen.append(written)
            extras.remove(written)
        chosen+=extras[:cfg["draw"]-len(chosen)]
    if not chosen or (stage==6 and {q["layer"] for q in chosen}!=set(MASTER)):
        fail(409,"An approved exam form is not available.")
    result=[]
    for q in chosen:
        q=q.copy()
        if q["kind"] in ("single","multiple","sequence"):
            choices=q["choices"]
            order=list(range(len(choices)))
            rng.shuffle(order)
            q["choices"]=[choices[i] for i in order]
            q["answer"]=[order.index(i) for i in q["answer"]]
        result.append(q)
    return result

def own_attempt(db,user,aid):
    attempt=db.execute("SELECT * FROM attempts WHERE id=? AND user_id=?",(aid,user)).fetchone()
    if not attempt: fail(404,"Attempt not found.")
    return attempt

def public_attempt(attempt):
    q=[]
    for item in decode(attempt["snapshot"]):
        q.append({k:item[k] for k in ("id","prompt","choices","kind","layer")})
    return {"id":attempt["id"],"state":attempt["state"],"stage":attempt["stage"],"revision":attempt["revision"],
            "deadline":attempt["deadline"],"questions":q if attempt["state"]=="active" else [],
            "answers":decode(attempt["answers"]) if attempt["state"]=="active" else {},
            "result":decode(attempt["result"]) if attempt["result"] else None}

def response_value(q,value):
    if q["kind"] in ("written","number"):
        return require_text(value,8000 if q["kind"]=="written" else 40)
    if not isinstance(value,list) or not value or any(type(v) is not int or not 0<=v<len(q["choices"]) for v in value) or len(value)!=len(set(value)):
        fail(422,"Invalid answer selection.")
    if q["kind"]=="single" and len(value)!=1: fail(422,"Choose one answer.")
    if q["kind"]=="sequence" and len(value)!=len(q["choices"]): fail(422,"Order all options.")
    return value

def objective(q,value):
    if value is None: return False
    if q["kind"]=="number":
        try: return Decimal(value)==Decimal(q["answer"])
        except InvalidOperation: return False
    return value==q["answer"] if q["kind"]=="sequence" else set(value)==set(q["answer"])

def finish(db,attempt):
    bank=decode(attempt["snapshot"])
    answers=decode(attempt["answers"])
    grades=decode(attempt["grades"])
    scores={}
    skills={}
    critical=True
    for q in bank:
        value=answers.get(q["id"])
        if q["kind"]=="written":
            if value is not None and q["id"] not in grades:
                db.execute("UPDATE attempts SET state='review' WHERE id=?",(attempt["id"],))
                return
            grade=grades.get(q["id"],{})
            points=Fraction(sum(grade.get("dimensions",{}).values())*100,24)
            ok=grade.get("passes_critical",False)
        else:
            ok=objective(q,value)
            points=Fraction(100 if ok else 0)
        if q["critical"]: critical=critical and ok
        scores.setdefault(q["layer"],[]).append(points)
        skills.setdefault(q["skill"],[]).append(points)
    cfg=decode(attempt["settings"])
    result=decide(attempt["stage"],{k:sum(v)/len(v) for k,v in scores.items()},critical,len(answers)==len(bank),cfg["master_weights"])
    result["competencies"]={k:round(float(sum(v)/len(v)),1) for k,v in skills.items()}
    result["feedback"]=[g["note"] for g in grades.values()]
    result["focus"]=[name for name,value in result["competencies"].items() if value<85]
    db.execute("UPDATE attempts SET state='final',result=? WHERE id=?",(encode(result),attempt["id"]))
    audit(db,attempt["user_id"],"result computed",attempt["id"],result["result"])

def submit(db,attempt):
    db.execute("UPDATE attempts SET submitted=?,state='review' WHERE id=?",(now(),attempt["id"]))
    finish(db,attempt)

def expiry(db,attempt):
    if attempt["state"]=="active" and now()>=attempt["deadline"]:
        submit(db,attempt)
        return own_attempt(db,attempt["user_id"],attempt["id"])
    return attempt

@app.get("/api/dashboard")
def dashboard(req:Request):
    with tx(True) as db:
        u=auth(db,req,{"learner"})
        for a in db.execute("SELECT * FROM attempts WHERE user_id=? AND state='active'",(u["id"],)).fetchall(): expiry(db,a)
        data=[]
        for stage in TITLES:
            ok,note=eligibility(db,u["id"],stage)
            log=[{"id":a["id"],"state":a["state"],"result":decode(a["result"]) if a["result"] else None}
                for a in db.execute("SELECT id,state,result FROM attempts WHERE user_id=? AND stage=? ORDER BY started DESC,id DESC",(u["id"],stage))]
            cfg=settings(db,stage,u["id"])
            data.append({"stage":stage,"title":TITLES[stage],"eligible":ok,"note":note,"attempts":log,
                         "remaining":max(0,cfg["attempts"]-len(log)), "settings":cfg})
        creds=[dict(r) for r in db.execute("SELECT code,title,kind,stage,issued,status,show_name FROM credentials WHERE user_id=? ORDER BY issued DESC",(u["id"],))]
        return {"exams":data,"credentials":creds}

@app.post("/api/start/{stage}")
def start(stage:int,req:Request):
    if stage not in TITLES: fail(404,"Assessment not found.")
    with tx(True) as db:
        u=auth(db,req,{"learner"})
        ok,note=eligibility(db,u["id"],stage)
        if not ok: fail(403,note)
        attempts=db.execute("SELECT * FROM attempts WHERE user_id=? AND stage=? ORDER BY started DESC,id DESC",(u["id"],stage)).fetchall()
        for a in attempts:
            a=expiry(db,a)
            if a["state"]=="active": return public_attempt(a)
            if a["state"]=="review": fail(409,"An attempt is awaiting examiner review.")
            if a["result"] and decode(a["result"])["result"]=="competency":
                fail(409,"Competency has been achieved. Contact the issuer for issuance or credential review.")
        if db.execute("SELECT 1 FROM credentials WHERE user_id=? AND stage=? AND kind='competency' AND status='valid'",(u["id"],stage)).fetchone():
            fail(409,"This competency credential has already been earned.")
        cfg=settings(db,stage,u["id"])
        if len(attempts)>=cfg["attempts"]: fail(409,"Attempt limit reached.")
        if attempts and now()-(attempts[0]["submitted"] or attempts[0]["deadline"])<cfg["wait_hours"]*3600:
            fail(409,"The retake waiting period is active.")
        aid=secret()
        db.execute("INSERT INTO attempts(id,user_id,stage,state,started,deadline,snapshot,settings) VALUES(?,?,?,?,?,?,?,?)",
                   (aid,u["id"],stage,"active",now(),now()+cfg["minutes"]*60,encode(basket(db,stage,cfg)),encode(cfg)))
        audit(db,u["id"],"exam started",aid,POLICY_REVISION)
        return public_attempt(own_attempt(db,u["id"],aid))

@app.get("/api/attempt/{aid}")
def get_attempt(aid:str,req:Request):
    with tx(True) as db:
        u=auth(db,req,{"learner"})
        return public_attempt(expiry(db,own_attempt(db,u["id"],aid)))

@app.post("/api/attempt/{aid}")
async def update(aid:str,req:Request):
    data=await body(req)
    with tx(True) as db:
        u=auth(db,req,{"learner"})
        a=expiry(db,own_attempt(db,u["id"],aid))
        if a["state"]!="active": return public_attempt(a)
        if data.get("revision")!=a["revision"]: fail(409,"Saved state changed. Reload the latest answers before editing.")
        qid=data.get("qid")
        if qid is not None:
            q=next((q for q in decode(a["snapshot"]) if q["id"]==qid),None)
            if not q: fail(422,"This question does not belong to the attempt.")
            answers=decode(a["answers"])
            value=data.get("answer")
            if value is None: answers.pop(qid,None)
            else: answers[qid]=response_value(q,value)
            db.execute("UPDATE attempts SET answers=?,revision=revision+1 WHERE id=?",(encode(answers),aid))
            a=own_attempt(db,u["id"],aid)
        if data.get("submit") is True:
            submit(db,a)
        return public_attempt(own_attempt(db,u["id"],aid))

@app.post("/api/appeal/{aid}")
async def appeal(aid:str,req:Request):
    data=await body(req)
    with tx(True) as db:
        u=auth(db,req,{"learner"})
        a=own_attempt(db,u["id"],aid)
        if a["state"]!="final": fail(409,"Appeals follow a final result.")
        if db.execute("SELECT 1 FROM appeals WHERE attempt_id=? AND state='open'",(aid,)).fetchone(): fail(409,"An appeal is already open.")
        ident=secret()
        db.execute("INSERT INTO appeals VALUES(?,?,?,?,'open',NULL)",(ident,aid,u["id"],require_text(data.get("message"),3000)))
        audit(db,u["id"],"appeal opened",ident)
        return {"id":ident}

@app.get("/api/admin")
def admin(req:Request):
    with tx(True) as db:
        u=auth(db,req,{"admin","examiner"})
        for a in db.execute("SELECT * FROM attempts WHERE state='active' AND deadline<=?",(now(),)).fetchall(): expiry(db,a)
        attempts=[]
        for a in db.execute("SELECT id,user_id,stage,state,result FROM attempts WHERE state IN ('review','final') ORDER BY submitted DESC LIMIT 300"):
            attempts.append({**dict(a),"result":decode(a["result"]) if a["result"] else None})
        return {"users":[dict(r) for r in db.execute("SELECT id,name,role FROM users")],"attempts":attempts,
                "bank":[dict(r) for r in db.execute("SELECT * FROM questions ORDER BY id")],
                "appeals":[dict(r) for r in db.execute("SELECT * FROM appeals ORDER BY rowid DESC")],
                "credentials":[dict(r) for r in db.execute("SELECT code,stage,kind,status,attempt_id FROM credentials")],
                "configs":{r["stage"]:decode(r["data"]) for r in db.execute("SELECT * FROM configs")},
                "analytics":[dict(r) for r in db.execute("""SELECT stage,COUNT(*) attempts,
                  SUM(state='final') completed,SUM(json_extract(result,'$.result')='competency') pass
                  FROM attempts GROUP BY stage""")],
                "audit":[dict(r) for r in db.execute("SELECT * FROM audit ORDER BY id DESC LIMIT 100")] if u["role"]=="admin" else []}

@app.get("/api/admin/grade/{aid}")
def grade_form(aid:str,req:Request):
    with tx() as db:
        auth(db,req,{"admin","examiner"})
        a=db.execute("SELECT * FROM attempts WHERE id=? AND state='review'",(aid,)).fetchone()
        if not a: fail(404,"Review not found.")
        answers=decode(a["answers"])
        return [{"id":q["id"],"prompt":q["prompt"],"rubric":q["rationale"],"answer":answers[q["id"]],"critical":q["critical"]}
                for q in decode(a["snapshot"]) if q["kind"]=="written" and q["id"] in answers]

@app.post("/api/admin/grade/{aid}")
async def grade(aid:str,req:Request):
    data=await body(req)
    with tx(True) as db:
        u=auth(db,req,{"admin","examiner"})
        a=db.execute("SELECT * FROM attempts WHERE id=? AND state='review'",(aid,)).fetchone()
        if not a: fail(409,"Review already finalised or missing.")
        answers=decode(a["answers"])
        expected={q["id"] for q in decode(a["snapshot"]) if q["kind"]=="written" and q["id"] in answers}
        if set(data)!=expected: fail(422,"Review every submitted written response.")
        for value in data.values():
            if not isinstance(value,dict) or not isinstance(value.get("dimensions"),dict) or set(value["dimensions"])!=set(DIMENSIONS):
                fail(422,"All six rubric dimensions are required.")
            for score in value["dimensions"].values(): int_range(score,0,4)
            require_text(value.get("note"),2000)
            if type(value.get("passes_critical")) is not bool: fail(422,"Confirm the critical requirement.")
        db.execute("UPDATE attempts SET grades=? WHERE id=?",(encode(data),aid))
        audit(db,u["id"],"written answers reviewed",aid)
        finish(db,db.execute("SELECT * FROM attempts WHERE id=?",(aid,)).fetchone())
        return {"ok":True}

def validated_question(q):
    if not isinstance(q,dict): fail(422,"Expected question metadata.")
    stage=int_range(q.get("stage"),1,6)
    ident=require_text(q.get("id"),60)
    module=require_text(q.get("module"),150)
    if stage in STAGES and module not in STAGES[stage]: fail(422,"Use the exact stage module name.")
    layer=q.get("layer")
    if layer not in (MASTER if stage==6 else ["stage"]): fail(422,"Invalid assessment layer.")
    difficulty=q.get("difficulty")
    if difficulty not in ("foundational","intermediate","advanced","expert"): fail(422,"Invalid difficulty.")
    kind=q.get("kind")
    if kind not in ("single","multiple","number","sequence","written"): fail(422,"Invalid format.")
    cleaned={"id":ident,"stage":stage,"module":module,"layer":layer,"difficulty":difficulty,"kind":kind,
             "prompt":require_text(q.get("prompt"),8000),"skill":require_text(q.get("skill"),100)}
    if type(q.get("critical")) is not bool: fail(422,"Specify the critical safety flag.")
    cleaned["critical"]=q["critical"]
    if kind=="written":
        if not isinstance(q.get("rationale"),dict) or set(q["rationale"])!=set(DIMENSIONS): fail(422,"Provide six written rubric anchors.")
        cleaned.update(choices=None,answer=None,rationale={k:require_text(v,1000) for k,v in q["rationale"].items()})
    elif kind=="number":
        answer=require_text(q.get("answer"),40)
        try: valid=Decimal(answer).is_finite()
        except InvalidOperation: valid=False
        if not valid: fail(422,"The numeric answer must be finite.")
        cleaned.update(choices=[],answer=answer,rationale=require_text(q.get("rationale"),2000))
    else:
        if not isinstance(q.get("choices"),list) or not 2<=len(q["choices"])<=12: fail(422,"Provide between two and twelve choices.")
        cleaned["choices"]=[require_text(x,1500) for x in q["choices"]]
        cleaned["answer"]=response_value(cleaned,q.get("answer"))
        cleaned["rationale"]=require_text(q.get("rationale"),2000)
    return cleaned

@app.post("/api/admin/action/{action}")
async def admin_action(action:str,req:Request):
    data=await body(req)
    with tx(True) as db:
        actor=auth(db,req,{"admin"})
        target=data.get("id")
        details=""
        if action=="completion":
            user=int_range(data.get("learner"),1,10**9)
            stage=int_range(data.get("stage"),1,5)
            module=require_text(data.get("module"),150)
            if module not in STAGES[stage]: fail(422,"Use the exact roadmap module title.")
            reference=require_text(data.get("reference"),500)
            if not db.execute("SELECT 1 FROM users WHERE id=? AND role='learner'",(user,)).fetchone(): fail(404,"Learner not found.")
            db.execute("INSERT INTO completions VALUES(?,?,?,?) ON CONFLICT DO UPDATE SET reference=excluded.reference",(user,stage,module,reference))
            target,details=user,f"{stage}: {module}"
        elif action=="settings":
            stage=int_range(data.get("stage"),1,6)
            cfg=DEFAULT[stage].copy()
            cfg.update(minutes=int_range(data.get("minutes"),5,360),attempts=int_range(data.get("attempts"),1,10),
                       wait_hours=int_range(data.get("wait_hours"),0,720))
            if stage!=6: cfg["draw"]=int_range(data.get("draw"),max(len(STAGES[stage])+1,8),40)
            else:
                weights=data.get("master_weights",MASTER)
                if not isinstance(weights,dict) or set(weights)!=set(MASTER) or any(type(v) is not int or not 1<=v<=100 for v in weights.values()) or sum(weights.values())!=100:
                    fail(422,"Master weights must cover six layers and add to 100.")
                cfg["master_weights"]=weights
            db.execute("UPDATE configs SET data=? WHERE stage=?",(encode(cfg),stage))
            target,details=stage,encode(cfg)
        elif action=="accommodation":
            user=int_range(data.get("learner"),1,10**9)
            stage=int_range(data.get("stage"),1,6)
            if not db.execute("SELECT 1 FROM users WHERE id=? AND role='learner'",(user,)).fetchone(): fail(404,"Learner not found.")
            extra=int_range(data.get("extra"),0,360)
            attempts=data.get("max_attempts")
            wait=data.get("wait_hours")
            if attempts is not None: attempts=int_range(attempts,1,20)
            if wait is not None: wait=int_range(wait,0,720)
            reason=require_text(data.get("reason"),500)
            db.execute("INSERT INTO accommodations VALUES(?,?,?,?,?,?) ON CONFLICT DO UPDATE SET extra=excluded.extra,max_attempts=excluded.max_attempts,wait_hours=excluded.wait_hours,reason=excluded.reason",(user,stage,extra,attempts,wait,reason))
            target,details=user,f"Stage {stage}"
        elif action=="save-question":
            q=validated_question(data)
            before=db.execute("SELECT status FROM questions WHERE id=?",(q["id"],)).fetchone()
            if before and before["status"]!="draft": fail(409,"Create a new item ID for revisions of approved or retired questions.")
            db.execute("INSERT INTO questions VALUES(?,?,'draft',NULL) ON CONFLICT DO UPDATE SET data=excluded.data",(q["id"],encode(q)))
            target=q["id"]
        elif action in {"approve-question","retire-question"}:
            target=require_text(target,60)
            evidence=require_text(data.get("reference"),500)
            before=db.execute("SELECT status FROM questions WHERE id=?",(target,)).fetchone()
            if not before: fail(404,"Item not found.")
            if action=="approve-question" and before["status"]!="draft": fail(409,"Only draft items can be approved.")
            status="approved" if action=="approve-question" else "retired"
            db.execute("UPDATE questions SET status=?,evidence=? WHERE id=?",(status,evidence,target))
        elif action=="issue":
            target=require_text(target,100)
            a=db.execute("SELECT * FROM attempts WHERE id=? AND state='final'",(target,)).fetchone()
            if not a: fail(404,"Final assessment not found.")
            result=decode(a["result"])
            if result["result"]=="incomplete": fail(409,"Incomplete attempts do not qualify for issuance.")
            if not eligibility(db,a["user_id"],a["stage"])[0]: fail(409,"Current eligibility cannot be confirmed.")
            existing=db.execute("SELECT code,status FROM credentials WHERE attempt_id=?",(target,)).fetchone()
            if existing: return dict(existing)
            name=db.execute("SELECT name FROM users WHERE id=?",(a["user_id"],)).fetchone()["name"]
            identity=require_text(data.get("reference"),350)
            code=("test-" if MODE=="test" else "sf-")+secret()
            title=TITLES[a["stage"]] if result["result"]=="competency" else "Certificate of Participation · "+("Master Assessment" if a["stage"]==6 else f"Stage {a['stage']}")
            db.execute("INSERT INTO credentials VALUES(?,?,?,?,?,?,?,?,'valid',0)",(code,target,a["user_id"],a["stage"],result["result"],name,title,now()))
            audit(db,actor["id"],"certificate issued",code,identity)
            return {"code":code,"status":"valid"}
        elif action in {"revoke","supersede","expire"}:
            target=require_text(target,100)
            details=require_text(data.get("reason"),500)
            state={"revoke":"revoked","supersede":"superseded","expire":"expired"}[action]
            if not db.execute("UPDATE credentials SET status=? WHERE code=? AND status='valid'",(state,target)).rowcount:
                fail(404,"Valid credential not found.")
        elif action=="resolve-appeal":
            target=require_text(target,100)
            details=require_text(data.get("resolution"),2000)
            if not db.execute("UPDATE appeals SET state='closed',resolution=? WHERE id=? AND state='open'",(details,target)).rowcount:
                fail(404,"Open appeal not found.")
        else: fail(404,"Administrative action not found.")
        audit(db,actor["id"],action,target or "",details)
        return {"ok":True}

@app.get("/api/appeals")
def learner_appeals(req:Request):
    with tx() as db:
        u=auth(db,req,{"learner"})
        return [dict(a) for a in db.execute("SELECT id,attempt_id,message,state,resolution FROM appeals WHERE user_id=?",(u["id"],))]

@app.get("/api/admin/report")
def report(req:Request):
    with tx() as db:
        auth(db,req,{"admin"})
        output=io.StringIO()
        writer=csv.writer(output)
        writer.writerow(["stage","attempts","finalised","passed","retakes","issued","valid_credentials"])
        for stage in TITLES:
            row=db.execute("""SELECT COUNT(*) AS attempts, SUM(state='final') AS complete,
                SUM(json_extract(result,'$.result')='competency') AS passed,
                COUNT(*)-COUNT(DISTINCT user_id) AS retakes FROM attempts WHERE stage=?""",(stage,)).fetchone()
            issued=db.execute("SELECT COUNT(*),SUM(status='valid') FROM credentials WHERE stage=?",(stage,)).fetchone()
            writer.writerow([stage,*[v or 0 for v in row],issued[0],issued[1] or 0])
        return Response(output.getvalue(),media_type="text/csv",headers={"Content-Disposition":"attachment; filename=assessment-summary.csv"})

@app.get("/api/admin/items")
def item_analytics(req:Request):
    with tx() as db:
        auth(db,req,{"admin","examiner"})
        counts={}
        for a in db.execute("SELECT snapshot,answers,result FROM attempts WHERE state='final'"):
            score=float(Fraction(decode(a["result"])["exact"]))
            answers=decode(a["answers"])
            for q in decode(a["snapshot"]):
                if q["kind"]=="written": continue
                group=counts.setdefault(q["id"],[0,0,0,0,0,0])
                passed=objective(q,answers.get(q["id"]))
                group[0]+=1;group[1]+=int(passed)
                if score>=85: group[2]+=1;group[3]+=int(passed)
                else: group[4]+=1;group[5]+=int(passed)
        return [{"item":key,"n":n,"facility":correct/n,
                 "upper_lower_difference":upper_ok/upper-lower_ok/lower if upper and lower else None}
                for key,(n,correct,upper,upper_ok,lower,lower_ok) in sorted(counts.items())]

@app.get("/verify/{code}")
def verify_page(code:str): return FileResponse(ROOT/"index.html")

@app.get("/api/verify/{code}")
def verify(code:str):
    with tx() as db:
        r=db.execute("SELECT code,title,name,stage,kind,issued,status,show_name FROM credentials WHERE code=?",(code,)).fetchone()
        if not r: fail(404,"No credential was found for this identifier.")
        data=dict(r)
        if not data.pop("show_name"): data["name"]=None
        data.update(issuer="SkillForgeAI",test=code.startswith("test-"))
        return data

@app.post("/api/credential/{code}/privacy")
async def privacy(code:str,req:Request):
    data=await body(req)
    if type(data.get("show")) is not bool: fail(422,"Confirm a visibility setting.")
    with tx(True) as db:
        u=auth(db,req,{"learner"})
        if not db.execute("UPDATE credentials SET show_name=? WHERE code=? AND user_id=?",(int(data["show"]),code,u["id"])).rowcount:
            fail(404,"Credential not found.")
        audit(db,u["id"],"credential privacy changed",code)
        return {"ok":True}

@app.get("/api/credential/{code}/pdf")
def certificate_pdf(code:str,req:Request):
    with tx() as db:
        u=auth(db,req,{"learner"})
        c=db.execute("SELECT * FROM credentials WHERE code=? AND user_id=?",(code,u["id"])).fetchone()
        if not c or c["status"]!="valid": fail(404,"Valid credential not found.")
        result=decode(db.execute("SELECT result FROM attempts WHERE id=?",(c["attempt_id"],)).fetchone()[0])
    stream=io.BytesIO()
    pdf=Canvas(stream,pagesize=(842,595))
    pdf.setTitle(c["title"])
    pdf.setFillColorRGB(0.09,0.06,0.17);pdf.rect(0,0,842,595,fill=1,stroke=0)
    pdf.setStrokeColorRGB(0.63,0.46,0.98);pdf.setLineWidth(2);pdf.rect(28,28,786,539,fill=0)
    pdf.setFillColorRGB(1,1,1)
    def line(text,y,size=16,bold=False):
        name="Helvetica-Bold" if bold else "Helvetica"
        while size>8 and pdf.stringWidth(text,name,size)>740: size-=1
        pdf.setFont(name,size);pdf.drawCentredString(421,y,text)
    line("SKILLFORGEAI",508,16,True)
    if c["code"].startswith("test-"): line("TEST CREDENTIAL  •  NOT FOR PROFESSIONAL USE",472,15,True)
    line(c["title"],430,28,True)
    line(c["name"],355,35,True)
    profile=", ".join(result["competencies"].keys())
    if c["kind"]=="competency":
        line(f"{result['band']}  •  Stage {c['stage'] if c['stage']<6 else 'Master'}",316)
        line("Assessed competencies: "+profile,288,12)
    else:
        line("Participation only. Competency has not been awarded.",315)
    line("Issued "+datetime.fromtimestamp(c["issued"],timezone.utc).date().isoformat(),250,14)
    url=f"{PUBLIC}/verify/{c['code']}"
    line(c["code"],222,12)
    line(url,200,11)
    widget=qr.QrCodeWidget(url); x1,y1,x2,y2=widget.getBounds()
    draw=Drawing(100,100,transform=[100/(x2-x1),0,0,100/(y2-y1),0,0]);draw.add(widget)
    pdf.setFillColorRGB(1,1,1);pdf.rect(366,77,110,110,fill=1,stroke=0)
    renderPDF.draw(draw,pdf,371,82)
    line("Issuer-defined assessment credential. No external accreditation implied.",52,10)
    pdf.save()
    return Response(stream.getvalue(),media_type="application/pdf",headers={"Content-Disposition":"attachment; filename=skillforgeai-credential.pdf"})

if __name__=="__main__":
    import getpass
    parser=argparse.ArgumentParser()
    parser.add_argument("role",choices=["admin","examiner","learner"])
    parser.add_argument("email")
    parser.add_argument("name")
    args=parser.parse_args()
    password=getpass.getpass("New password (minimum 14 characters): ")
    if len(password)<14 or len(password)>160 or password.strip()!=password: parser.error("Use 14–160 characters without surrounding spaces.")
    with tx(True) as db:
        db.execute("INSERT INTO users(email,name,role,password) VALUES(?,?,?,?)",(args.email.strip().lower(),args.name.strip(),args.role,password_hash(password)))
    print("Account provisioned.")
