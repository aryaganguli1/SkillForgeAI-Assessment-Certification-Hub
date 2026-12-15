"""Single-service SkillForgeAI pilot assessment portal."""
import csv
import hmac
import html
import io
import os
import re
import secrets
import sqlite3
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from urllib.parse import parse_qs

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import HTMLResponse, Response
from fastapi.security import HTTPBasic
from starlette.concurrency import run_in_threadpool

from bank import BANK
from policy import TITLES

DB = os.getenv("SFA_DATABASE", "simple-certificates.sqlite3")
ADMIN = os.getenv("SFA_ADMIN_PASSWORD", "")
PILOT = os.getenv("SFA_MODE", "test") != "production"
QUESTIONS = {stage: [q for q in BANK if q["stage"] == stage and q["kind"] != "written"]
             for stage in range(1, 6)}
app = FastAPI()
basic = HTTPBasic(auto_error=False)
esc = html.escape


def connect():
    db = sqlite3.connect(DB, timeout=15)
    db.row_factory = sqlite3.Row
    return db


with connect() as db:
    db.execute("""CREATE TABLE IF NOT EXISTS simple_certificates (
        code TEXT PRIMARY KEY, name TEXT NOT NULL, email TEXT NOT NULL,
        stage INTEGER NOT NULL, score INTEGER NOT NULL, total INTEGER NOT NULL,
        issued TEXT NOT NULL, pilot INTEGER NOT NULL, UNIQUE(email, stage, pilot)
    )""")


def page(title, body):
    banner = "<p><strong>Pilot mode</strong> · Practice assessments and test certificates</p>" if PILOT else ""
    return HTMLResponse(f"""<!doctype html><html lang="en"><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{esc(title)} | SkillForgeAI</title>
<style>
body{{font:17px/1.55 system-ui,sans-serif;background:#f5f6fa;color:#19213a;margin:0}}
main{{max-width:790px;margin:2rem auto;padding:1.6rem;background:white;border-radius:12px}}
a{{color:#4338ca}} fieldset{{margin:1rem 0;padding:1rem;border:1px solid #bec4d5}}
label{{display:block;margin:.45rem 0}} input,button{{font:inherit}}
input:not([type=radio]):not([type=checkbox]){{padding:.45rem;max-width:95%}}
button{{padding:.55rem .85rem;background:#3730a3;color:white;border:0;border-radius:6px;cursor:pointer}}
li{{margin:.45rem 0}} table{{border-collapse:collapse;width:100%}} td,th{{padding:.5rem;text-align:left;border-bottom:1px solid #ddd}} .scroll{{overflow-x:auto}}
@media print{{nav,form,.no-print{{display:none}}body{{background:white}}}}
</style><main><nav><a href="/">SkillForgeAI Assessments</a></nav>{banner}
<h1>{esc(title)}</h1>{body}</main></html>""")


@app.middleware("http")
async def protect(request, next_handler):
    response = await next_handler(request)
    response.headers["Cache-Control"] = "no-store"
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["X-Frame-Options"] = "DENY"
    response.headers["Referrer-Policy"] = "no-referrer"
    return response


@app.get("/")
def home():
    links = "".join(f'<li><a href="/assessment/{stage}">{esc(TITLES[stage])}</a></li>' for stage in QUESTIONS)
    return page("AI Assessment Hub", f"""<p>Choose an assessment. Score at least 85% to earn a certificate.</p>
<ul>{links}</ul><h2>Verify a certificate</h2><form action="/verify" method="get">
<label>Certificate ID <input name="code" required maxlength="40"></label><button>Verify</button></form>""")


def fields(q):
    key = q["id"]
    if q["kind"] == "number":
        return f'<label>Your answer <input name="{key}" type="number" step="any" required></label>'
    if q["kind"] == "sequence":
        choices = "".join(f"<li>{esc(choice)}</li>" for choice in q["choices"])
        return f'<ol>{choices}</ol><label>Enter the option numbers in order, separated by commas <input name="{key}" required></label>'
    kind = "checkbox" if q["kind"] == "multiple" else "radio"
    return "".join(f'<label><input name="{key}" type="{kind}" value="{i}" {"required" if kind == "radio" else ""}> {esc(choice)}</label>'
                   for i, choice in enumerate(q["choices"]))


@app.get("/assessment/{stage}")
def assessment(stage: int):
    if stage not in QUESTIONS:
        raise HTTPException(404)
    questions = "".join(f'<fieldset><legend>{i}. {esc(q["prompt"])}</legend>{fields(q)}</fieldset>'
                        for i, q in enumerate(QUESTIONS[stage], 1))
    return page(TITLES[stage], f"""<form method="post">
<label>Your name <input name="name" autocomplete="name" maxlength="100" required></label>
<label>Your email <input name="email" type="email" autocomplete="email" maxlength="254" required></label>
<p>Your name, email and passing result are stored for certificate administration. The verification page shows the assessment, score and date to anyone with the certificate ID.</p>
{questions}<button>Submit assessment</button></form>""")


def correct(q, values):
    try:
        if q["kind"] == "number":
            return Decimal(values[0]) == Decimal(q["answer"])
        if q["kind"] == "sequence":
            return [int(n.strip()) - 1 for n in values[0].split(",")] == q["answer"]
        return sorted(map(int, values)) == sorted(q["answer"])
    except (IndexError, ValueError, TypeError, InvalidOperation):
        return False


def record(stage, name, email, score, total):
    code = secrets.token_hex(16)
    with connect() as db:
        result = db.execute("""INSERT INTO simple_certificates VALUES (?,?,?,?,?,?,?,?)
                               ON CONFLICT(email, stage, pilot) DO NOTHING""",
                            (code, name, email, stage, score, total,
                             datetime.now(timezone.utc).date().isoformat(), int(PILOT)))
        return code if result.rowcount else None


@app.post("/assessment/{stage}")
async def submit(stage: int, request: Request):
    if stage not in QUESTIONS:
        raise HTTPException(404)
    if request.headers.get("content-type", "").split(";")[0] != "application/x-www-form-urlencoded":
        raise HTTPException(415)
    raw = bytearray()
    async for chunk in request.stream():
        raw.extend(chunk)
        if len(raw) > 8192:
            raise HTTPException(413)
    data = parse_qs(raw.decode("utf-8", errors="replace"), max_num_fields=60)
    name = data.get("name", [""])[0].strip()
    email = data.get("email", [""])[0].strip().lower()
    if not 1 <= len(name) <= 100 or len(email) > 254 or not re.fullmatch(r"[^@\s<>]+@[^@\s<>]+\.[^@\s<>]+", email):
        return page("Check your details", f'<p>Enter a name and valid email address.</p><a href="/assessment/{stage}">Back to assessment</a>')
    questions = QUESTIONS[stage]
    score = sum(correct(q, data.get(q["id"], [])) for q in questions)
    total = len(questions)
    if 100 * score < 85 * total:
        return page("Assessment result", f'<p>You scored {score}/{total}. The pass mark is 85%.</p><a href="/assessment/{stage}">Try again</a>')
    code = await run_in_threadpool(record, stage, name, email, score, total)
    if code is None:
        return page("Assessment passed", "<p>A result for this assessment is already on file for that email address.</p>")
    return page("Assessment passed", f"""<p>{esc(name)} completed {esc(TITLES[stage])} with {score}/{total}.</p>
<p>{"Test certificate" if PILOT else "Course assessment certificate"} ID <strong>{code}</strong></p>
<p><a href="/verify?code={code}">Open the verification page</a></p>
<p class="no-print">Use your browser’s Print → Save as PDF to save this result.</p>""")


@app.get("/verify")
def verify(code: str):
    if not re.fullmatch(r"[0-9a-f]{32}", code.strip().lower()):
        return page("Certificate lookup", "<p>No matching certificate was found.</p>")
    with connect() as db:
        row = db.execute("SELECT stage, score, total, issued, pilot FROM simple_certificates WHERE code=?",
                         (code.strip().lower(),)).fetchone()
    if not row:
        return page("Certificate lookup", "<p>No matching certificate was found.</p>")
    label = "Test certificate verified" if row["pilot"] else "Course assessment certificate verified"
    return page(label, f'<p>{esc(TITLES[row["stage"]])}</p><p>Score {row["score"]}/{row["total"]} · Issued {row["issued"]}</p>')


async def admin_rows(request):
    supplied = await basic(request)
    if len(ADMIN) < 16:
        raise HTTPException(404)
    if (not supplied or supplied.username != "admin"
            or not hmac.compare_digest(supplied.password.encode(), ADMIN.encode())):
        raise HTTPException(401, headers={"WWW-Authenticate": 'Basic realm="SkillForgeAI Admin"'})
    return await run_in_threadpool(load_rows)


def load_rows():
    with connect() as db:
        return [tuple(row) for row in db.execute("""SELECT name,email,stage,score,total,issued,code,pilot
            FROM simple_certificates ORDER BY rowid DESC""")]


HEADINGS = ("Name", "Email", "Assessment", "Correct", "Total", "Issued UTC", "Certificate ID", "Record type")


def format_row(row):
    name, email, stage, score, total, issued, code, pilot = row
    return (name, email, TITLES[stage], score, total, issued, code, "Pilot" if pilot else "Course assessment")


@app.get("/admin")
async def admin(request: Request):
    data = await admin_rows(request)
    header = "".join(f"<th>{h}</th>" for h in HEADINGS)
    body = "".join("<tr>" + "".join(f"<td>{esc(str(cell))}</td>" for cell in format_row(row)) + "</tr>" for row in data)
    return page("Certificate Register", f'<p>{len(data)} certificates · <a href="/admin.csv">Download CSV</a></p><div class="scroll"><table><thead><tr>{header}</tr></thead><tbody>{body}</tbody></table></div>')


@app.get("/admin.csv")
async def export(request: Request):
    data = await admin_rows(request)
    output = io.StringIO()
    writer = csv.writer(output)
    writer.writerow(HEADINGS)
    for row in data:
        cells = [str(cell) for cell in format_row(row)]
        writer.writerow(["'" + cell if cell.lstrip().startswith(("=", "+", "-", "@")) else cell for cell in cells])
    return Response(output.getvalue(), media_type="text/csv",
                    headers={"Content-Disposition": 'attachment; filename="skillforgeai-certificates.csv"'})
