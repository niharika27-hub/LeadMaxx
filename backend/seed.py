from datetime import datetime, timedelta

from .domain import IST, ROOT, SOURCES, database, import_row, utc_text

PEOPLE = [
    ("Maya Shah", "Rockwell Cement", "Cement", "Procurement Director", ("linkedin", "offline", "website")),
    ("Dev Rao", "Harbor Freightworks", "Logistics", "Operations Head", ("google", "linkedin")),
    ("Tara Iyer", "Delta Industrial", "Manufacturing", "Procurement Manager", ("meta", "website")),
    ("Ishan Das", "Crest Media", "Media", "Analyst", ("meta",)),
    ("Nila Rao", "Forge Components", "Manufacturing", "Purchasing Director", ("offline", "google")),
    ("Avi Gill", "Crown Cement", "Cement", "Plant Head", ("google", "website")),
    ("Deya Bose", "Orbital Logistics", "Logistics", "Procurement Head", ("linkedin",)),
    ("Riya Jain", "Southline Works", "Manufacturing", "Engineer", ("meta", "offline")),
]


def initialize():
    with database() as db:
        db.executescript((ROOT / "backend/migrations/001_initial.sql").read_text(encoding="utf-8"))
        db.execute("BEGIN IMMEDIATE")
        if db.execute("SELECT 1 FROM settings WHERE key='seed_v1'").fetchone():
            return
        now = datetime.now(IST)
        for month in range(10, -1, -1):
            year = now.year + (now.month - 1 - month) // 12
            month_number = (now.month - 1 - month) % 12 + 1
            anchor = now.replace(year=year, month=month_number, day=1, hour=10, minute=0, second=0)
            for number, (name, company, industry, job, channels) in enumerate(PEOPLE):
                base_date = anchor + timedelta(days=number)
                if base_date > now:
                    continue
                email = f"{name.split()[0].lower()}.{year}{month_number:02}@example.com"
                for step, source in enumerate(channels):
                    touch_time = base_date + timedelta(days=step * 3)
                    if touch_time > now:
                        continue
                    campaign = f"{source}-{industry.lower()}"
                    import_row(db, {"campaign": campaign, "industry": industry, "name": name,
                               "company": company, "job_role": job, "email": email,
                               "external_id": f"seed-{year}-{month_number}-{number}-{step}",
                               "occurred_at": touch_time.isoformat(), "stage": ("TOFU", "MOFU", "BOFU")[step],
                               "event_type": ("event" if source == "offline" else
                                              ("quote" if step == 2 else "inquiry" if step else "ad_lead"))},
                               source, "leads", None)
                    if source != "website":
                        import_row(db, {"campaign": campaign, "industry": industry,
                                   "spend_date": str(touch_time.date()), "amount_inr":
                                   str(4500 + 1100 * number + 750 * list(SOURCES).index(source))},
                                   source, "spend", None)
                contact_id = db.execute("SELECT id FROM contacts WHERE email=?", (email,)).fetchone()[0]
                owner = "sales_agent" if number == 7 else "rep"
                db.execute("UPDATE contacts SET owner=? WHERE id=?", (owner, contact_id))
                close = base_date + timedelta(days=38 + number * 6)
                stage = "open" if close > now or number == 6 else "won" if number in {0, 1, 4, 5} else "lost"
                amount = (180_000 + 106_400 * number + 6500 * month) * 100
                deal_id = db.execute("""INSERT INTO deals(stage,amount_minor,created_at,closed_at,owner)
                                     VALUES(?,?,?,?,?)""", (stage, amount, utc_text(base_date.isoformat()),
                                     utc_text(close.isoformat()) if stage != "open" else None, owner)).lastrowid
                db.execute("INSERT INTO deal_contacts VALUES(?,?)", (deal_id, contact_id))
        today = str(now.date())
        db.executemany("INSERT OR IGNORE INTO activities VALUES(?,?,?,?,?)", [
            ("rep", today, 5, 250_000, "Synthetic verified meeting register"),
            ("sales_agent", today, 7, 98000, "Synthetic verified agent activity"),
        ])
        db.execute("INSERT INTO settings VALUES('seed_v1','1')")


if __name__ == "__main__":
    initialize()
