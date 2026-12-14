"""One-time import of wb_AHSnipe's history into wb_Trader facts.

  python import_v1.py --machine pc <wb_AHSnipe.lua> [--tsm TradeSkillMaster.lua] [--sync DIR]
  python import_v1.py --machine deck <wb_AHSnipe.lua> [--sync DIR]

Writes sync/facts/v1.<machine>/import.jsonl. It's a one-time import: if that file exists it
stops, unless you pass --replace (rebuilds the file from the saved data you give it).

What comes over:
  ledger buys, posts, sales, expired   -> bought, posted, sold, expired (the same kinds the game writes)
  TSM AH buys and sales before the
  ledger started, and hand buys after  -> bought / sold with src = "tsm" or "hand"
  per Buy % win stats                  -> v1_tune      (item, buy_pct, won, lost, units)
  live market samples                  -> v1_market    (item, price)
  thin dips                            -> v1_dip       (as recorded)
  missed deals                         -> v1_missed    (day, item, in_units, in_profit, out_units, out_profit)
  AH time per day / per item           -> v1_ah_time, v1_item_time
  maxes and settings                   -> setting      (name, item?, value)
Rows with no time of their own are stamped with the last time wb_AHSnipe was used.
  the last favorites list seen         -> favorites    (items)
Sales get the same mail key wb_AHSnipe's profit report uses, so a sale seen on both
machines is counted once.
"""
import argparse
import os
import re
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import luadata  # noqa: E402
from factlog import DEFAULT_SYNC, write_facts  # noqa: E402

AH_CUT = 0.05
HAND_MATCH_SECS = 120


def load(path):
    return luadata.load(path)


def tsm_rows(db, suffix):
    out = []
    for k in db or {}:
        if not (isinstance(k, str) and k.startswith("r@") and k.endswith("@internalData@" + suffix)):
            continue
        lines = (db[k] or "").split("\n")
        head = lines[0].split(",") if lines else []
        for line in lines[1:]:
            parts = line.split(",")
            if not line or len(parts) != len(head):
                continue
            r = dict(zip(head, parts))
            m = re.match(r"i:(\d+)", r.get("itemString", ""))
            if not m or r.get("source") != "Auction":
                continue
            out.append({"item": int(m.group(1)), "qty": int(r.get("quantity") or 0),
                        "price": int(r.get("price") or 0), "t": int(r.get("time") or 0)})
    return out


def name_ids(G, tsm_db):
    """Item ids by name, from the log's names and ledger rows that have both."""
    ids = {}
    log = G.get("wb_AHSnipeLog") or {}
    for i, n in (log.get("names") or {}).items():
        ids[n] = i
    led = (G.get("wb_AHSnipeDB") or {}).get("ledger") or {}
    for k in ("sales", "expired"):
        for r in led.get(k) or []:
            if r.get("id") and r.get("name"):
                ids[strip_count(r["name"])] = r["id"]
    return ids


def strip_count(name):
    return re.sub(r" \(\d+\)$", "", name or "")


def tsm_names(db):
    """name -> item ids, from TSM's mail tables, whose keys are "<name>\\1i:<id>\\1<qty>\\1<price>"."""
    out = {}

    def walk(t, depth):
        if depth > 10 or not isinstance(t, dict):
            return
        for k, v in t.items():
            if isinstance(k, str) and "\x01i:" in k:
                parts = k.split("\x01")
                m = re.match(r"i:(\d+)$", parts[1]) if len(parts) > 1 else None
                if m:
                    out.setdefault(parts[0], set()).add(int(m.group(1)))
            walk(v, depth + 1)
    walk(db or {}, 0)
    return out


def sale_key(name, qty, gross, ts):
    # Same key as wb_AHSnipe's profit report (archive/wb_AHSnipe/tools/profit_report.py) used to merge the two machines' ledgers.
    return f"mail:{name or ''}|{qty}|{gross}|{int(ts) // 600}"


def build(G, tsm_db=None, now=None):
    """Facts without ids, from one machine's wb_AHSnipe saved data."""
    DB = G.get("wb_AHSnipeDB") or {}
    led = DB.get("ledger") or {}
    # Rows with no time of their own (settings, totals) get the time wb_AHSnipe was last
    # used, so anything set later in wb_Trader is newer and wins.
    seen_t = [r.get("ts") or 0 for k in ("buys", "sales", "posts", "expired") for r in led.get(k) or []]
    log = G.get("wb_AHSnipeLog") or {}
    seen_t += [r.get("at") or 0 for r in (log.get("favs") or [])[-1:]]
    seen_t += [r.get("ts") or 0 for r in (log.get("rows") or [])[-1:] if isinstance(r, dict)]
    now = int(max(seen_t) if seen_t and max(seen_t) > 0 else (now or time.time()))
    start = led.get("start") or now
    facts, skipped = [], 0
    by_name = name_ids(G, tsm_db)
    for name, ids in tsm_names(tsm_db).items():
        if len(ids) == 1 and name not in by_name:
            by_name[name] = next(iter(ids))

    def item_of(row):
        if row.get("id"):
            return row["id"]
        name = strip_count(row.get("name"))
        return by_name.get(name)

    for b in led.get("buys") or []:
        f = {"t": b["ts"], "kind": "bought", "item": b["id"], "qty": b["qty"], "total": b["unit"] * b["qty"],
             "src": b.get("src") or "snipe"}
        if b.get("mmax"):
            f["model_max"] = b["mmax"]
        facts.append(f)
    for p in led.get("posts") or []:
        facts.append({"t": p["ts"], "kind": "posted", "item": p["id"], "qty": p["qty"], "price": p["price"],
                      "deposit": p.get("dep") or 0})
    for s in led.get("sales") or []:
        gross = s.get("gross") or s["net"]
        f = {"t": s["ts"], "kind": "sold", "mail_id": sale_key(s.get("name"), s["qty"], gross, s["ts"]),
             "item": item_of(s), "qty": s["qty"], "gross": gross, "cut": gross - s["net"],
             "deposit_back": s.get("dep") or 0}
        if not f["item"]:
            skipped += 1
            f.pop("item")
            f["name"] = strip_count(s.get("name"))
        facts.append(f)
    for x in led.get("expired") or []:
        item = item_of(x)
        if not item:
            skipped += 1
            continue
        facts.append({"t": x["ts"], "kind": "expired", "item": item, "qty": x.get("qty") or 0,
                      "mail_id": f"mailx:{x.get('name') or ''}|{x.get('qty') or 0}|{int(x['ts']) // 600}"})

    # TSM: everything before the ledger started, and AH buys by hand after it.
    if tsm_db is not None:
        snipes = [(b["id"], b["qty"], b["ts"]) for b in led.get("buys") or []]
        for r in tsm_rows(tsm_db, "csvBuys"):
            if r["t"] < start:
                src = "tsm"
            elif any(i == r["item"] and q == r["qty"] and abs(ts - r["t"]) <= HAND_MATCH_SECS for i, q, ts in snipes):
                continue
            else:
                src = "hand"
            facts.append({"t": r["t"], "kind": "bought", "item": r["item"], "qty": r["qty"],
                          "total": r["price"] * r["qty"], "src": src})
        for r in tsm_rows(tsm_db, "csvSales"):
            if r["t"] >= start:
                continue  # the ledger has these from the mail
            net = r["price"] * r["qty"]  # TSM sale prices are already after the cut
            gross = round(net / (1 - AH_CUT))
            facts.append({"t": r["t"], "kind": "sold", "mail_id": f"tsm:{r['item']}|{r['qty']}|{r['t']}",
                          "item": r["item"], "qty": r["qty"], "gross": gross, "cut": gross - net,
                          "deposit_back": 0, "src": "tsm"})

    for item, by_pct in (DB.get("tune") or {}).items():
        for pct, w in by_pct.items():
            facts.append({"t": now, "kind": "v1_tune", "item": item, "buy_pct": pct, "won": w.get("won", 0),
                          "lost": w.get("lost", 0), "units": w.get("units", 0)})
    for item, m in (DB.get("mkt") or {}).items():
        for r in m.get("recent") or []:
            facts.append({"t": r["ts"], "kind": "v1_market", "item": item, "price": r["p"]})
    for d in DB.get("dips") or []:
        f = {"t": d.get("ts") or now, "kind": "v1_dip"}
        f.update({k: v for k, v in d.items() if k != "ts"})
        facts.append(f)
    for day, items in (DB.get("missed") or {}).items():
        for item, m in items.items():
            facts.append({"t": now, "kind": "v1_missed", "day": day, "item": item,
                          "in_units": m.get("inU", 0), "in_profit": m.get("inP", 0),
                          "out_units": m.get("outU", 0), "out_profit": m.get("outP", 0)})
    for day, secs in (DB.get("ahDays") or {}).items():
        facts.append({"t": now, "kind": "v1_ah_time", "day": day, "secs": secs})
    for item, secs in (DB.get("itemSecs") or {}).items():
        facts.append({"t": now, "kind": "v1_item_time", "item": item, "secs": secs})

    favs = (G.get("wb_AHSnipeLog") or {}).get("favs") or []
    if favs:
        last = favs[-1]
        ids = sorted({int(x.split(":")[0]) for x in (last.get("d") or "").split() if x.split(":")[0].isdigit()})
        if ids:
            facts.append({"t": last.get("at") or now, "kind": "favorites", "items": ids})
    for item, cap in (DB.get("caps") or {}).items():
        facts.append({"t": now, "kind": "setting", "name": "max", "item": item, "value": cap})
    for item, pct in (DB.get("itemPct") or {}).items():
        facts.append({"t": now, "kind": "setting", "name": "buy_pct", "item": item, "value": pct})
    for name, key in (("default_max", "default"), ("min_qty", "minQty"), ("buy_pct", "buyPct"),
                      ("tsm_pct", "tsmPct")):
        if DB.get(key) is not None:
            facts.append({"t": now, "kind": "setting", "name": name, "value": DB[key]})
    return facts, skipped


def number(facts, machine):
    """Give ids in a fixed order, so the same history always gets the same ids."""
    def key(f):
        return (f["t"], f["kind"], str(f.get("item", "")), str(f.get("mail_id", "")), str(f.get("buy_pct", "")),
                str(f.get("day", "")), str(f.get("name", "")), f.get("qty", 0) or 0)
    out = []
    for n, f in enumerate(sorted(facts, key=key), 1):
        f = dict(f)
        f["id"] = f"v1.{machine}:{n}"
        out.append(f)
    return out


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("saved", help="wb_AHSnipe.lua from SavedVariables (or data/<machine>/)")
    ap.add_argument("--machine", required=True, choices=["pc", "deck"])
    ap.add_argument("--tsm", help="TradeSkillMaster.lua from the same SavedVariables folder")
    ap.add_argument("--sync", default=DEFAULT_SYNC)
    ap.add_argument("--now", type=int, help="time to stamp undated rows with (for tests)")
    ap.add_argument("--replace", action="store_true", help="rebuild an existing import")
    a = ap.parse_args(argv)
    target = os.path.join(a.sync, "facts", f"v1.{a.machine}", "import.jsonl")
    if os.path.exists(target):
        if not a.replace:
            print(f"{target} already exists. Pass --replace to rebuild it.")
            return 1
        os.remove(target)
    G = load(a.saved)
    tsm = load(a.tsm).get("TradeSkillMasterDB") if a.tsm else None
    facts, skipped = build(G, tsm, a.now)
    facts = number(facts, a.machine)
    n = write_facts(facts, a.sync, "import.jsonl")
    kinds = {}
    for f in facts:
        kinds[f["kind"]] = kinds.get(f["kind"], 0) + 1
    print(f"v1.{a.machine}: {len(facts)} facts built, {n} new written"
          + (f", {skipped} rows with no item id (sales kept by name)" if skipped else ""))
    for k, c in sorted(kinds.items()):
        print(f"  {k:14} {c}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
