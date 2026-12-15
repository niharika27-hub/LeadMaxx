import csv
import hashlib
import io
import json
import math
import os
import re
import sqlite3
import tempfile
import zipfile
from collections import defaultdict
from contextlib import contextmanager
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation
from pathlib import Path
from zoneinfo import ZoneInfo

from openpyxl import load_workbook

ROOT = Path(__file__).resolve().parents[1]
IST = ZoneInfo("Asia/Kolkata")
SOURCES = {
    "meta": ("Meta Ads", "ATL"),
    "google": ("Google Ads", "TTL"),
    "linkedin": ("LinkedIn Ads", "BTL"),
    "website": ("Website forms", "TTL"),
    "offline": ("Offline events", "BTL"),
}
STAGES = {"TOFU", "MOFU", "BOFU"}
EVENTS = {"ad_lead", "form", "event", "inquiry", "quote"}
MODELS = {"first", "last", "linear"}


def now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


@contextmanager
def database():
    default = (Path(tempfile.gettempdir()) / "leadmaxx.sqlite3" if os.getenv("VERCEL")
               else ROOT / "data" / "leadmaxx.sqlite3")
    path = Path(os.getenv("LEADMAXX_DB") or default)
    path.parent.mkdir(parents=True, exist_ok=True)
    connection = sqlite3.connect(path, timeout=10)
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA foreign_keys=ON")
    try:
        with connection:
            yield connection
    finally:
        connection.close()


def audit(db, actor, action, target):
    db.execute("INSERT INTO audit(actor,action,target,created_at) VALUES(?,?,?,?)",
               (actor, action, str(target), now()))


def period_boundaries(period):
    today = datetime.now(IST).date()
    if period == "all":
        return "0001-01-01", "9999-12-31"
    if period == "last_90_days":
        return str(today - timedelta(days=89)), str(today + timedelta(days=1))
    start_current = date(today.year, (today.month - 1) // 3 * 3 + 1, 1)
    previous = start_current - timedelta(days=1)
    return str(date(previous.year, (previous.month - 1) // 3 * 3 + 1, 1)), str(start_current)


def day_in(timestamp, bounds):
    return bounds[0] <= str(datetime.fromisoformat(timestamp).astimezone(IST).date()) < bounds[1]


def utc_text(value):
    dt = datetime.fromisoformat(value)
    return (dt if dt.tzinfo else dt.replace(tzinfo=IST)).astimezone(timezone.utc).isoformat(
        timespec="seconds"
    )


def parse_sheet(raw, filename):
    suffix = Path(filename).suffix.lower()
    if suffix == ".csv":
        rows = csv.reader(io.StringIO(raw.decode("utf-8-sig")))
        return collect_rows(rows)
    if suffix != ".xlsx":
        raise ValueError("Upload a .csv or .xlsx file.")
    with zipfile.ZipFile(io.BytesIO(raw)) as archive:
        if sum(item.file_size for item in archive.infolist()) > 12_000_000:
            raise ValueError("Workbook expands beyond the upload limit.")
    workbook = load_workbook(io.BytesIO(raw), read_only=True, data_only=False, keep_links=False)
    try:
        return collect_rows(workbook[workbook.sheetnames[0]].values)
    finally:
        workbook.close()


def collect_rows(values):
    rows = iter(values)
    headers = [str(v or "").strip().lower() for v in next(rows, ())]
    if not headers or "campaign" not in headers or len(headers) != len(set(headers)):
        raise ValueError("Use the sample headers, including a single campaign column.")
    parsed = []
    for i, row in enumerate(rows, 2):
        if i > 2001:
            raise ValueError("Use at most 2,000 data rows.")
        if any(v not in ("", None) for v in row):
            parsed.append((i, {key: ("" if value is None else str(value).strip())
                               for key, value in zip(headers, row)}))
    return parsed


def campaign(db, source, code, industry, channel_type):
    db.execute("INSERT OR IGNORE INTO campaigns(source,code,industry,channel_type) VALUES(?,?,?,?)",
               (source, code, industry, channel_type))
    row = db.execute("SELECT * FROM campaigns WHERE source=? AND code=?", (source, code)).fetchone()
    if (row["industry"], row["channel_type"]) != (industry, channel_type):
        raise ValueError("Campaign already has a different industry or channel type.")
    return row["id"]


def import_row(db, row, fixed_source, kind, batch_id):
    source = fixed_source if fixed_source != "mixed" else row.get("source")
    code, industry = row.get("campaign", ""), row.get("industry", "")
    if source not in SOURCES or not code or not industry or max(len(code), len(industry)) > 100:
        raise ValueError("A supported source, campaign and industry are required.")
    tag = row.get("channel_type") or SOURCES[source][1]
    if tag not in {"ATL", "BTL", "TTL"}:
        raise ValueError("Use ATL, BTL or TTL for channel type.")
    campaign_id = campaign(db, source, code, industry, tag)
    if kind == "spend":
        spend_date = str(date.fromisoformat(row.get("spend_date", "")[:10]))
        amount = Decimal(row.get("amount_inr", "")) * 100
        if not amount.is_finite() or not 0 <= amount <= 10**12 or amount != int(amount):
            raise ValueError("Enter an INR amount with at most two decimal places.")
        prior = db.execute("SELECT amount_minor FROM spend WHERE campaign_id=? AND spend_date=?",
                           (campaign_id, spend_date)).fetchone()
        if prior:
            if prior["amount_minor"] != int(amount):
                raise ValueError("Spend for this campaign and day already exists with a different amount.")
            return False
        db.execute("INSERT INTO spend VALUES(?,?,?,?)", (campaign_id, spend_date, int(amount), batch_id))
        return True

    email = row.get("email", "").lower()
    name, company = row.get("name", ""), row.get("company", "")
    external_id = row.get("external_id", "")
    stage, event = row.get("stage", ""), row.get("event_type", "")
    if not re.fullmatch(r"[^\s@]+@[^\s@]+\.[^\s@]+", email) or not external_id or not name or not company:
        raise ValueError("A name, company, valid email and external ID are required.")
    if stage not in STAGES or event not in EVENTS:
        raise ValueError("Provide a valid stage and event type from the template.")
    if any(len(value) > 254 for value in row.values()):
        raise ValueError("A field exceeds 254 characters.")
    if email.split("@", 1)[0] in {"info", "sales", "hello", "support", "admin"}:
        raise ValueError("Shared mailbox requires identity review.")
    occurred_at = utc_text(row.get("occurred_at", ""))
    prior = db.execute("""SELECT c.email,t.campaign_id,t.occurred_at,t.stage,t.event_type
                          FROM touches t JOIN contacts c ON c.id=t.contact_id
                          WHERE t.source=? AND t.external_id=?""", (source, external_id)).fetchone()
    if prior:
        if tuple(prior) != (email, campaign_id, occurred_at, stage, event):
            raise ValueError("This event ID already exists with different data.")
        return False
    contact = db.execute("SELECT id,company FROM contacts WHERE email=?", (email,)).fetchone()
    if contact and contact["company"].casefold() != company.casefold():
        raise ValueError("Email and company disagree with the existing contact. Review the identity.")
    if not contact:
        contact_id = db.execute("""INSERT INTO contacts(email,name,company,industry,job_role,added_at)
                                   VALUES(?,?,?,?,?,?)""", (email, name, company, industry,
                                   row.get("job_role", ""), occurred_at)).lastrowid
    else:
        contact_id = contact["id"]
    db.execute("""INSERT INTO touches(contact_id,campaign_id,source,external_id,occurred_at,stage,event_type,import_id)
                  VALUES(?,?,?,?,?,?,?,?)""",
               (contact_id, campaign_id, source, external_id, occurred_at, stage, event, batch_id))
    return True


def import_file(db, filename, raw, source, kind, persist):
    rows = parse_sheet(raw, filename)
    db.execute("BEGIN IMMEDIATE")
    db.execute("SAVEPOINT upload")
    batch_id = db.execute("""INSERT INTO imports(source,file_name,file_hash,started_at)
                             VALUES(?,?,?,?)""", (source, Path(filename).name[:128],
                             hashlib.sha256(raw).hexdigest(), now())).lastrowid
    counts = {"accepted": 0, "duplicates": 0, "rejected": 0}
    errors = []
    for number, row in rows:
        db.execute("SAVEPOINT row_import")
        try:
            added = import_row(db, row, source, kind, batch_id)
        except (ValueError, InvalidOperation, OverflowError) as exc:
            db.execute("ROLLBACK TO row_import")
            counts["rejected"] += 1
            errors.append({"row": number, "error": str(exc) or "Invalid data."})
        else:
            counts["accepted" if added else "duplicates"] += 1
        finally:
            db.execute("RELEASE row_import")
    if persist:
        db.execute("UPDATE imports SET accepted=?,duplicates=?,rejected=? WHERE id=?",
                   (*counts.values(), batch_id))
    else:
        db.execute("ROLLBACK TO upload")
    db.execute("RELEASE upload")
    return {**counts, "errors": errors, "batch_id": batch_id if persist else None, "preview": not persist}


def score(lead, journey, rates=None):
    buyer = lead["job_role"].lower()
    industry = lead["industry"].lower()
    acquisition = journey[0]["source"] if journey else None
    fit = 35 if industry in {"cement", "manufacturing", "logistics"} else 18
    role = 25 if any(x in buyer for x in ("procurement", "director", "owner", "head")) else 12 if buyer else 0
    engagement = max(({"quote": 25, "inquiry": 21, "event": 16, "form": 14, "ad_lead": 10}.get(
        t["event_type"], 0) for t in journey), default=0)
    channel = {"linkedin": 14, "google": 12, "offline": 12, "website": 10, "meta": 8}.get(acquisition, 0)
    if rates and acquisition in rates:
        channel = min(15, round(15 * rates[acquisition] / 0.35))
    reasons = {"Account fit": fit, "Buyer role": role, "Engagement": engagement, "Source evidence": channel}
    coverage = sum(map(bool, (industry, buyer, journey, acquisition))) / 4
    total = sum(reasons.values())
    qualified = total >= 70 and coverage >= .75
    return {"value": total, "qualified": qualified, "label": "Qualified" if qualified else
            "Review" if total >= 40 else "Low priority", "reasons": reasons, "coverage": coverage,
            "version": "outcome-calibrated" if rates else "rules-v1"}


def active_rates(db):
    row = db.execute("""SELECT rates FROM learning WHERE id=
                       (SELECT value FROM settings WHERE key='active_learning')""").fetchone()
    return json.loads(row["rates"]) if row else {}


def lead_record(db, lead, minimized=False, rates=None):
    visits = [dict(touch) for touch in db.execute(
        """SELECT t.id,t.source,t.stage,t.occurred_at,t.event_type,c.code AS campaign,c.channel_type
           FROM touches t JOIN campaigns c ON c.id=t.campaign_id WHERE t.contact_id=?
           ORDER BY t.occurred_at,t.id""", (lead["id"],))]
    record = {key: lead[key] for key in ("id", "company", "industry", "owner", "job_role")}
    if not minimized:
        record.update(name=lead["name"], email=lead["email"])
    return {**record, "stage": visits[-1]["stage"] if visits else None, "touches": visits,
            "acquisition_source": visits[0]["source"] if visits else None, "score": score(lead, visits, rates)}


def won_allocations(db, model):
    for deal in db.execute("SELECT * FROM deals WHERE stage='won' AND closed_at IS NOT NULL"):
        close = datetime.fromisoformat(deal["closed_at"])
        touches = db.execute("""SELECT DISTINCT t.id,t.campaign_id,t.occurred_at FROM touches t
            JOIN deal_contacts dc ON dc.contact_id=t.contact_id WHERE dc.deal_id=?
            AND t.occurred_at>=? AND t.occurred_at<=? ORDER BY t.occurred_at,t.id""",
            (deal["id"], (close - timedelta(days=180)).isoformat(), close.isoformat())).fetchall()
        if not touches:
            yield deal, None, deal["amount_minor"]
            continue
        selected = touches[:1] if model == "first" else touches[-1:] if model == "last" else touches
        share, remainder = divmod(deal["amount_minor"], len(selected))
        for index, touch in enumerate(selected):
            yield deal, touch, share + (index < remainder)


def report(db, model, group_by, period, metric="won_revenue"):
    bounds = period_boundaries(period)
    campaigns = {r["id"]: dict(r) for r in db.execute("SELECT * FROM campaigns")}
    rows = defaultdict(lambda: {"spend_minor": 0, "won_minor": 0, "pipeline_minor": 0,
                                "leads": 0, "qualified": 0})
    mapping = {"channel": "source", "industry": "industry", "campaign": "code",
               "channel_type": "channel_type"}

    def group(campaign_id):
        if campaign_id is None:
            return "Unattributed"
        campaign = campaigns[campaign_id]
        return (SOURCES[campaign["source"]][0] if group_by == "channel" else
                f'{SOURCES[campaign["source"]][0]} / {campaign["code"]}' if group_by == "campaign" else
                campaign[mapping[group_by]])

    for row in db.execute("SELECT * FROM spend WHERE spend_date>=? AND spend_date<?", bounds):
        rows[group(row["campaign_id"])]["spend_minor"] += row["amount_minor"]
    for deal, touch, amount in won_allocations(db, model):
        if day_in(deal["closed_at"], bounds):
            rows[group(touch["campaign_id"] if touch else None)]["won_minor"] += amount
    rates = active_rates(db)
    for lead in db.execute("SELECT * FROM contacts"):
        first = db.execute("SELECT * FROM touches WHERE contact_id=? ORDER BY occurred_at,id LIMIT 1",
                           (lead["id"],)).fetchone()
        if first and day_in(first["occurred_at"], bounds):
            bucket = rows[group(first["campaign_id"])]
            bucket["leads"] += 1
            bucket["qualified"] += lead_record(db, lead, True, rates)["score"]["qualified"]
    for deal in db.execute("SELECT * FROM deals WHERE stage='open'"):
        if day_in(deal["created_at"], bounds):
            touch = db.execute("""SELECT t.campaign_id FROM touches t JOIN deal_contacts dc
                ON dc.contact_id=t.contact_id WHERE dc.deal_id=? AND t.occurred_at<=?
                ORDER BY t.occurred_at,t.id LIMIT 1""", (deal["id"], deal["created_at"])).fetchone()
            rows[group(touch["campaign_id"] if touch else None)]["pipeline_minor"] += deal["amount_minor"]
    result = []
    for label, bucket in rows.items():
        spend = bucket["spend_minor"]
        cpl = round(spend / bucket["leads"]) if bucket["leads"] else None
        cpql = round(spend / bucket["qualified"]) if bucket["qualified"] else None
        values = {"won_revenue": bucket["won_minor"], "cost_per_qualified_lead": cpql,
                  "cost_per_lead": cpl, "leads": bucket["leads"], "pipeline": bucket["pipeline_minor"]}
        result.append({"label": label, **bucket, "cost_per_lead_minor": cpl,
                       "cost_per_qualified_lead_minor": cpql,
                       "roas": round(bucket["won_minor"] / spend, 3) if spend else None,
                       "value": values[metric]})
    return {"model": model, "group_by": group_by, "period": period, "bounds": bounds, "metric": metric,
            "unit": "count" if metric == "leads" else "INR minor units",
            "rows": sorted(result, key=lambda row: (row["value"] is None, -(row["value"] or 0), row["label"])),
            "time_basis": {"won": "close_date", "pipeline": "creation_date", "leads": "first_touch",
                           "spend": "spend_date"}, "source_mode": "sample"}


def recovery(db, model):
    cohorts = defaultdict(lambda: {"spend_minor": 0, "by_age": defaultdict(int)})
    for row in db.execute("SELECT campaign_id,spend_date,amount_minor FROM spend"):
        cohorts[(row["campaign_id"], row["spend_date"][:7])]["spend_minor"] += row["amount_minor"]
    unmatched = 0
    for deal, touch, amount in won_allocations(db, model):
        if not touch:
            unmatched += amount
            continue
        start = datetime.fromisoformat(touch["occurred_at"]).astimezone(IST)
        end = datetime.fromisoformat(deal["closed_at"]).astimezone(IST)
        key = (touch["campaign_id"], start.strftime("%Y-%m"))
        if key not in cohorts:
            unmatched += amount
            continue
        age = (end.year - start.year) * 12 + end.month - start.month
        cohorts[key]["by_age"][age] += amount
    summary = defaultdict(lambda: {"spend_minor": 0, "by_age": defaultdict(int)})
    for (_, month), item in cohorts.items():
        summary[month]["spend_minor"] += item["spend_minor"]
        for age, amount in item["by_age"].items():
            summary[month]["by_age"][age] += amount
    rows = []
    for month, item in sorted(summary.items()):
        cumulative, recovered = 0, None
        months = []
        for age, value in sorted(item["by_age"].items()):
            cumulative += value
            months.append({"month_age": age, "cumulative_minor": cumulative})
            if recovered is None and item["spend_minor"] and cumulative >= item["spend_minor"]:
                recovered = age
        rows.append({"month": month, "spend_minor": item["spend_minor"], "recovered_month": recovered,
                     "won_minor": cumulative, "curve": months})
    return {"rows": rows, "unmatched_minor": unmatched, "basis": "Attributed booked revenue"}


PLANS = {
    "linkedin": (400_000, 500_000, 210, .045, 550_000, 4),
    "google": (300_000, 410_000, 170, .036, 460_000, 3),
    "meta": (200_000, 350_000, 240, .014, 340_000, 5),
    "offline": (100_000, 160_000, 60, .055, 650_000, 5),
    "website": (50_000, 120_000, 95, .04, 410_000, 3),
}


def forecast(source, spend, rates, incremental=True):
    baseline, scale, coefficient, win_rate, deal_value, lag = PLANS[source]
    win_rate = rates.get(source, win_rate)
    start = baseline if incremental else 0
    expected = coefficient * (math.log1p((start + spend) / scale) - math.log1p(start / scale))
    scenarios = []
    for name, factor in (("low", .75), ("base", 1), ("high", 1.25)):
        leads = expected * factor
        deals = leads * min(1, win_rate * factor)
        revenue = round(deals * deal_value * 100)
        scenarios.append({"name": name, "leads": round(leads, 2), "deals": round(deals, 2),
                          "revenue_minor": revenue,
                          "recovery_month": lag if spend and revenue >= spend * 100 else None})
    return {"source": source, "spend_inr": spend, "baseline_inr": start, "lag_months": lag,
            "assumption": "Sensitivity scenarios; all booked revenue recognized at the stated lag.",
            "scenarios": scenarios}


def allocate(total, rates):
    budget = {channel: 0 for channel in PLANS}
    upper = {channel: params[0] * 2 for channel, params in PLANS.items()}
    if total > sum(upper.values()):
        raise ValueError("Budget exceeds the sum of channel capacity limits.")
    remaining = total
    while remaining:
        step = min(10_000, remaining)
        choices = {channel: min(step, upper[channel] - amount) for channel, amount in budget.items()}

        def gain(channel):
            amount, extra = budget[channel], choices[channel]
            return (forecast(channel, amount+extra, rates, False)["scenarios"][1]["revenue_minor"]
                    - forecast(channel, amount, rates, False)["scenarios"][1]["revenue_minor"]) / extra

        best = max((channel for channel in choices if choices[channel]), key=gain)
        budget[best] += choices[best]
        remaining -= choices[best]
    impact = []
    for channel, amount in budget.items():
        baseline = PLANS[channel][0]
        current = forecast(channel, baseline, rates, False)["scenarios"][1]["revenue_minor"]
        proposed = forecast(channel, amount, rates, False)["scenarios"][1]["revenue_minor"]
        impact.append({"source": channel, "current_inr": baseline, "proposed_inr": amount,
                       "change_inr": amount-baseline, "revenue_change_minor": proposed-current,
                       "projected_revenue_minor": proposed})
    return {"total_inr": total, "rows": impact, "objective": "Expected booked revenue",
            "method": "Greedy marginal allocation with channel capacity limits."}
