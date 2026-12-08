"""wb_Trader fact log, sync side.

  python factlog.py export <SavedVariables/wb_Trader.lua> [--sync DIR]
      Copy new facts out of the game's saved data into sync/facts/<machine>/<date>.jsonl.
      Safe to run any number of times: facts already there (by id) are skipped.

  python factlog.py summary [--sync DIR]
      Count facts per machine and kind, and show the basis the next plan would carry.

The basis (cost basis, mail seen, last fact counted per machine) uses account(),
a line-for-line copy of the core's Core.Account; tests check they agree on random
facts. Standard library only (lupa is needed for the tests, not here).
"""
import argparse
import datetime
import json
import os
import re
import sys

import luadata

HERE = os.path.dirname(os.path.abspath(__file__))
ADDON = os.path.join(HERE, "..", "wb_Trader")
DEFAULT_SYNC = os.path.join(HERE, "..", "..", "sync")
MAIL_KEEP_DAYS = 31  # mail lives 30 days, so older mail ids can't come back


def lua_runtime():
    """A Lua state with the core and the fact log loaded, as the game loads them (tests only)."""
    import lupa
    L = lupa.LuaRuntime(unpack_returned_tuples=True)
    ns = L.table()
    for name in ("core.lua", "facts.lua"):
        with open(os.path.join(ADDON, name), encoding="utf-8") as f:
            L.execute(f.read(), "wb_Trader", ns)
    return L, ns


def py(x):
    """Lua value to Python (tables with 1..n keys become lists). Tests only."""
    import lupa
    if lupa.lua_type(x) != "table":
        return x
    keys = list(x.keys())
    if keys and all(isinstance(k, int) for k in keys) and sorted(keys) == list(range(1, len(keys) + 1)):
        return [py(x[k]) for k in sorted(keys)]
    return {k: py(v) for k, v in x.items()}


def to_lua(L, x):
    if isinstance(x, dict):
        t = L.table()
        for k, v in x.items():
            t[k] = to_lua(L, v)
        return t
    if isinstance(x, (list, tuple)):
        t = L.table()
        for i, v in enumerate(x, 1):
            t[i] = to_lua(L, v)
        return t
    return x


def split_id(fid):
    m, _, n = str(fid).rpartition(":")
    return m, int(n) if n.isdigit() else None


def day_of(t):
    return datetime.datetime.fromtimestamp(t or 0, datetime.timezone.utc).strftime("%Y-%m-%d")


# ---------------------------------------------------------------- reading and writing


def read_saved(path, data=None):
    """Facts from the game's saved data file (wb_TraderFacts). data: the file already loaded."""
    saved = (data if data is not None else luadata.load(path)).get("wb_TraderFacts")
    if not isinstance(saved, dict):
        return []
    rows = saved.get("rows") or []
    return rows if isinstance(rows, list) else list(rows.values())


def load_facts(sync_dir):
    """Every fact in sync/facts/, each id once, oldest first."""
    seen, out = set(), []
    root = os.path.join(sync_dir, "facts")
    if not os.path.isdir(root):
        return out
    for machine in sorted(os.listdir(root)):
        d = os.path.join(root, machine)
        if not os.path.isdir(d):
            continue
        for name in sorted(os.listdir(d)):
            if not name.endswith(".jsonl"):
                continue
            with open(os.path.join(d, name), encoding="utf-8") as f:
                for line in f:
                    line = line.strip()
                    if not line:
                        continue
                    fact = json.loads(line)
                    if fact["id"] not in seen:
                        seen.add(fact["id"])
                        out.append(fact)
    out.sort(key=lambda f: (f.get("t") or 0, split_id(f["id"])[0], split_id(f["id"])[1] or 0))
    return drop_tsm_doubles(out)


HAND_WINDOW = 180  # seconds between TSM's record of a buy and wb_Trader's


def drop_tsm_doubles(facts):
    """TSM records every AH buy on the PC, and the import calls those it can't match to
    wb_AHSnipe "hand" buys. Buys wb_Trader made are already facts, so a hand buy whose item
    and quantity match wb_Trader buys within HAND_WINDOW (one buy, or several TSM rolled
    into one row) is the same purchase and is dropped."""
    live = [f for f in facts if f.get("kind") == "bought" and f.get("item") and not f["id"].startswith("v1.")]
    used = set()
    drop = set()
    for h in facts:
        if not (h.get("kind") == "bought" and h.get("src") == "hand" and h["id"].startswith("v1.")):
            continue
        near = [b for b in live if b["id"] not in used and b["item"] == h.get("item")
                and abs((b.get("t") or 0) - (h.get("t") or 0)) <= HAND_WINDOW]
        same = next((b for b in near if b.get("qty") == h.get("qty")), None)
        group = [same] if same else (near if near and sum(b.get("qty") or 0 for b in near) == h.get("qty") else [])
        if group:
            used.update(b["id"] for b in group)
            drop.add(h["id"])
    return [f for f in facts if f["id"] not in drop]


def write_facts(facts, sync_dir, file_name=None):
    """Append facts not already in sync/, one folder per machine, one file per UTC day
    (or one named file, for imports). Returns how many were new."""
    have = {f["id"] for f in load_facts(sync_dir)}
    by_file = {}
    for f in facts:
        if f["id"] in have:
            continue
        have.add(f["id"])
        machine = split_id(f["id"])[0]
        name = file_name or (day_of(f.get("t")) + ".jsonl")
        by_file.setdefault((machine, name), []).append(f)
    for (machine, name), rows in sorted(by_file.items()):
        d = os.path.join(sync_dir, "facts", machine)
        os.makedirs(d, exist_ok=True)
        rows.sort(key=lambda f: split_id(f["id"])[1] or 0)
        with open(os.path.join(d, name), "a", encoding="utf-8", newline="\n") as out:
            for f in rows:
                out.write(json.dumps(f, separators=(",", ":"), sort_keys=True) + "\n")
    return sum(len(r) for r in by_file.values())


# ---------------------------------------------------------------- mail item ids


def base_name(name):
    """An item name without the stack count some mail subjects add ("Runecloth (44)")."""
    return re.sub(r" \(\d+\)$", "", name or "")


def mail_name(f):
    """The item name of a sold or expired fact: its own name, else the one in its mail_id."""
    if f.get("name"):
        return base_name(f["name"])
    mid = f.get("mail_id") or ""
    for prefix, fields in (("mail:", 3), ("mailx:", 2)):
        if mid.startswith(prefix):
            parts = mid[len(prefix):].rsplit("|", fields)
            return base_name(parts[0]) if len(parts) == fields + 1 else None
    return None


def fill_expired_qty(facts):
    """Expired facts logged with qty 0 (the client gave no count) get the count in their
    subject ("Runecloth (44)" in the name or mail_id), else 1. Changes the facts in
    place (not the files) and returns how many it filled."""
    filled = 0
    for f in facts:
        if f.get("kind") != "expired" or f.get("qty"):
            continue
        name = f.get("name") or ""
        mid = f.get("mail_id") or ""
        if mid.startswith("mailx:"):
            parts = mid[len("mailx:"):].rsplit("|", 2)
            if len(parts) == 3:
                name = parts[0]
        m = re.search(r" \((\d+)\)$", name)
        f["qty"] = int(m.group(1)) if m and int(m.group(1)) > 0 else 1
        filled += 1
    return filled


def fill_mail_items(facts, names):
    """Sold and expired facts with no item id get one from the item name: the only id
    with that name in the name cache, else (several ids share it) the one whose oldest
    unmatched earlier post fits. Mails with an id use up their item's posts first.
    Changes the facts in place (not the files) and returns how many it filled."""
    ids = {}
    for i, n in (names or {}).items():
        ids.setdefault(base_name(n), set()).add(i)
    posts = sorted((f for f in facts if f.get("kind") == "posted" and f.get("item")), key=lambda f: f["t"])
    used = set()

    def take(cands, t):
        for p in posts:
            if p["id"] not in used and p["item"] in cands and p["t"] <= t:
                used.add(p["id"])
                return p["item"]
        return None

    filled = 0
    for f in sorted((f for f in facts if f.get("kind") in ("sold", "expired")), key=lambda f: f.get("t") or 0):
        if f.get("item"):
            take({f["item"]}, f.get("t") or 0)
            continue
        cands = ids.get(mail_name(f)) or set()
        item = next(iter(cands)) if len(cands) == 1 else take(cands, f.get("t") or 0)
        if item:
            f["item"] = item
            filled += 1
    return filled


# ---------------------------------------------------------------- the basis


def account(costs, mail_seen, f):
    """Core.Account in Python: a buy adds units at what was paid; a sale takes units
    out at the average cost, once per mail_id. Returns True if anything changed."""
    k = f.get("kind")
    if k == "bought":
        c = costs.setdefault(f["item"], {"units": 0, "total": 0})
        c["units"] += f.get("qty") or 0
        c["total"] += f.get("total") or 0
        return True
    if k in ("sold", "expired"):
        mid = f.get("mail_id")
        if not mid or mid in mail_seen:
            return False
        mail_seen[mid] = f.get("t") or True
        if k == "sold":
            c = costs.get(f.get("item"))
            if c and c["units"] > 0:
                each = c["total"] / c["units"]
                q = min(f.get("qty") or 0, c["units"])
                c["units"], c["total"] = c["units"] - q, c["total"] - q * each
        return True
    return False


LOTS_MAX = 30


def basis(facts, now=None):
    """What the next plan carries so every machine starts from the same books:
    the last fact counted per machine, the cost basis of what's held, recent mail ids."""
    now = now if now is not None else datetime.datetime.now(datetime.timezone.utc).timestamp()
    costs, mail_seen = {}, {}
    synced = {}
    flips = set()  # items ever bought by sniping (wb_Trader, or wb_AHSnipe's snipes), not by hand
    lots = {}  # [item] = recent sniped buys, oldest first: [qty, total]
    for f in facts:
        m, n = split_id(f["id"])
        if n is not None and n > synced.get(m, 0):
            synced[m] = n
        if f.get("kind") == "bought" and f.get("item") and f.get("src") in (None, "snipe"):
            flips.add(f["item"])
            if f.get("qty"):
                lots.setdefault(f["item"], []).append([f["qty"], round(f.get("total") or 0, 2)])
        if f.get("kind") in ("bought", "sold", "expired") and (f.get("item") or f.get("kind") != "bought"):
            account(costs, mail_seen, f)
    cutoff = now - MAIL_KEEP_DAYS * 86400
    held = {}
    for item, c in costs.items():
        if item is not None and c["units"] > 0:
            held[item] = {"units": c["units"], "total": round(c["total"], 2)}
    mail = {}
    for mid, t in mail_seen.items():
        if not isinstance(t, (int, float)) or t >= cutoff:
            mail[mid] = t
    # Keep just the newest buys that cover what's held (plus a little), for the stock list's average.
    recent = {}
    for item, c in held.items():
        keep, n = [], 0
        for lot in reversed(lots.get(item, [])):
            if n >= c["units"] * 2 or len(keep) >= LOTS_MAX:
                break
            keep.append(lot)
            n += lot[0]
        if keep:
            recent[str(item)] = list(reversed(keep))
    return {"synced": synced, "costs": held, "mail_seen": mail,
            "flips": sorted(i for i in flips if i in held), "lots": recent}


# ---------------------------------------------------------------- command line


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    e = sub.add_parser("export")
    e.add_argument("saved")
    e.add_argument("--sync", default=DEFAULT_SYNC)
    s = sub.add_parser("summary")
    s.add_argument("--sync", default=DEFAULT_SYNC)
    a = ap.parse_args(argv)
    if a.cmd == "export":
        n = write_facts(read_saved(a.saved), a.sync)
        print(f"{n} new facts written to {os.path.join(a.sync, 'facts')}")
    else:
        facts = load_facts(a.sync)
        counts = {}
        for f in facts:
            key = (split_id(f["id"])[0], f["kind"])
            counts[key] = counts.get(key, 0) + 1
        for (m, k), n in sorted(counts.items()):
            print(f"{m:10} {k:14} {n}")
        b = basis(facts)
        print("synced:", b["synced"])
        print("held items:", len(b["costs"]), " mail ids kept:", len(b["mail_seen"]))
    return 0


if __name__ == "__main__":
    sys.exit(main())
