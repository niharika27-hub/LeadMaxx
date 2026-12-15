import csv
import hashlib
import hmac
import io
import os
import re
import secrets
import time
import zipfile
from collections import defaultdict, deque
from contextlib import asynccontextmanager
from datetime import date
from json import dumps
from typing import Literal
from urllib.parse import urlparse

from fastapi import Depends, FastAPI, File, HTTPException, Query, Request, Response, UploadFile
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from openpyxl.utils.exceptions import InvalidFileException
from pydantic import BaseModel, Field

from . import crm
from .domain import (ROOT, SOURCES, active_rates, allocate, audit, database, forecast,
                     import_file, lead_record, now, recovery, report)
from .seed import initialize

SERVERLESS = bool(os.getenv("VERCEL"))
PRODUCTION = os.getenv("LEADMAXX_ENV") == "production" or bool(os.getenv("RENDER")) or SERVERLESS
PASSWORDS = {
    "cro": ("CRO_PASSWORD", "cro-local-demo"),
    "ops": ("OPS_PASSWORD", "ops-local-demo"),
    "rep": ("REP_PASSWORD", "rep-local-demo"),
}
KEYS = {
    "analyst_agent": ("AGENT_KEY", "analyst-local-demo"),
    "sales_agent": ("SALES_AGENT_KEY", "sales-local-demo"),
}
Model = Literal["first", "last", "linear"]
Group = Literal["channel", "campaign", "industry", "channel_type"]
Period = Literal["all", "last_quarter", "last_90_days"]
Metric = Literal["won_revenue", "cost_per_qualified_lead", "cost_per_lead", "leads", "pipeline"]
Source = Literal["meta", "google", "linkedin", "website", "offline"]
UploadSource = Literal["mixed", "meta", "google", "linkedin", "website", "offline"]
LOGIN_ATTEMPTS = {}


def configured(pair):
    key, fallback = pair
    return os.getenv(key) or (None if PRODUCTION else fallback)


@asynccontextmanager
async def lifespan(app):
    if PRODUCTION:
        required = ("CRO_PASSWORD", "OPS_PASSWORD", "AGENT_KEY")
        if any(len(os.getenv(name, "")) < 16 for name in required):
            raise RuntimeError("Production requires distinct CRO_PASSWORD, OPS_PASSWORD and AGENT_KEY of at least 16 characters.")
        if len({os.environ[name] for name in required}) != len(required):
            raise RuntimeError("Production demo credentials must be distinct.")
        if SERVERLESS and len(os.getenv("SESSION_SECRET", "")) < 32:
            raise RuntimeError("Vercel requires SESSION_SECRET of at least 32 characters.")
    initialize()
    yield


app = FastAPI(title="LeadMaxx", version="1.0.0", lifespan=lifespan)
app.mount("/assets", StaticFiles(directory=ROOT / "frontend/assets"), name="assets")
app.mount("/samples", StaticFiles(directory=ROOT / "sample-data"), name="samples")


@app.middleware("http")
async def headers(request: Request, call_next):
    if request.method in {"POST", "PUT", "PATCH", "DELETE"}:
        origin = request.headers.get("origin")
        if origin and (urlparse(origin).netloc != request.headers.get("host") or
                       urlparse(origin).scheme not in {"http", "https"}):
            return JSONResponse(status_code=403, content={"detail": "Cross-origin request denied."})
    response = await call_next(request)
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["X-Frame-Options"] = "DENY"
    response.headers["Referrer-Policy"] = "no-referrer"
    if request.url.path.startswith("/v1/"):
        response.headers["Cache-Control"] = "no-store"
    return response


@app.get("/", include_in_schema=False)
def index():
    return FileResponse(ROOT / "frontend/index.html")


@app.get("/health")
def health():
    with database() as db:
        db.execute("SELECT count(*) FROM contacts").fetchone()
    return {"status": "ok", "service": "LeadMaxx",
            "storage": "instance-local demo" if SERVERLESS else "SQLite"}


def digest(value):
    return hashlib.sha256(value.encode()).hexdigest()


def same(candidate, expected):
    return bool(expected) and hmac.compare_digest(digest(candidate), digest(expected))


def signature(payload):
    return hmac.new(os.environ["SESSION_SECRET"].encode(), payload.encode(), hashlib.sha256).hexdigest()


def identity(request: Request):
    auth = request.headers.get("authorization")
    if auth:
        scheme, _, value = auth.partition(" ")
        if scheme.lower() == "bearer" and 1 <= len(value) <= 300:
            for role, entry in KEYS.items():
                if same(value, configured(entry)):
                    return role
    elif (token := request.cookies.get("leadmaxx_session")) and len(token) <= 180:
        if SERVERLESS:
            role, expires, nonce, proof = (token.split(".") + [""]*4)[:4]
            payload = f"{role}.{expires}.{nonce}"
            if role in PASSWORDS and expires.isascii() and expires.isdigit() and int(expires) > time.time():
                if same(proof, signature(payload)):
                    return role
            raise HTTPException(401, "Sign in again.")
        with database() as db:
            row = db.execute("SELECT role FROM sessions WHERE digest=? AND expires_at>?",
                             (digest(token), time.time())).fetchone()
        if row:
            return row["role"]
    raise HTTPException(401, "Sign in or supply a valid agent bearer credential.",
                        headers={"WWW-Authenticate": "Bearer"})


def allow(*roles):
    def require(actor=Depends(identity)):
        if actor not in roles:
            raise HTTPException(403, "This role is not permitted to perform this action.")
        return actor
    return require


def rate_limit_login(request):
    key = request.client.host if request.client else "unknown"
    current = time.monotonic()
    if len(LOGIN_ATTEMPTS) > 10_000:
        for host in list(LOGIN_ATTEMPTS):
            if LOGIN_ATTEMPTS[host][-1] <= current - 60:
                del LOGIN_ATTEMPTS[host]
        if len(LOGIN_ATTEMPTS) > 10_000 and key not in LOGIN_ATTEMPTS:
            raise HTTPException(429, "Try again in a minute.")
    recent = LOGIN_ATTEMPTS.setdefault(key, deque())
    while recent and recent[0] <= current - 60:
        recent.popleft()
    if len(recent) >= 20:
        raise HTTPException(429, "Try again in a minute.")
    recent.append(current)


class Login(BaseModel):
    role: Literal["cro", "ops", "rep"]
    password: str = Field(min_length=1, max_length=256)


@app.post("/v1/session")
def login(data: Login, request: Request, response: Response):
    rate_limit_login(request)
    if not same(data.password, configured(PASSWORDS[data.role])):
        raise HTTPException(401, "Invalid credentials.")
    token = secrets.token_urlsafe(32)
    duration = 2 * 3600 if SERVERLESS else 8 * 3600
    expiry = int(time.time()) + duration
    prior = request.cookies.get("leadmaxx_session")
    with database() as db:
        if SERVERLESS:
            token = f"{data.role}.{expiry}.{token}"
            token = f"{token}.{signature(token)}"
        else:
            db.execute("DELETE FROM sessions WHERE expires_at<=? OR digest=?",
                       (time.time(), digest(prior or "")))
            db.execute("INSERT INTO sessions VALUES(?,?,?)", (digest(token), data.role, expiry))
        audit(db, data.role, "login", data.role)
    response.set_cookie("leadmaxx_session", token, max_age=duration, httponly=True,
                        secure=PRODUCTION, samesite="strict")
    return {"role": data.role}


@app.get("/v1/session")
def whoami(actor=Depends(identity)):
    return {"role": actor}


@app.delete("/v1/session")
def logout(request: Request, response: Response):
    token = request.cookies.get("leadmaxx_session")
    if token and not SERVERLESS:
        with database() as db:
            db.execute("DELETE FROM sessions WHERE digest=?", (digest(token),))
    response.delete_cookie("leadmaxx_session", secure=PRODUCTION, httponly=True, samesite="strict")
    return {"status": "signed_out"}


@app.get("/v1/sources")
def source_status(actor=Depends(allow("cro", "ops"))):
    with database() as db:
        return {"rows": [{"id": source, "label": label, "mode": "sample", "touches": db.execute(
                    "SELECT count(*) FROM touches WHERE source=?", (source,)).fetchone()[0],
                    "last_import_at": db.execute("""SELECT max(i.started_at) FROM imports i
                       WHERE i.accepted>0 AND (i.source=? OR EXISTS(
                           SELECT 1 FROM touches t WHERE t.import_id=i.id AND t.source=?
                           UNION ALL SELECT 1 FROM spend s JOIN campaigns c ON c.id=s.campaign_id
                           WHERE s.import_id=i.id AND c.source=?))""", (source, source, source)).fetchone()[0]}
                    for source, (label, _) in SOURCES.items()]}


@app.post("/v1/imports")
async def upload(file: UploadFile = File(...), source: UploadSource = "mixed",
                 kind: Literal["leads", "spend"] = "leads", preview: bool = False,
                 actor=Depends(allow("ops"))):
    try:
        raw = await file.read(1_000_001)
    finally:
        await file.close()
    if len(raw) > 1_000_000:
        raise HTTPException(413, "Upload limit is 1 MB.")
    try:
        with database() as db:
            result = import_file(db, file.filename or "", raw, source, kind, not preview)
            if result["batch_id"] is not None:
                audit(db, actor, "import", result["batch_id"])
            return result
    except (ValueError, zipfile.BadZipFile, InvalidFileException, csv.Error, KeyError) as exc:
        raise HTTPException(422, "Invalid spreadsheet or missing required headers.") from exc


def scoped_leads(db, actor, cursor, limit, source=None):
    query = "SELECT * FROM contacts WHERE id>?"
    values = [cursor]
    if actor in {"rep", "sales_agent"}:
        query += " AND owner=?"
        values.append(actor)
    if source:
        query += " AND EXISTS(SELECT 1 FROM touches t WHERE t.contact_id=contacts.id AND t.source=?)"
        values.append(source)
    return db.execute(query + " ORDER BY id LIMIT ?", (*values, limit)).fetchall()


@app.get("/v1/leads")
def leads(cursor: int = Query(0, ge=0), limit: int = Query(25, ge=1, le=100),
          source: Source | None = None, actor=Depends(identity)):
    with database() as db:
        rows = scoped_leads(db, actor, cursor, limit+1, source)
        rates = active_rates(db)
        return {"rows": [lead_record(db, row, actor.endswith("_agent"), rates) for row in rows[:limit]],
                "next_cursor": rows[limit-1]["id"] if len(rows) > limit else None,
                "source_mode": "sample"}


@app.get("/v1/leads.csv")
def export_leads(source: Source | None = None, actor=Depends(allow("cro", "ops", "rep"))):
    fields = ("id", "name", "email", "company", "industry", "stage", "score")
    output = io.StringIO()
    writer = csv.writer(output)
    writer.writerow(fields)
    with database() as db:
        rates = active_rates(db)
        for row in scoped_leads(db, actor, 0, 100_000, source):
            entry = lead_record(db, row, False, rates)
            entry["score"] = entry["score"]["value"]
            values = [str(entry[field] if entry[field] is not None else "") for field in fields]
            writer.writerow(["'" + v if v.lstrip().startswith(("=", "+", "-", "@")) else v for v in values])
    return Response(output.getvalue(), media_type="text/csv",
                    headers={"Content-Disposition": 'attachment; filename="leadmaxx-leads.csv"'})


@app.get("/v1/reports/attribution")
def attribution(model: Model = "linear", group_by: Group = "channel", period: Period = "all",
                metric: Metric = "won_revenue", actor=Depends(allow("cro", "ops", "analyst_agent"))):
    with database() as db:
        return report(db, model, group_by, period, metric)


class Prompt(BaseModel):
    prompt: str = Field(min_length=1, max_length=240)


METRIC_TERMS = (
    (r"cost per (?:good|qualified) lead", "cost_per_qualified_lead"),
    (r"cost per lead|\bcpl\b", "cost_per_lead"),
    (r"\bpipeline\b", "pipeline"),
    (r"\b(?:won revenue|revenue)\b", "won_revenue"),
    (r"\b(?:lead count|leads)\b", "leads"),
)


@app.post("/v1/reports/prompt")
def prompt_report(data: Prompt, actor=Depends(allow("cro", "analyst_agent"))):
    phrase = " ".join(data.prompt.lower().split())
    valid_query = re.fullmatch(
        r"(?:show |compare |chart |what is |what are )?(?:the )?"
        r"(cost per (?:good|qualified) lead|cost per lead|cpl|pipeline|won revenue|revenue|lead count|leads)"
        r"(?: by (campaign|industry|channel type|channel))?"
        r"(?: (?:for |in |over )?(last quarter|last 90 days|all time))?"
        r"(?: (?:using|with) (first-touch|last-touch|linear))?[.?!]?", phrase)
    if not valid_query:
        raise HTTPException(422, "Try a supported metric, grouping and period, such as cost per good lead by industry for last quarter.")
    metric_text, group_text, period_text, model_text = valid_query.groups()
    metric = next(name for pattern, name in METRIC_TERMS if re.search(pattern, metric_text))
    group = (group_text or "channel").replace(" ", "_")
    period = {None: "all", "all time": "all", "last quarter": "last_quarter",
              "last 90 days": "last_90_days"}[period_text]
    model = (model_text or "linear").split("-")[0]
    with database() as db:
        return {**report(db, model, group, period, metric), "interpretation": "Rule-based prompt parser"}


@app.get("/v1/insights")
def insights(actor=Depends(allow("cro", "ops", "analyst_agent"))):
    with database() as db:
        data = report(db, "linear", "channel", "last_quarter")
    result = []
    for row in data["rows"]:
        if row["leads"] and row["spend_minor"] and row["qualified"] == 0:
            result.append({"title": f'{row["label"]}: spend with no qualified acquisitions',
                           "exposure_minor": row["spend_minor"], "sample_size": row["leads"],
                           "basis": "Last completed quarter. Exposure is the spend on an unqualified cohort."})
    return {"rows": sorted(result, key=lambda row: -row["exposure_minor"]), "currency": "INR"}


class Scenario(BaseModel):
    channel: Source
    additional_inr: int = Field(ge=0, le=20_000_000)


class Budget(BaseModel):
    budget_inr: int = Field(gt=0, le=20_000_000)


@app.post("/v1/planner/what-if")
def what_if(data: Scenario, actor=Depends(allow("cro", "analyst_agent"))):
    with database() as db:
        return forecast(data.channel, data.additional_inr, active_rates(db))


@app.post("/v1/planner/budget")
def budget(data: Budget, actor=Depends(allow("cro", "analyst_agent"))):
    with database() as db:
        try:
            return allocate(data.budget_inr, active_rates(db))
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc


@app.get("/v1/reports/recovery")
def payback(model: Model = "linear", actor=Depends(allow("cro", "ops", "analyst_agent"))):
    with database() as db:
        return recovery(db, model)


class Push(BaseModel):
    lead_id: int = Field(gt=0)
    idempotency_key: str = Field(min_length=8, max_length=100)


@app.post("/v1/crm/push-requests")
def request_push(data: Push, actor=Depends(allow("cro", "rep", "sales_agent"))):
    with database() as db:
        db.execute("BEGIN IMMEDIATE")
        row = db.execute("SELECT * FROM contacts WHERE id=?", (data.lead_id,)).fetchone()
        if not row or (actor != "cro" and row["owner"] != actor):
            raise HTTPException(404, "Lead is unavailable.")
        duplicate = db.execute("SELECT * FROM crm_requests WHERE actor=? AND idempotency_key=?",
                               (actor, data.idempotency_key)).fetchone()
        if duplicate and duplicate["contact_id"] != data.lead_id:
            raise HTTPException(409, "Idempotency key already used for another lead.")
        existing = db.execute("SELECT * FROM crm_requests WHERE contact_id=?", (data.lead_id,)).fetchone()
        if existing:
            return crm.public_request(existing)
        if not lead_record(db, row, rates=active_rates(db))["score"]["qualified"]:
            raise HTTPException(422, "Only qualified leads can be queued.")
        request_id = db.execute("""INSERT INTO crm_requests(contact_id,actor,idempotency_key,created_at)
                                  VALUES(?,?,?,?)""", (data.lead_id, actor, data.idempotency_key, now())).lastrowid
        audit(db, actor, "crm_request", request_id)
        return {"id": request_id, "lead_id": data.lead_id, "status": "pending", "remote_id": None}


@app.get("/v1/crm/push-requests")
def requests(actor=Depends(allow("cro"))):
    with database() as db:
        return {"mode": "hubspot-test" if crm.configured() else "unconfigured",
                "rows": [crm.public_request(r) for r in db.execute("SELECT * FROM crm_requests ORDER BY id DESC LIMIT 50")]}


@app.post("/v1/crm/push-requests/{request_id}/approve")
def approve(request_id: int, actor=Depends(allow("cro"))):
    return crm.approve(request_id, actor)


@app.post("/v1/crm/sync")
def sync(actor=Depends(allow("cro"))):
    return crm.sync(actor)


class Activity(BaseModel):
    day: date
    meetings: int = Field(ge=0, le=100)
    cost_minor: int | None = Field(default=None, ge=0, le=10**9)
    evidence: str = Field(min_length=5, max_length=240)


@app.put("/v1/sales/activity")
def activity(data: Activity, actor=Depends(allow("rep", "sales_agent"))):
    if data.day > date.today():
        raise HTTPException(422, "Activity cannot be submitted for a future date.")
    with database() as db:
        values = (actor, str(data.day), data.meetings, data.cost_minor, data.evidence)
        prior = db.execute("SELECT * FROM activities WHERE actor=? AND day=?", values[:2]).fetchone()
        if prior and tuple(prior) != values:
            raise HTTPException(409, "An activity update already exists for that day.")
        db.execute("INSERT OR IGNORE INTO activities VALUES(?,?,?,?,?)", values)
        if not prior:
            audit(db, actor, "activity", data.day)
        return {"actor": actor, "day": data.day, "status": "recorded", "duplicate": bool(prior)}


@app.get("/v1/sales/scoreboard")
def scoreboard(actor=Depends(allow("cro", "ops"))):
    with database() as db:
        rows = []
        for owner, label in (("rep", "Human rep"), ("sales_agent", "AI sales agent")):
            meetings, known_count, cost, count = db.execute("""SELECT coalesce(sum(meetings),0),
                count(cost_minor),sum(cost_minor),count(*) FROM activities WHERE actor=?""", (owner,)).fetchone()
            deals = {r["stage"]: r["amount"] for r in db.execute(
                "SELECT stage,sum(amount_minor) amount FROM deals WHERE owner=? GROUP BY stage", (owner,))}
            rows.append({"actor": label, "reported_meetings": meetings, "pipeline_minor": deals.get("open", 0),
                         "won_minor": deals.get("won", 0), "cost_per_meeting_minor":
                         round(cost/meetings) if meetings and count == known_count else None})
        return {"rows": rows, "basis": "All time; owned deals and submitted meeting counts."}


@app.post("/v1/learning/runs")
def learn(actor=Depends(allow("cro"))):
    with database() as db:
        db.execute("BEGIN IMMEDIATE")
        outcomes = db.execute("""SELECT d.id,d.stage,d.closed_at,(
          SELECT t.source FROM deal_contacts dc JOIN touches t ON t.contact_id=dc.contact_id
          WHERE dc.deal_id=d.id AND t.occurred_at<d.closed_at ORDER BY t.occurred_at,t.id LIMIT 1
        ) source FROM deals d WHERE d.stage IN ('won','lost') AND d.closed_at IS NOT NULL
          ORDER BY d.closed_at,d.id""").fetchall()
        fingerprint = digest(dumps([tuple(r) for r in outcomes]))
        old = db.execute("SELECT * FROM learning WHERE fingerprint=?", (fingerprint,)).fetchone()
        if old:
            return {"id": old["id"], "status": old["status"], "skill": old["skill"]}
        counts = defaultdict(lambda: [0, 0])
        for row in outcomes:
            if row["source"] in SOURCES:
                counts[row["source"]][0] += row["stage"] == "won"
                counts[row["source"]][1] += 1
        instant = now()
        rates = {source: round((yes+1)/(total+4), 4) for source, (yes, total) in counts.items() if total >= 8}
        status = "candidate" if rates else "insufficient_data"
        skill = "# LeadMaxx learning snapshot\n\n" + f"Generated {instant}. Dataset {fingerprint[:12]}.\n\n"
        skill += "Use scoped lead and report tools. Request CRO approval for writes. Forecasts are scenarios.\n\n"
        skill += "\n".join(f"- {SOURCES[s][0]}: {n} closed deals, {w} wins." for s, (w, n) in sorted(counts.items()))
        skill += "\n\nSynthetic evidence. Candidate requires temporal validation and approval before activation.\n"
        run_id = db.execute("INSERT INTO learning(fingerprint,status,rates,skill,created_at) VALUES(?,?,?,?,?)",
                            (fingerprint, status, dumps(rates), skill, instant)).lastrowid
        audit(db, actor, "learning_candidate", run_id)
        return {"id": run_id, "status": status, "skill": skill}


@app.get("/v1/learning/skills")
def skills(actor=Depends(allow("cro", "analyst_agent"))):
    with database() as db:
        row = db.execute("SELECT id,status,created_at,skill FROM learning ORDER BY id DESC LIMIT 1").fetchone()
        if not row:
            raise HTTPException(404, "No learning snapshot has been generated.")
        return dict(row)
