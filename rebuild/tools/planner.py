"""wb_Trader planner: every machine's facts plus TSM in, one plan out.

  python planner.py [--sync DIR] [--tsm AppData.lua] [--out-lua Plan.lua]

Reads sync/facts/ and TSM's AppData.lua (default sync/tsm/AppData.lua), writes
sync/plans/plan-<id>.json, sync/plans/latest.json, sync/plans/report.txt and,
with --out-lua, the Plan.lua the game loads at login.

Per item it works out (see CONTRACTS.md, section 5):
  fair         what it really sells for: your sales and the market you saw, newer counts
               more (half weight every 3 days, nothing older than 30), with TSM's region
               sale average as a steady anchor. If the last 48 hours are 10%+ under that,
               the recent price wins outright (a crash lowers the max at once; a rise
               only comes in slowly, so a spike can't pull the max up).
  ceiling      the most any max may be: fair after the 5% cut, less the 20% margin, and
               never over 90% of TSM's sale average.
  max          your own max if you set one, capped by the ceiling; else the ceiling.
  buy_pct      a winner the agent loop proved (sync/loop/baseline.json), else the Buy % that
               won the most units per try (4+ tries), else yours.
  hold_limit   about 2 days of your own sales (else 1% of the market's), at least 2 x min qty.
  enabled      false when losing money over the last 14 days, a slow seller, or no price.
Plus the basis (what's held and its cost, across machines) and star suggestions.
"""
import argparse
import datetime
import glob
import hashlib
import json
import math
import os
import random
import re
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import factlog  # noqa: E402
import luadata  # noqa: E402

VERSION = 1
AH_CUT = 0.05
HALF_LIFE = 3 * 86400
MAX_AGE = 30 * 86400
MARKET_W = 10          # one market sample counts as this many sold units
MARKET_EVERY = 600     # at most one market sample per item per 10 minutes
TSM_K = 30             # TSM's average counts as this many units
CRASH_WINDOW = 48 * 3600
CRASH_MIN_UNITS = 20
CRASH_RATIO = 0.90
MARGIN = 0.20
MIN_TRIES = 4
WINDOW = 14 * 86400    # for sell rate, losing check
HOLD_DAYS = 2
MARKET_SHARE = 0.01
LOSING_MIN_SOLD = 5
DEFAULTS = {"min_qty": 10, "buy_pct": 50, "tsm_pct": 90, "min_sold": 200}
SELL_HOURS = 1  # hours of sales allowed ahead of a post: auctions here last 2 hours
FLOOR_MARGIN = 0.05
STALE_AFTER_HOURS = 48
# How long to stay on an item's page with nothing to buy, from what time there earns.
# Most wins are new cheap listings on a page you're already watching, so pages that
# earn far more per minute than the AH overall are worth more refreshes before leaving.
PAGE_GAP = 15          # a longer pause between presses isn't time on the page
PAGE_MIN_SECS = 180    # an item needs this much page time before it gets its own number
PAGE_WINDOW = 14 * 86400
STAY_STEPS = ((3.0, 10), (1.5, 5))  # (page rate / overall rate at least, refreshes to stay)
GAP_MIN = 8            # "appeared" gaps an item needs before they set its stay
GAP_SHARE = 0.75       # stay long enough to cover this share of the gaps
STAY_MAX = 20
# Hand-set Buy % tests from before the agent loop: these items ask for this share until the
# time given (epoch), then go back on their own. New tests go through the loop's
# experiments (rebuild/LOOP.md) instead; an item in one of these is left out of experiments.
# All-in test until this time (epoch), then off on its own: buy every unit under max, bait
# included, and leave a page as soon as nothing is under max. Measures gold per hour without
# the waiting. Will asked for it 2026-12-08; runs through Thursday 2026-12-10, Denver.
ALL_IN_UNTIL = 1796972400
BUY_PCT_TESTS = [
    # 2026-12-04: Silk and Mageweave, through Sunday 2026-12-06 midnight Denver. Delete after.
    {"items": [4306, 4338], "buy_pct": 0.95, "until": 1796626800},
]


# ---------------------------------------------------------------- experiments (the agent loop)
# Agents write sync/loop/experiment.json (one running experiment) and sync/loop/status.json
# (one status line). The planner scores each arm from the facts, sets arm weights (more tries
# for arms likely to be best) and puts it all in plan["loop"]. The core holds every arm to
# hard limits of its own, so a bad file can't do more than these ranges allow.
# list_age: seconds old a commodity list may be when the core quotes on it (the core clamps too).
LOOP_SETTINGS = {"buy_pct": (0.10, 0.95), "sell_markup": (0.0, 0.10), "list_age": (1, 5)}
ARM_FLOOR = 0.10       # every arm keeps at least this share of tries while it runs
ARM_EQUAL_UNTIL = 10   # tries each arm needs before weights move off equal
SURE = 0.95            # chance of being best that counts as a result


def read_baseline(sync_dir):
    """Winners the Experimenter made the new normal: {"buy_pct": {item: v}, "sell_markup": {item: v}}."""
    try:
        with open(os.path.join(sync_dir, "loop", "baseline.json"), encoding="utf-8") as fh:
            raw = json.load(fh)
    except (OSError, ValueError):
        return {}
    out = {}
    for setting, (lo, hi) in LOOP_SETTINGS.items():
        for item, v in ((raw or {}).get(setting) or {}).items():
            if str(item).isdigit() and isinstance(v, (int, float)):
                out.setdefault(setting, {})[int(item)] = min(hi, max(lo, v))
    return out


def loop_digest(sync_dir):
    """A fingerprint of the agents' files, kept in the plan so the sync knows when they changed."""
    d = os.path.join(sync_dir, "loop")
    h = hashlib.sha1()
    for name in sorted(os.listdir(d)) if os.path.isdir(d) else []:
        h.update(name.encode())
        with open(os.path.join(d, name), "rb") as fh:
            h.update(fh.read())
    return h.hexdigest()


def read_loop(sync_dir):
    def load(name):
        try:
            with open(os.path.join(sync_dir, "loop", name), encoding="utf-8") as fh:
                return json.load(fh)
        except (OSError, ValueError):
            return None
    return load("experiment.json"), load("status.json")


def valid_experiment(e):
    if not isinstance(e, dict) or e.get("status", "running") != "running":
        return None
    if e.get("setting") not in LOOP_SETTINGS or not e.get("id"):
        return None
    lo, hi = LOOP_SETTINGS[e["setting"]]
    arms = [a for a in e.get("arms") or [] if isinstance(a, dict) and a.get("name")
            and isinstance(a.get("value"), (int, float)) and lo <= a["value"] <= hi]
    if len(arms) < 2 or len(arms) != len(e.get("arms") or []):
        return None
    items = [int(i) for i in e.get("items") or []]
    if not items and e.get("items") != "all":
        return None
    return {"id": str(e["id"]), "name": str(e.get("name") or e["id"]), "setting": e["setting"],
            "items": items, "all": e.get("items") == "all", "arms": arms,
            "min_tries": int(e.get("min_tries") or 40), "started": e.get("started")}


def arm_results(facts, e, fairs=None):
    """Per arm: the score of each try. buy_pct and list_age: profit won in silver (units x fair after
    the AH cut, minus what was paid; 0 for a lost try), or units won where an item has no fair price.
    Sell: 1 + markup if it didn't expire, else 0.

    Profit, not win rate: a smaller ask wins more often by design, so win rate always favors it.
    Profit, not units: a bigger ask buys deeper, pricier units, which units alone counts as equal."""
    fairs = fairs or {}
    per = {a["name"]: [] for a in e["arms"]}
    value = {a["name"]: a["value"] for a in e["arms"]}
    if e["setting"] in ("buy_pct", "list_age"):
        won = {}
        for f in facts:
            if f.get("kind") == "bought" and f.get("attempt"):
                q, t = won.get(f["attempt"], (0, 0))
                won[f["attempt"]] = (q + (f.get("qty") or 0), t + (f.get("total") or 0))
        for f in facts:
            if f.get("kind") == "attempt" and f.get("exp") == e["id"] and f.get("arm") in per:
                q, t = won.get(f["id"], (0, 0))
                fair = fairs.get(f.get("item"))
                per[f["arm"]].append(round((q * fair * (1 - AH_CUT) - t) / 100, 2) if fair else q)
    else:
        posts = sorted((f for f in facts if f.get("kind") == "posted" and f.get("exp") == e["id"]
                        and f.get("arm") in per), key=lambda f: f["t"])
        expired = sorted((f for f in facts if f.get("kind") == "expired"), key=lambda f: f["t"])
        gone = set()
        for x in expired:  # each expired mail takes the oldest earlier post of that item and qty
            for p in posts:
                if p["id"] not in gone and p.get("item") == x.get("item") and p.get("qty") == x.get("qty") \
                        and p["t"] < x["t"]:
                    gone.add(p["id"])
                    break
        for p in posts:
            per[p["arm"]].append(0.0 if p["id"] in gone else 1 + value[p["arm"]])
    return per


def arm_weights(per, seed):
    names = list(per)
    if any(len(per[n]) < ARM_EQUAL_UNTIL for n in names):
        return {n: 1 / len(names) for n in names}, {n: None for n in names}
    rng = random.Random(seed)
    stats = {}
    for n in names:
        v = per[n]
        m = sum(v) / len(v)
        sd = (sum((x - m) ** 2 for x in v) / max(1, len(v) - 1)) ** 0.5
        stats[n] = (m, max(sd, 1e-6) / len(v) ** 0.5)
    best = {n: 0 for n in names}
    draws = 4000
    for _ in range(draws):
        pick = max(names, key=lambda n: rng.gauss(*stats[n]))
        best[pick] += 1
    p = {n: best[n] / draws for n in names}
    w = {n: max(ARM_FLOOR, p[n]) for n in names}
    tot = sum(w.values())
    return {n: w[n] / tot for n in names}, p


def loop_block(facts, sync_dir, fairs=None):
    raw, status = read_loop(sync_dir) if sync_dir else (None, None)
    out = {}
    if isinstance(status, dict) and status.get("line"):
        out["status"] = str(status["line"])[:80]
        out["status_at"] = status.get("updated")
    e = valid_experiment(raw)
    if e:
        per = arm_results(facts, e, fairs)
        w, p = arm_weights(per, e["id"])
        arms = []
        for a in e["arms"]:
            v = per[a["name"]]
            arms.append({"name": a["name"], "value": a["value"], "weight": round(w[a["name"]], 3),
                         "tries": len(v), "score": round(sum(v) / len(v), 2) if v else None,
                         "p_best": None if p[a["name"]] is None else round(p[a["name"]], 2)})
        exp = {"id": e["id"], "name": e["name"], "setting": e["setting"], "items": e["items"],
               "all": e["all"], "arms": arms, "min_tries": e["min_tries"], "started": e["started"]}
        scored = [a for a in arms if a["p_best"] is not None]
        if scored:
            lead = max(scored, key=lambda a: a["p_best"])
            exp["leader"] = lead["name"]
            exp["decided"] = lead["p_best"] >= SURE and all(a["tries"] >= e["min_tries"] for a in arms)
        out["exp"] = exp
    return out or None


# ---------------------------------------------------------------- time on pages
def page_time(facts, now):
    """Per item: seconds on its page, units won and what they cost (wb_Trader's own facts),
    plus seconds on the favorites list (key None)."""
    rows = sorted((f for f in facts if now - (f.get("t") or 0) <= PAGE_WINDOW
                   and not str(f.get("id", "")).startswith("v1.")), key=lambda f: f["t"])
    out = {}
    page, last = {}, {}
    for f in rows:
        m = str(f["id"]).split(":")[0]
        k = f.get("kind")
        if k in ("press", "seen") and m in last and f["t"] - last[m] < PAGE_GAP:
            out.setdefault(page.get(m), {"secs": 0, "units": 0, "paid": 0})["secs"] += f["t"] - last[m]
        if k in ("press", "seen"):
            last[m] = f["t"]
        if k == "session":
            page[m] = None
            last.pop(m, None)
        elif k == "seen":
            page[m] = f["item"]
        elif k == "press" and f.get("action_kind") in ("open_item", "refresh_favorites", "back_to_favorites"):
            page[m] = None
        elif k == "bought":
            o = out.setdefault(f["item"], {"secs": 0, "units": 0, "paid": 0})
            o["units"] += f["qty"]
            o["paid"] += f["total"]
    return out


def appear_gaps(facts, now):
    """{item: [refreshes between cheap units showing up]} from the addon's "appeared" facts,
    and {hour of day: (appearances, seconds watched)} across items."""
    gaps, hours = {}, {}
    for f in facts:
        if f.get("kind") == "appeared" and now - (f.get("t") or 0) <= PAGE_WINDOW:
            gaps.setdefault(f["item"], []).append(f.get("refreshes") or 0)
            h = datetime.datetime.fromtimestamp(f["t"]).hour
            a, sec = hours.get(h, (0, 0))
            hours[h] = (a + 1, sec + (f.get("secs") or 0))
    return gaps, hours


def stay_refreshes(pages, fairs, gaps=None):
    """{item: refreshes to stay with nothing to buy} for pages that earn well over the
    overall rate; items without enough page time keep the addon's default. With enough
    "appeared" gaps, a good page stays long enough to cover most of them."""
    profit = {i: p["units"] * fairs[i] * (1 - AH_CUT) - p["paid"]
              for i, p in pages.items() if i is not None and fairs.get(i)}
    secs = sum(p["secs"] for p in pages.values())
    if secs <= 0:
        return {}, {}
    overall = sum(profit.values()) / secs
    stay, rates = {}, {}
    for i, pr in profit.items():
        if pages[i]["secs"] < PAGE_MIN_SECS:
            continue
        rates[i] = pr / pages[i]["secs"] * 60
        if overall > 0:
            for ratio, n in STAY_STEPS:
                if pr / pages[i]["secs"] >= ratio * overall:
                    stay[i] = n
                    break
        g = sorted((gaps or {}).get(i, []))
        if i in stay and len(g) >= GAP_MIN:
            cover = g[min(len(g) - 1, int(len(g) * GAP_SHARE))]
            stay[i] = max(3, min(STAY_MAX, cover + 1))
    return stay, rates


# ---------------------------------------------------------------- TSM

def read_tsm(path):
    """item -> {sale, sold} from TSM's AppData.lua (region sale average and sold per day)."""
    out, as_of = {}, None
    if not path or not os.path.exists(path):
        return out, as_of
    app = open(path, encoding="utf-8", errors="replace").read()
    m = re.search(r'LoadData\("AUCTIONDB_REGION_SALE","([^"]+)",\[\[return \{downloadTime=(\d+),'
                  r'fields=\{([^}]*)\},data=\{(.*?)\}\}\]\]', app, re.S)
    if not m:
        return out, as_of
    _, downloaded, fields, data = m.groups()
    fields = [f.strip('"') for f in fields.split(",")]
    i_sale, i_sold = fields.index("regionSale"), fields.index("regionSoldPerDay")
    for row in re.findall(r"\{([^{}]*)\}", data):
        p = row.split(",")
        if not p[0].isdigit() or len(p) < len(fields):
            continue
        try:
            sale = int(p[i_sale], 32) if p[i_sale] else 0
            sold = int(p[i_sold], 32) / 1000 if p[i_sold] else 0
        except ValueError:
            continue
        if sale > 0 or sold > 0:
            out[int(p[0])] = {"sale": sale or None, "sold": round(sold, 1) if sold else None}
    return out, int(downloaded)


def read_snapshot(path):
    """The same numbers from wb_AHSnipe's Snapshot.lua (TSM's sale average and sold per day,
    copied by the PC for machines without TSM). Used when there's no AppData.lua."""
    if not path or not os.path.exists(path):
        return {}, None
    snap = luadata.load(path).get("wb_AHSnipe_Snapshot") or {}
    sale, sold = snap.get("sale") or {}, snap.get("sold") or {}
    out = {}
    for item in set(sale) | set(sold):
        out[int(item)] = {"sale": sale.get(item) or None, "sold": sold.get(item) or None}
    return out, snap.get("tsmAt")


# ---------------------------------------------------------------- evidence

def market_from_tiers(tiers):
    """Price reached after the cheapest 10% of units (at least 5), so bait can't drag it down."""
    total = sum(t["qty"] for t in tiers)
    if total <= 0:
        return None
    skip = max(5, total * 0.10)
    n = 0
    for t in tiers:
        n += t["qty"]
        if n > skip:
            return t["price"]
    return tiers[-1]["price"]


def collect(facts):
    """Group the facts the planner reads, per item."""
    items = {}

    def it(i):
        return items.setdefault(i, {"sales": [], "market": [], "tries": {}, "hand_max": None, "hand_t": -1,
                                    "hand_pct": None, "hand_pct_t": -1, "hours": {}})
    settings, favorites, last_fav_t = {}, None, -1
    attempts = {}
    for f in facts:
        k, t = f["kind"], f.get("t") or 0
        if k == "sold" and f.get("item") and f.get("qty"):
            it(f["item"])["sales"].append((t, f["gross"] / f["qty"], f["qty"]))
        elif k == "v1_market":
            it(f["item"])["market"].append((t, f["price"]))
        elif k == "seen" and f.get("tiers"):
            p = market_from_tiers(f["tiers"])
            if p:
                it(f["item"])["market"].append((t, p))
        elif k == "v1_tune":
            tries = f["won"] + f["lost"]
            if tries:
                d = it(f["item"])["tries"].setdefault(f["buy_pct"] / 100, [0, 0])
                d[0] += tries
                d[1] += f["units"]
        elif k == "attempt":
            attempts[f["id"]] = f
        elif k in ("bought", "lost") and f.get("attempt") in attempts:
            a = attempts.pop(f["attempt"])
            pct = round(a.get("buy_pct") or 0, 2)
            d = it(a["item"])["tries"].setdefault(pct, [0, 0])
            d[0] += 1
            d[1] += f.get("qty", 0) if k == "bought" else 0
        elif k == "setting":
            if f.get("item") is not None and f["name"] == "max" and t >= it(f["item"])["hand_t"]:
                it(f["item"])["hand_max"], it(f["item"])["hand_t"] = f.get("value"), t
            elif f.get("item") is not None and f["name"] == "buy_pct" and t >= it(f["item"])["hand_pct_t"]:
                it(f["item"])["hand_pct"], it(f["item"])["hand_pct_t"] = f.get("value"), t
            elif f.get("item") is None:
                settings[f["name"]] = f.get("value")
        elif k == "favorites" and t >= last_fav_t:
            favorites, last_fav_t = f["items"], t
        elif k == "bought" and f.get("item"):
            it(f["item"])
    # One market sample per item per 10 minutes, so a long session doesn't outweigh the rest.
    for d in items.values():
        d["market"].sort()
        thin, last = [], None
        for t, p in d["market"]:
            if last is None or t - last >= MARKET_EVERY:
                thin.append((t, p))
                last = t
        d["market"] = thin
    return items, settings, favorites


def fair_price(d, tsm_sale, now):
    """(fair, why, evidence units)."""
    num = den = 0.0
    rnum = rden = 0.0
    ev = [(t, p, q) for t, p, q in d["sales"]] + [(t, p, MARKET_W) for t, p in d["market"]]
    for t, p, w in ev:
        age = now - t
        if age > MAX_AGE or age < -3600:
            continue
        wt = w * 0.5 ** (max(age, 0) / HALF_LIFE)
        num += wt * p
        den += wt
        if age <= CRASH_WINDOW:
            rnum += w * p
            rden += w
    if tsm_sale:
        num += TSM_K * tsm_sale
        den += TSM_K
    if den == 0:
        return None, "no data", 0
    blend = num / den
    if rden >= CRASH_MIN_UNITS and rnum / rden < CRASH_RATIO * blend:
        return rnum / rden, "falling", den
    return blend, ("blend" if den > TSM_K or not tsm_sale else "tsm only"), den


def best_pct(tries):
    best, best_rate = None, -1
    for pct, (n, units) in tries.items():
        if n >= MIN_TRIES and units / n > best_rate:
            best, best_rate = pct, units / n
    return best


def books(facts):
    """Replay the books (factlog.account, the core's own rule), tracking realized profit per sale."""
    costs, seen = {}, {}
    out = {}
    for f in facts:
        k = f.get("kind")
        if k not in ("bought", "sold", "expired") or not f.get("item"):
            continue
        item = f["item"]
        r = out.setdefault(item, {"first_buy": None, "sales": []})
        if k == "bought" and r["first_buy"] is None:
            r["first_buy"] = f.get("t")
        each = held = None
        c = costs.get(item)
        if k == "sold" and c and c["units"] > 0:
            each, held = c["total"] / c["units"], c["units"]
        changed = factlog.account(costs, seen, f)
        if k == "sold" and changed and each is not None:
            q = min(f["qty"], held)
            net = (f.get("gross") or 0) - (f.get("cut") or 0)
            r["sales"].append((f["t"], q, net * q / f["qty"] - each * q))
    return out


# ---------------------------------------------------------------- the plan

def build_plan(facts, tsm, tsm_as_of=None, now=None, sync_dir=None):
    now = now or time.time()
    items, settings, favorites = collect(facts)
    for k, v in DEFAULTS.items():
        settings.setdefault(k, v)
    ledger = books(facts)
    first_t = min((f.get("t") or now) for f in facts) if facts else now
    span_days = max(1.0, min(WINDOW, now - first_t) / 86400)
    starred = set(favorites or [])
    for i in starred:
        items.setdefault(i, {"sales": [], "market": [], "tries": {}, "hand_max": None, "hand_t": -1,
                             "hand_pct": None, "hand_pct_t": -1, "hours": {}})

    plan_items, report = {}, {}
    for item, d in items.items():
        ts = tsm.get(item, {})
        fair, why, evidence = fair_price(d, ts.get("sale"), now)
        model_max = math.floor(fair * (1 - AH_CUT) / (1 + MARGIN)) if fair else None
        tsm_cap = math.floor(ts["sale"] * settings["tsm_pct"] / 100) if ts.get("sale") and settings["tsm_pct"] else None
        caps = [c for c in (model_max, tsm_cap) if c]
        ceiling = min(caps) if caps else None
        hand = d["hand_max"]
        mx = (min(hand, ceiling) if ceiling else hand) if hand else ceiling

        recent = [s for s in d["sales"] if now - s[0] <= WINDOW]
        own_units = sum(q for _, _, q in recent)
        sell_per_day = own_units / span_days
        rate = sell_per_day if own_units >= 10 else (ts.get("sold") or 0) * MARKET_SHARE
        hold_limit = max(2 * settings["min_qty"], math.ceil(rate * HOLD_DAYS))

        pct = best_pct(d["tries"])
        pct_why = "best"
        if pct is None:
            pct = (d["hand_pct"] or settings["buy_pct"]) / 100
            pct_why = "yours" if d["hand_pct"] else "default"

        led = ledger.get(item, {"first_buy": None, "sales": []})
        win = [s for s in led["sales"] if now - s[0] <= WINDOW]
        profit14 = sum(p for _, _, p in win)
        sold14 = sum(q for _, q, _ in win)
        profit30 = sum(p for t, _, p in led["sales"] if now - t <= MAX_AGE)
        reasons = []
        if sold14 >= LOSING_MIN_SOLD and profit14 < 0 and led["first_buy"] and now - led["first_buy"] >= 7 * 86400:
            reasons.append("losing")
        if ts.get("sold") is not None and settings["min_sold"] and ts["sold"] < settings["min_sold"]:
            reasons.append("slow")
        if not mx:
            reasons.append("no price")

        # When to refresh: hours where the market sat under its usual level score higher.
        by_hour = {}
        for t, p in d["market"]:
            h = datetime.datetime.fromtimestamp(t).hour
            by_hour.setdefault(h, []).append(p)
        priority = [1.0] * 24
        if len(by_hour) >= 4:
            avg = {h: sum(v) / len(v) for h, v in by_hour.items()}
            usual = sum(avg.values()) / len(avg)
            for h, a in avg.items():
                priority[h] = round(max(0.5, min(2.0, usual / a)), 2)

        plan_items[item] = {
            "fair": round(fair) if fair else None, "max": mx, "ceiling": ceiling,
            "min_qty": settings["min_qty"], "buy_pct": round(min(pct, 0.95), 2),
            "sell_per_day": round(sell_per_day, 1), "market_per_day": ts.get("sold"),
            "hold_limit": hold_limit, "priority": priority, "sell_hours": SELL_HOURS,
            "sell_rate": round(rate, 1),  # this realm's sales per day: your own, or 1% of the region's
            "floor_margin": FLOOR_MARGIN, "enabled": not reasons,
        }
        report[item] = {"why": why, "evidence": round(evidence), "hand_max": hand, "model_max": model_max,
                        "tsm_cap": tsm_cap, "pct_why": pct_why, "profit14": round(profit14), "sold14": sold14,
                        "profit30": round(profit30), "reasons": reasons, "starred": item in starred}

    base = read_baseline(sync_dir) if sync_dir else {}
    for i, v in base.get("buy_pct", {}).items():
        if i in plan_items:
            plan_items[i]["buy_pct"] = round(v, 2)
            report[i]["pct_why"] = "loop"
    for i, v in base.get("sell_markup", {}).items():
        if i in plan_items and v > 0:
            plan_items[i]["sell_markup"] = round(v, 3)
    for i, v in base.get("list_age", {}).items():
        if i in plan_items:
            plan_items[i]["list_age"] = round(v, 2)

    for test in BUY_PCT_TESTS:
        if now < test["until"]:
            for i in test["items"]:
                if i in plan_items:
                    plan_items[i]["test_buy_pct"] = test["buy_pct"]
                    plan_items[i]["test_until"] = test["until"]

    pages = page_time(facts, now)
    gaps, hours = appear_gaps(facts, now)
    stay, rates = stay_refreshes(pages, {i: p["fair"] for i, p in plan_items.items()}, gaps)
    report_hours = {h: {"appeared": a, "per_min": round(a / (sec / 60), 2) if sec else None}
                    for h, (a, sec) in sorted(hours.items())}
    for i, n in stay.items():
        plan_items[i]["stay"] = n
    for i, r in rates.items():
        if i in report:
            report[i]["page_per_min"] = round(r)
            report[i]["stay"] = stay.get(i)

    add = sorted((i for i, r in report.items()
                  if not r["starred"] and plan_items[i]["enabled"] and r["profit30"] > 0),
                 key=lambda i: -report[i]["profit30"])
    drop = sorted(i for i, r in report.items() if r["starred"] and r["reasons"])
    built = int(now)
    plan = {
        "version": VERSION, "plan_id": time.strftime("%Y%m%d-%H%M%S", time.gmtime(built)), "built": built,
        "from_facts_until": max((f.get("t") or 0) for f in facts) if facts else None,
        "tsm_as_of": tsm_as_of, "stale_after_hours": STALE_AFTER_HOURS, "margin": MARGIN,
        "default_buy_pct": settings["buy_pct"] / 100,
        "all_in_until": ALL_IN_UNTIL if now < ALL_IN_UNTIL else None,
        "basis": factlog.basis(facts, now),
        "suggest": {"star": [{"item": i, "why": f"made {coins(report[i]['profit30'])} in 30 days"} for i in add[:10]],
                    "unstar": [{"item": i, "why": ", ".join(report[i]["reasons"])} for i in drop]},
        "items": plan_items,
        "appear_hours": report_hours,  # cheap units showing up per minute watched, by hour
        "loop": loop_block(facts, sync_dir, {i: p["fair"] for i, p in plan_items.items() if p.get("fair")}),  # the agents' status and running experiment
        "loop_src": loop_digest(sync_dir) if sync_dir else None,
    }
    return plan, report


# ---------------------------------------------------------------- output

def lua_value(v, ind=""):
    if v is None:
        return "nil"
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, (int, float)):
        return repr(v) if isinstance(v, int) or v != int(v) else str(int(v))
    if isinstance(v, str):
        return json.dumps(v)
    if isinstance(v, list):
        return "{" + ",".join(lua_value(x, ind) for x in v) + "}"
    if isinstance(v, dict):
        inner = ind + " "
        parts = []
        for k in sorted(v, key=str):
            key = f"[{k}]" if isinstance(k, int) else (k if re.match(r"^[A-Za-z_]\w*$", k) else f"[{json.dumps(k)}]")
            parts.append(f"{inner}{key} = {lua_value(v[k], inner)}")
        return "{\n" + ",\n".join(parts) + "\n" + ind + "}"
    raise TypeError(type(v))


def int_keys(x):
    """JSON turns item ids into strings; turn them back."""
    if isinstance(x, dict):
        return {(int(k) if isinstance(k, str) and k.isdigit() else k): int_keys(v) for k, v in x.items()}
    if isinstance(x, list):
        return [int_keys(v) for v in x]
    return x


def write_lua(plan, path):
    with open(path, "w", encoding="utf-8", newline="\n") as fh:
        fh.write(f"-- Written by tools/planner.py. Plan {plan['plan_id']}. Don't edit: the next plan replaces it.\n")
        fh.write("wb_TraderPlan = " + lua_value(plan) + "\n")


def coins(c):
    """41729 -> 4g 17s 29c (zero parts left out, sign kept)."""
    c = int(round(c))
    sign, c = ("-" if c < 0 else ""), abs(c)
    g, s, cp = c // 10000, c // 100 % 100, c % 100
    parts = [f"{g}g"] if g else []
    if s or (g and cp):
        parts.append(f"{s}s")
    if cp or not parts:
        parts.append(f"{cp}c")
    return sign + " ".join(parts[:2] if g else parts)


# ---------------------------------------------------------------- full-market scan (/trader scan)

SCAN_LEAD_PCT = 0.70   # a unit is "cheap" at or under this share of TSM's sale average
SCAN_MIN_SOLD = 20     # ...on items the region sells at least this many of per day
SCAN_LEADS = 15        # rows in the report


def read_scans(sync_dir):
    """The newest scan in sync/scan/ (any machine), or None."""
    best = None
    for path in glob.glob(os.path.join(sync_dir, "scan", "*.json")):
        try:
            with open(path, encoding="utf-8") as fh:
                s = json.load(fh)
        except (OSError, ValueError):
            continue
        if s.get("items") and (best is None or (s.get("t") or 0) > (best.get("t") or 0)):
            best = s
    return best


def scan_leads(scan, tsm, plan_items, limit=SCAN_LEADS):
    """Items with units listed well under TSM's sale average, by gold on the table after the
    cut. Only the cheapest tiers are scanned, so the units and gold are at least this much."""
    out = []
    for key, it in (scan or {}).get("items", {}).items():
        item = int(key)
        ts = tsm.get(item) or {}
        sale, sold = ts.get("sale"), ts.get("sold") or 0
        if not sale or sold < SCAN_MIN_SOLD:
            continue
        worth = sale * (1 - AH_CUT)
        units = gain = 0
        for price, qty in it.get("t") or []:
            if price > SCAN_LEAD_PCT * sale:
                break
            units += qty
            gain += qty * (worth - price)
        if units:
            p = plan_items.get(item)
            out.append({"item": item, "units": units, "gain": int(gain), "min": it["t"][0][0],
                        "pct": it["t"][0][0] / sale, "listed": it.get("u"), "sold": sold,
                        "plan": "off" if p and not p.get("enabled") else ("on" if p else "")})
    out.sort(key=lambda r: -r["gain"])
    return out[:limit]


def scan_lines(scan, leads, names, now=None):
    if not scan:
        return []
    now = now or time.time()
    age = (now - (scan.get("t") or now)) / 3600
    lines = ["", f"Market scan ({scan.get('machine') or '?'}, {age:.0f}h old, {scan.get('read') or 0} listings"
             f"{', partial' if scan.get('partial') else ''}): units under {int(SCAN_LEAD_PCT * 100)}% of TSM's "
             f"sale average, on items selling {SCAN_MIN_SOLD}+ a day in the region. Leads to look at, not buys."]
    if not leads:
        return lines + ["  none"]
    lines.append(f"  {'item':28} {'cheap':>6} {'cheapest':>9} {'of tsm':>6} {'on table':>10} {'listed':>7} "
                 f"{'sold/day':>8}  plan")
    for r in leads:
        nm = names.get(r["item"]) or f"item {r['item']}"
        lines.append(f"  {nm[:28]:28} {r['units']:>6} {coins(r['min']):>9} {int(r['pct'] * 100):>5}% "
                     f"{coins(r['gain']):>10} {r['listed'] or 0:>7} {r['sold']:>8}  {r['plan']}")
    return lines


def report_text(plan, report, names=None, extra=None):
    names = names or {}

    def nm(i):
        return names.get(i) or f"item {i}"

    def g(c):
        return "-" if c is None else coins(c)
    lines = [f"Plan {plan['plan_id']}  ({len(plan['items'])} items, TSM from "
             f"{time.strftime('%Y-%m-%d', time.localtime(plan['tsm_as_of'])) if plan['tsm_as_of'] else 'none'})", ""]
    held = plan["basis"]["costs"]
    lines.append(f"Holding {sum(c['units'] for c in held.values())} units that cost "
                 f"{g(sum(c['total'] for c in held.values()))}")
    lines.append("")
    lines.append(f"{'item':28} {'star':4} {'max':>8} {'yours':>8} {'model':>8} {'tsm cap':>8} {'fair':>8} "
                 f"{'pct':>4} {'hold':>5} {'14d profit':>11}  notes")
    order = sorted(plan["items"], key=lambda i: (not report[i]["starred"], -report[i]["profit30"]))
    for i in order:
        p, r = plan["items"][i], report[i]
        if not r["starred"] and not r["profit30"]:
            continue
        notes = ", ".join(r["reasons"] + ([r["why"]] if r["why"] in ("falling", "tsm only") else []))
        lines.append(f"{nm(i)[:28]:28} {'*' if r['starred'] else '':4} {g(p['max']):>8} {g(r['hand_max']):>8} "
                     f"{g(r['model_max']):>8} {g(r['tsm_cap']):>8} {g(p['fair']):>8} {int(p['buy_pct'] * 100):>3}% "
                     f"{p['hold_limit']:>5} {g(r['profit14']):>11}  {notes}")
    stays = [(i, r) for i, r in report.items() if r.get("page_per_min") is not None]
    if stays:
        lines += ["", "Time on item pages (last 14 days): earnings per minute, and refreshes to stay with nothing to buy"]
        for i, r in sorted(stays, key=lambda x: -x[1]["page_per_min"]):
            lines.append(f"  {nm(i)[:28]:28} {g(r['page_per_min']):>10}/min  stay {r.get('stay') or 'default'}")
    hrs = plan.get("appear_hours") or {}
    if hrs:
        lines += ["", "Cheap units showing up, per minute watched, by hour: " + ", ".join(
            f"{h}:00 {v['per_min']}" for h, v in sorted(hrs.items()) if v["per_min"] is not None)]
    s = plan["suggest"]
    if s["star"]:
        lines += ["", "Worth starring: " + ", ".join(f"{nm(x['item'])} ({x['why']})" for x in s["star"])]
    if s["unstar"]:
        lines += ["", "Worth unstarring: " + ", ".join(f"{nm(x['item'])} ({x['why']})" for x in s["unstar"])]
    lines += extra or []
    return "\n".join(lines) + "\n"


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--sync", default=factlog.DEFAULT_SYNC)
    ap.add_argument("--tsm", help="TSM AppData.lua (default <sync>/tsm/AppData.lua)")
    ap.add_argument("--snapshot", help="wb_AHSnipe's Snapshot.lua, used for TSM numbers when there's no AppData.lua")
    ap.add_argument("--out-lua", help="also write Plan.lua here (the addon folder)")
    ap.add_argument("--names", nargs="*", default=[],
                    help="wb_AHSnipe.lua / wb_Trader.lua files to read item names from")
    ap.add_argument("--now", type=int)
    a = ap.parse_args(argv)
    facts = factlog.load_facts(a.sync)
    names = read_names(*a.names)
    factlog.fill_mail_items(facts, names)  # mails with only a name get their item id
    factlog.fill_expired_qty(facts)  # expired mails logged with qty 0 get the subject's count
    tsm, tsm_as_of = read_tsm(a.tsm or os.path.join(a.sync, "tsm", "AppData.lua"))
    if not tsm and a.snapshot:
        tsm, tsm_as_of = read_snapshot(a.snapshot)
    plan, report = build_plan(facts, tsm, tsm_as_of, a.now, sync_dir=a.sync)
    d = os.path.join(a.sync, "plans")
    os.makedirs(d, exist_ok=True)
    for name in (f"plan-{plan['plan_id']}.json", "latest.json"):
        with open(os.path.join(d, name), "w", encoding="utf-8", newline="\n") as fh:
            json.dump(plan, fh, indent=1, sort_keys=True)
    with open(os.path.join(d, "report.txt"), "w", encoding="utf-8", newline="\n") as fh:
        scan = read_scans(a.sync)
        extra = scan_lines(scan, scan_leads(scan, tsm, plan["items"]), names, a.now) if scan else None
        fh.write(report_text(plan, report, names, extra))
    if a.out_lua:
        write_lua(plan, a.out_lua)
    print(f"Plan {plan['plan_id']}: {len(plan['items'])} items, "
          f"{sum(1 for p in plan['items'].values() if p['enabled'])} enabled. Report: {os.path.join(d, 'report.txt')}")
    return 0


def read_names(*paths):
    """Item names from wb_AHSnipe's log, wb_Trader's saved names and TSM's mail tables
    (TradeSkillMaster.lua, PC only). TSM's names only fill ids the addons don't name."""
    import import_v1  # here, not at the top: import_v1 is a tool of its own
    out, tsm = {}, {}
    for path in paths:
        if not path or not os.path.exists(path):
            continue
        g = luadata.load(path)
        for t in ((g.get("wb_AHSnipeLog") or {}).get("names"), g.get("wb_TraderNames")):
            if isinstance(t, dict):
                out.update({int(k): v for k, v in t.items()})
            elif isinstance(t, list):
                out.update({i + 1: v for i, v in enumerate(t)})
        for name, ids in import_v1.tsm_names(g.get("TradeSkillMasterDB")).items():
            for i in ids:
                tsm.setdefault(i, name)
    for i, name in tsm.items():
        out.setdefault(i, name)
    return out


if __name__ == "__main__":
    sys.exit(main())
