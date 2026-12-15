import os
from datetime import datetime, timezone

import httpx
from fastapi import HTTPException

from .domain import active_rates, audit, database, lead_record, now

HOST = "https://api.hubapi.com"


def configured():
    return bool(not os.getenv("VERCEL") and os.getenv("HUBSPOT_TEST_TOKEN") and
                os.getenv("HUBSPOT_TEST_PORTAL_ID"))


def public_request(row):
    return {"id": row["id"], "lead_id": row["contact_id"], "status": row["status"],
            "remote_id": row["remote_id"]}


def provider(method, path, **kwargs):
    if not configured():
        raise HTTPException(503, "HubSpot test credentials are not configured.")
    try:
        with httpx.Client(base_url=HOST, timeout=8, headers={
            "Authorization": f'Bearer {os.environ["HUBSPOT_TEST_TOKEN"]}',
        }) as client:
            details = client.get("/account-info/v3/details")
            details.raise_for_status()
            expected = os.environ["HUBSPOT_TEST_PORTAL_ID"]
            if str(details.json().get("portalId")) != expected:
                raise HTTPException(409, "HubSpot credentials do not match the configured test portal.")
            result = client.request(method, path, **kwargs)
            result.raise_for_status()
            return result.json()
    except (httpx.HTTPError, ValueError) as exc:
        raise HTTPException(502, "HubSpot did not confirm the operation. Verify the portal and app permissions.") from exc


def approve(request_id, actor):
    with database() as db:
        db.execute("BEGIN IMMEDIATE")
        request = db.execute("SELECT * FROM crm_requests WHERE id=?", (request_id,)).fetchone()
        if not request:
            raise HTTPException(404, "Push request not found.")
        if request["status"] == "pushed":
            return public_request(request)
        if not configured():
            raise HTTPException(503, "HubSpot test credentials are not configured.")
        contact = db.execute("SELECT * FROM contacts WHERE id=?", (request["contact_id"],)).fetchone()
        lead = lead_record(db, contact, rates=active_rates(db))
        if not lead["score"]["qualified"]:
            raise HTTPException(422, "This lead is no longer qualified.")
        domain = lead["email"].split("@")[-1]
        if domain not in {"example.com", "example.org", "example.net"} and not domain.endswith(".test"):
            raise HTTPException(422, "The demo CRM accepts synthetic contacts only.")
        if request["status"] == "processing":
            started = datetime.fromisoformat(request["created_at"])
            if (datetime.now(timezone.utc) - started).total_seconds() < 45:
                raise HTTPException(409, "Another approval is in progress. Retry after 45 seconds.")
        db.execute("UPDATE crm_requests SET status='processing',created_at=? WHERE id=?", (now(), request_id))
        audit(db, actor, "crm_approve", request_id)
    first, _, last = lead["name"].partition(" ")
    reasons = "; ".join(f"{key}: {value}" for key, value in lead["score"]["reasons"].items())
    payload = {"inputs": [{"id": lead["email"], "idProperty": "email", "properties": {
        "email": lead["email"], "firstname": first, "lastname": last, "company": lead["company"],
        os.getenv("HUBSPOT_SCORE_PROPERTY", "leadmaxx_score"): str(lead["score"]["value"]),
        os.getenv("HUBSPOT_REASON_PROPERTY", "leadmaxx_score_reasons"): reasons,
    }}]}
    try:
        pushed = provider("POST", "/crm/v3/objects/contacts/batch/upsert", json=payload)
        results = pushed.get("results", [])
        if len(results) != 1 or not (remote_id := results[0].get("id")):
            raise HTTPException(502, "HubSpot did not return a confirmed contact ID.")
    except HTTPException:
        with database() as db:
            db.execute("UPDATE crm_requests SET status='retry' WHERE id=?", (request_id,))
            audit(db, actor, "crm_unconfirmed", request_id)
        raise
    with database() as db:
        db.execute("UPDATE crm_requests SET status='pushed',remote_id=? WHERE id=?", (str(remote_id), request_id))
        audit(db, actor, "crm_pushed", request_id)
        return public_request(db.execute("SELECT * FROM crm_requests WHERE id=?", (request_id,)).fetchone())


def sync(actor):
    remote = os.getenv("HUBSPOT_DEMO_DEAL_ID", "")
    local = os.getenv("HUBSPOT_LOCAL_DEAL_ID", "")
    if not remote.isdecimal() or not local.isdecimal():
        raise HTTPException(503, "Map the numeric remote and local demo deal IDs before syncing.")
    with database() as db:
        row = db.execute("SELECT external_id FROM deals WHERE id=?", (int(local),)).fetchone()
        if not row or row["external_id"] not in {None, remote}:
            raise HTTPException(409, "Local deal is unavailable or already mapped to another portal record.")
    deal = provider("GET", f"/crm/v3/objects/deals/{remote}", params={"properties": "dealstage,closedate"})
    props = deal.get("properties") or {}
    stage_id = props.get("dealstage")
    if stage_id in os.getenv("HUBSPOT_WON_STAGE_IDS", "closedwon").split(","):
        stage = "won"
    elif stage_id in os.getenv("HUBSPOT_LOST_STAGE_IDS", "closedlost").split(","):
        stage = "lost"
    else:
        return {"status": "ignored", "reason": "Deal is not in a configured won or lost stage."}
    try:
        closed_at = datetime.fromisoformat(props["closedate"]).astimezone(timezone.utc).isoformat()
        updated = datetime.fromisoformat(deal["updatedAt"]).astimezone(timezone.utc).isoformat()
    except (ValueError, KeyError, TypeError) as exc:
        raise HTTPException(502, "The closed HubSpot deal is missing a valid date.") from exc
    with database() as db:
        db.execute("BEGIN IMMEDIATE")
        conflict = db.execute("SELECT id FROM deals WHERE external_id=? AND id!=?", (remote, int(local))).fetchone()
        if conflict:
            raise HTTPException(409, "Remote deal is already mapped to another local deal.")
        changed = db.execute("""UPDATE deals SET stage=?,closed_at=?,external_id=?,crm_updated_at=?
            WHERE id=? AND (external_id IS NULL OR external_id=?)
            AND (crm_updated_at IS NULL OR crm_updated_at<?)""",
            (stage, closed_at, remote, updated, int(local), remote, updated)).rowcount
        if changed:
            audit(db, actor, "crm_outcome", local)
        return {"status": "synced" if changed else "unchanged", "deal_id": int(local), "stage": stage}
