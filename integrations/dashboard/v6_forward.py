"""Read-only paper-ledger projection and append-only sampled operating evidence.

Stdlib only. Does not import the trading runtime, retrieve prices, send notices,
or change source databases. Journal writes use a separately configured path.
"""
from contextlib import closing
from datetime import datetime, timezone
import hashlib
import json
import math
from pathlib import Path
import sqlite3
from zoneinfo import ZoneInfo


def read(path):
    with Path(path).open("rb") as stream:
        raw = stream.read(1_000_001)
    if len(raw) > 1_000_000:
        raise ValueError("Forward JSON exceeds size limit")
    return json.loads(raw)


def number(value):
    return float(value) if isinstance(value, (float, int)) and not isinstance(value, bool) and math.isfinite(value) else None


def stamp(value):
    if not isinstance(value, str):
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        return parsed.isoformat() if parsed.tzinfo else None
    except ValueError:
        return None


def age(value, now):
    value = stamp(value)
    return (now - datetime.fromisoformat(value)).total_seconds() if value else None


def connect(path):
    path = Path(path)
    if path.is_symlink() or not path.is_file():
        raise ValueError("Expected existing regular ledger file")
    db = sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True, timeout=5)
    db.execute("PRAGMA query_only=ON")
    return db


def quote_evidence(key, kind, quote, trigger=None):
    bid, ask = number(quote.get("bid")), number(quote.get("ask"))
    received = stamp(quote.get("received_at"))
    sip = quote.get("sip_timestamp_ns")
    quote_time = None
    if isinstance(sip, int) and not isinstance(sip, bool):
        try:
            quote_time = datetime.fromtimestamp(sip / 1e9, timezone.utc).isoformat()
        except (ValueError, OverflowError, OSError):
            pass
    delta = age(quote_time, datetime.fromisoformat(received)) if received else None
    after = stamp(trigger)
    temporal = (delta is not None and 0 <= delta <= 30
                and (not after or datetime.fromisoformat(quote_time) >= datetime.fromisoformat(after)))
    valid = (bid is not None and ask is not None and 0 < bid <= ask
             and (number(quote.get("bid_size")) or 0) > 0 and (number(quote.get("ask_size")) or 0) > 0
             and temporal)
    receipt = quote.get("receipt") or {}
    hashes = receipt.get("page_sha256", [])
    receipt_present = (receipt.get("complete") is True and isinstance(hashes, list) and bool(hashes)
                       and all(isinstance(h, str) and len(h) == 64 for h in hashes))
    return dict(positionKey=key, kind=kind, contract=str(quote.get("contract", "")),
                bid=bid, ask=ask, receivedAt=received, quoteAt=quote_time,
                ageSeconds=delta, triggerAt=after, valid=bool(valid),
                receiptPresent=receipt_present, pageHashes=hashes if receipt_present else [])


def collect_forward(state, *, now=None, evidence=None):
    now = now or datetime.now(timezone.utc)
    state = Path(state)
    if evidence and Path(evidence).resolve().is_relative_to(state.resolve()):
        raise ValueError("Evidence journal must be separate from trading state")
    status, relay = read(state / "status.json"), read(state / "relay.json")
    if (status.get("schema") != "v6-forward-status-v1" or status.get("experimental") is not True
            or status.get("broker_orders") is not False or status.get("replay") is not False):
        raise ValueError("Expected experimental forward paper state")
    issues, quotes = [], []
    with closing(connect(state / "portfolio.sqlite3")) as db:
        db.execute("BEGIN")
        counts = dict(db.execute("SELECT state,count(*) FROM positions GROUP BY state"))
        equity = number(float(db.execute("SELECT value FROM metadata WHERE key='equity'").fetchone()[0]))
        cycle_count, last_cycle = db.execute("SELECT count(*),max(recorded_at) FROM cycles").fetchone()
        outbox = dict(db.execute("SELECT status,count(*) FROM outbox GROUP BY status"))
        rows = db.execute("SELECT key,symbol,state,payload FROM positions ORDER BY (state='closed'),json_extract(payload,'$.opened_at') DESC LIMIT 100").fetchall()
        closes = db.execute("SELECT key,recorded_at,kind,payload FROM events ORDER BY recorded_at DESC LIMIT 100").fetchall()
        # Projection avoids transferring enormous candidate panels to the publisher.
        cycles = db.execute("SELECT bar,recorded_at,json_extract(payload,'$.outcomes') FROM cycles ORDER BY recorded_at DESC LIMIT 100").fetchall()
        rolls = db.execute("SELECT sum(json_extract(payload,'$.rolls')) FROM positions").fetchone()[0]
    positions = []
    for key, symbol, current_state, raw in rows:
        p = json.loads(raw)
        entry = p.get("entry_quote") or {}
        q = quote_evidence(key, "current_leg_entry", entry)
        quotes.append(q)
        factor = number(p.get("return_factor"))
        positions.append(dict(id=key, symbol=symbol, contract=str(p.get("contract", "")),
            state=current_state, strategy=str(p.get("strategy", "")), openedAt=stamp(p.get("opened_at")),
            allocation=number(p.get("size_fraction")), entryAsk=number(entry.get("ask")),
            entryQuoteAt=stamp(entry.get("received_at")), rolls=int(p.get("rolls", 0)),
            realizedReturn=factor - 1 if current_state == "closed" and factor is not None else None,
            unrealizedReturn=None, triggerReason=p.get("trigger_reason")))
    events = []
    for key, at, kind, raw in closes:
        p = json.loads(raw)
        q = quote_evidence(key, "leg_close", p.get("exit_quote") or {}, p.get("trigger_at"))
        quotes.append(q)
        factor = number(p.get("return_factor"))
        events.append(dict(id=key, at=stamp(at), kind=kind, contract=str(p.get("contract", "")),
            reason=str(p.get("reason", "")), triggerAt=stamp(p.get("trigger_at")),
            quoteReceivedAt=q["receivedAt"], quoteAgeSeconds=q["ageSeconds"],
            bid=q["bid"], legReturn=factor - 1 if factor is not None else None))
    cycle_rows = []
    for bar, at, raw in cycles:
        outcomes = json.loads(raw or "[]")
        cycle_rows.append(dict(bar=str(bar), at=stamp(at), selected=len(outcomes),
            opened=sum(o.get("status") == "opened" for o in outcomes),
            unfilled=sum(o.get("status") == "unfilled" for o in outcomes)))
    relay_age = age(relay.get("at"), now)
    status_age = age(status.get("checked_at"), now)
    if status.get("status") == "failed":
        issues.append("Latest paper pass failed")
    if relay.get("status") != "sent" or relay_age is None or not 0 <= relay_age <= 180:
        issues.append("Relay is stale or unsuccessful; delivery is unconfirmed")
    local = now.astimezone(ZoneInfo("America/New_York"))
    next_due = (status.get("next_session") and local.date().isoformat() >= status["next_session"]
                and (local.hour, local.minute) >= (9, 51))
    idle = status.get("phase") == "outside_market_hours"
    if status_age is None or status_age < 0 or (not idle and status_age > 1800) or (idle and next_due):
        issues.append("Paper status is stale or has an invalid timestamp")
    invalid = sum(not q["valid"] for q in quotes)
    if invalid:
        issues.append(f"{invalid} sampled quote records failed price/time checks")
    result = dict(schemaVersion=1, observedAt=now.isoformat(), modelSha256=status.get("model_sha256"),
        status=str(status.get("status", "unknown")), phase=str(status.get("phase", "unknown")),
        checkedAt=stamp(status.get("checked_at")), nextSession=status.get("next_session"),
        dataThrough=status.get("data_through"), elapsedSeconds=number(status.get("elapsed_seconds")),
        counts=counts, totalPositions=sum(counts.values()), cycles=cycle_count, lastCycleAt=stamp(last_cycle),
        realizedContribution=equity - 1 if equity is not None else None, totalRolls=int(rolls or 0),
        outbox=outbox, relay=dict(status=str(relay.get("status", "unknown")), at=stamp(relay.get("at")), events=number(relay.get("events"))),
        positions=positions, events=events, recentCycles=cycle_rows,
        quoteCoverage=dict(observed=len(quotes), valid=sum(q["valid"] for q in quotes),
            withReceipts=sum(q["receiptPresent"] for q in quotes)),
        history=None, issues=issues,
        limitations=["Fractional paper ask/bid executions include 0.15% modeled cost per side; no broker orders.",
            "Realized contribution is closed-position P&L divided by starting portfolio capital. Open positions have no current valuation.",
            "Tables retain up to 100 positions (open first), 100 closed legs and 100 allocation cycles; headline counts cover the full ledger.",
            "Quote checks cover stored current-entry and recent close records. Receipt presence does not verify raw-page bytes or complete historical roll coverage.",
            "Operating history is sampled at publisher refreshes; brief transitions between samples may be missed."])
    if evidence:
        result["history"] = record_evidence(evidence, result, quotes)
    return result


def record_evidence(path, snapshot, quotes):
    path = Path(path)
    if path.is_symlink():
        raise ValueError("Evidence journal must not be a symlink")
    path.parent.mkdir(parents=True, exist_ok=True)
    observed = snapshot["observedAt"]
    payload = {k: v for k, v in snapshot.items() if k not in ("observedAt", "history")}
    raw = json.dumps(payload, sort_keys=True, allow_nan=False)
    key = hashlib.sha256(raw.encode()).hexdigest()
    with closing(sqlite3.connect(path, timeout=5)) as db, db:
        db.executescript("""
            CREATE TABLE IF NOT EXISTS samples(id TEXT PRIMARY KEY, observed_at TEXT, status_at TEXT, status TEXT, phase TEXT, payload TEXT);
            CREATE TABLE IF NOT EXISTS quotes(id TEXT PRIMARY KEY, observed_at TEXT, payload TEXT);
        """)
        db.execute("INSERT OR IGNORE INTO samples VALUES(?,?,?,?,?,?)",
            (key, observed, snapshot["checkedAt"], snapshot["status"], snapshot["phase"], raw))
        for quote in quotes:
            raw_quote = json.dumps(quote, sort_keys=True, allow_nan=False)
            db.execute("INSERT OR IGNORE INTO quotes VALUES(?,?,?)",
                (hashlib.sha256(raw_quote.encode()).hexdigest(), observed, raw_quote))
        samples, first = db.execute("SELECT count(*),min(observed_at) FROM samples").fetchone()
        failures = db.execute("SELECT count(DISTINCT status_at) FROM samples WHERE status='failed'").fetchone()[0]
        quote_count = db.execute("SELECT count(*) FROM quotes").fetchone()[0]
        recent = [dict(at=at, status=status, phase=phase) for at, status, phase in db.execute(
            "SELECT status_at,status,phase FROM samples GROUP BY status_at,status,phase ORDER BY status_at DESC LIMIT 30")]
    path.chmod(0o600)
    return dict(samples=samples, firstObservedAt=first, failedPassesObserved=failures,
                uniqueQuotes=quote_count, recent=recent)


def collect_delivery(database, *, now=None):
    now = now or datetime.now(timezone.utc)
    with closing(connect(database)) as db:
        counts = dict(db.execute("SELECT status,count(*) FROM v6_notices GROUP BY status"))
        oldest = db.execute("SELECT min(created_at) FROM v6_notices WHERE status='pending'").fetchone()[0]
    return dict(observedAt=now.isoformat(), counts=counts, oldestPendingAt=stamp(oldest))
