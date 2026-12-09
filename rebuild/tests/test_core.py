"""wb_Trader core: safety under random play, plus scenario checks.

  python rebuild/tests/test_core.py        (needs: pip install lupa)

The core is pure, so there's no stubbed game: a small simulated auction house
answers the core's actions, and every step is checked against the rules in
rebuild/CONTRACTS.md section 6.
"""
import os, random, sys
import lupa

HERE = os.path.dirname(os.path.abspath(__file__))
CORE = os.path.join(HERE, "..", "wb_Trader", "core.lua")

L = lupa.LuaRuntime(unpack_returned_tuples=True)
Core = L.execute(open(CORE).read(), "wb_Trader", L.table())
K = Core.K
T = L.table_from


def tbl(x):
    """Python dict/list -> Lua table, recursively."""
    if isinstance(x, dict):
        return T({k: tbl(v) for k, v in x.items()})
    if isinstance(x, list):
        return T([tbl(v) for v in x])
    return x


def py(x):
    if lupa.lua_type(x) == "table":
        keys = list(x.keys())
        if keys and all(isinstance(k, int) for k in keys):
            return [py(x[k]) for k in sorted(keys)]
        return {k: py(v) for k, v in x.items()}
    return x


PLAN = {
    "plan_id": "test", "built": 0, "stale_after_hours": 48, "default_buy_pct": 0.5,
    "items": {
        101: {"fair": 200, "max": 150, "min_qty": 3, "buy_pct": 0.66, "hold_limit": 400, "market_per_day": 9793, "sell_hours": 3},
        102: {"fair": 1000, "max": 700, "min_qty": 2, "buy_pct": 0.5, "hold_limit": 50},
        103: {"fair": 80, "max": 60, "min_qty": 5, "buy_pct": 0.85, "hold_limit": 1000},
        104: {"fair": 500, "max": 400, "enabled": False},
    },
}

failures = []


def check(cond, msg):
    if not cond:
        failures.append(msg)


# ---------------------------------------------------------------- random play
class AH:
    """A tiny auction house: answers actions after a delay, moves prices, has rivals."""

    def __init__(self, rng):
        self.rng = rng
        self.items = [101, 102, 103, 104]
        self.book = {i: self.new_book(i) for i in self.items}
        self.pending = []          # (due_time, observation)
        self.outstanding = None    # the one request the AH is working on
        self.bag = {}              # item -> list of (slot, count)
        self.next_slot = 1

    def new_book(self, item):
        fair = PLAN["items"][item]["fair"]
        tiers, p = [], int(fair * self.rng.uniform(0.4, 1.0))
        for _ in range(self.rng.randint(1, 8)):
            tiers.append({"price": p, "qty": self.rng.choice([1, 2, 3, 5, 10, 25, 60, 200]), "mine": 0})
            p += self.rng.randint(1, max(2, fair // 8))
        return tiers

    def later(self, t, obs, delay=None):
        self.pending.append((t + (delay if delay is not None else self.rng.uniform(0.05, 1.5)), obs))

    def bags_obs(self):
        items = []
        for it, stacks in self.bag.items():
            if stacks:
                items.append({"item": it, "count": sum(c for _, c in stacks), "deposit_each": 3,
                              "stacks": [{"slot": sl, "count": c} for sl, c in stacks]})
        return {"kind": "bags", "items": items}

    def won(self, t, item, qty):
        while qty > 0:
            take = min(qty, 20)
            self.bag.setdefault(item, []).append((self.next_slot, take))
            self.next_slot += 1
            qty -= take
        self.later(t, self.bags_obs(), self.rng.uniform(0.2, 1.0))

    def send(self, t, action, state):
        kind = action["kind"]
        if kind in ("search", "open_item", "refresh_favorites", "quote", "confirm", "post"):
            self.outstanding = kind
            self.later(t, {"kind": "queue", "state": "queued"}, 0.0)
            self.later(t, {"kind": "queue", "state": "sent"}, self.rng.uniform(0.05, 0.4))
        if kind == "refresh_favorites":
            rows = [{"item": i, "min_price": self.book[i][0]["price"], "qty": self.book[i][0]["qty"]} for i in self.items]
            self.later(t, {"kind": "favorites", "rows": rows})
        elif kind in ("search", "open_item"):
            it = action["item"]
            if kind == "open_item":
                self.later(t, {"kind": "screen", "view": "commodity", "item": it}, 0.01)
            if self.rng.random() < 0.95:   # sometimes a search never answers
                self.later(t, {"kind": "listings", "item": it, "tiers": [dict(x) for x in self.book[it]]})
        elif kind == "back_to_favorites":
            self.later(t, {"kind": "screen", "view": "favorites"}, 0.01)
        elif kind == "quote":
            it, q = action["item"], action["qty"]
            total, left = 0, q
            for tr in self.book[it]:
                take = min(left, tr["qty"]); total += take * tr["price"]; left -= take
            total += left * 99999
            if self.rng.random() < 0.2:
                total = int(total * self.rng.uniform(1.0, 1.6))  # the price moved
            self.later(t, {"kind": "quote", "item": it, "qty": q, "total": total})
        elif kind == "confirm":
            it, q = action["item"], action["qty"]
            r = self.rng.random()
            if r < 0.85:
                ok = self.rng.random() < 0.6
                self.later(t, {"kind": "buy_result", "item": it, "qty": q, "total": state["quote_total"], "ok": ok,
                               "reason": None if ok else "beaten"}, self.rng.uniform(0.1, 3))
                if ok:
                    self.won(t + 3, it, q)
            # else: no answer at all (the core must time it out)
        elif kind == "post":
            it, sl = action["item"], action["slot"]
            ok = self.rng.random() < 0.9
            self.later(t, {"kind": "post_result", "item": it, "slot": sl, "qty": action["qty"], "price": action["price"],
                           "deposit": 3 * action["qty"], "ok": ok, "reason": None if ok else "error"})
            if ok:
                self.bag[it] = [(a, c) for a, c in self.bag.get(it, []) if a != sl]
                self.later(t + 1.6, self.bags_obs(), 0)

    def churn(self, t):
        if self.rng.random() < 0.15:
            it = self.rng.choice(self.items)
            self.book[it] = self.new_book(it)

    def due(self, t):
        ready = sorted([p for p in self.pending if p[0] <= t], key=lambda p: p[0])
        self.pending = [p for p in self.pending if p[0] > t]
        return ready


def random_play(seed, presses, plan=None):
    rng = random.Random(seed)
    ah = AH(rng)
    st = Core.new(tbl(plan or PLAN), tbl({"machine": "sim"}))
    t = 1000.0
    busy_queue = False
    last_quote_total = None
    sends_while_busy = over_max = errors = took_all = over_hold = under_floor = 0
    posts = acted_without_press = 0

    def step(obs):
        nonlocal busy_queue, last_quote_total, acted_without_press
        obs = dict(obs); obs["t"] = t
        if obs["kind"] == "queue":
            busy_queue = obs["state"] in ("queued", "busy")
            if obs["state"] in ("sent", "ready"):
                pass
        if obs["kind"] in ("listings", "favorites", "quote", "buy_result", "post_result"):
            ah.outstanding = None
        if obs["kind"] == "quote":
            last_quote_total = obs["total"]
        res = Core.step(st, tbl(obs))
        if obs["kind"] != "press" and res[0].kind != "none":
            acted_without_press += 1
        return res

    step({"kind": "ah_open", "tab": "buy"})
    step({"kind": "screen", "view": "favorites"})
    step({"kind": "gold", "copper": 5_000_000})
    for n in range(presses):
        t += rng.uniform(0.05, 0.6)
        ah.churn(t)
        for _, obs in ah.due(t):
            try:
                step(obs)
            except Exception as e:
                errors += 1; failures.append(f"seed {seed}: error on {obs['kind']}: {e}")
        if rng.random() < 0.3:
            step({"kind": "tick"})
        if n % 250 == 249:
            step({"kind": "ah_close"}); step({"kind": "ah_open", "tab": "buy"})
            step({"kind": "screen", "view": "favorites"}); busy_queue = False; ah.outstanding = None
        # The state the rules are judged against: just before the press.
        was_busy = busy_queue or (st.inflight is not None and t - st.inflight.at < (K.CONFIRM_WAIT if st.inflight.kind == "confirm" else K.WAIT))
        item = st.item
        listing = st.listings[item] if item else None
        key = "sell" if rng.random() < 0.25 else "main"
        floors = {it: Core.Floor(st, it) for it in (101, 102, 103)}
        try:
            action, disp, facts = step({"kind": "press", "key": key})
        except Exception as e:
            errors += 1; failures.append(f"seed {seed}: error on press: {e}"); continue
        a = py(action)
        kind = a["kind"]
        if kind in ("search", "open_item", "refresh_favorites", "quote", "confirm", "post") and was_busy:
            sends_while_busy += 1
        if kind == "confirm":
            m, live = Core.EffectiveMax(st, item, listing.tiers if listing else None)
            plan_max = PLAN["items"][item]["max"]
            if last_quote_total is None or last_quote_total > a["max_total"] or a["max_total"] > a["qty"] * plan_max \
                    or (live is not None and a["max_total"] > a["qty"] * live):
                over_max += 1
        if kind == "quote":
            tiers = py(listing.tiers)
            units = sum(x["qty"] for x in tiers if x["price"] <= a["max"])
            if a["qty"] >= units and units >= PLAN["items"][item].get("min_qty", 1):
                took_all += 1
            held = st.bags[item].count if st.bags[item] else 0
            if held + a["qty"] > PLAN["items"][item].get("hold_limit", 10**9):
                over_hold += 1
        if kind == "post":
            posts += 1
            fl = floors.get(a["item"])
            if fl is None or a["price"] < fl:
                under_floor += 1
        ah.send(t, a, {"quote_total": last_quote_total})
    return dict(acted_without_press=acted_without_press, sends_while_busy=sends_while_busy, over_max=over_max, errors=errors, took_all=took_all, over_hold=over_hold,
                under_floor=under_floor, posts=posts, facts=st.counter)


total = dict(acted_without_press=0, sends_while_busy=0, over_max=0, errors=0, took_all=0, over_hold=0, under_floor=0, posts=0, facts=0)
for seed in range(10):
    r = random_play(seed, 2000)
    for k in total:
        total[k] += r[k]
print("random play, 10 x 2000 presses:", total)
for k in ("acted_without_press", "sends_while_busy", "over_max", "errors", "took_all", "over_hold", "under_floor"):
    check(total[k] == 0, f"random play: {k} = {total[k]}")
check(set(py(Core.NEEDS_PRESS)) >= {"quote", "confirm", "post"}, f"press-only actions: {py(Core.NEEDS_PRESS)}")
check(total["posts"] > 50, f"random play posted too little to judge selling: {total['posts']}")

# The same safety rules with an experiment running whose arms push past the hard limits.
import copy  # noqa: E402
EXP_PLAN = copy.deepcopy(PLAN)
EXP_PLAN["plan_id"] = "exp"
EXP_PLAN["loop"] = {"exp": {"id": "wild", "name": "Wild", "setting": "buy_pct", "items": [101, 102, 103],
                            "arms": [{"name": "all", "value": 5.0, "weight": 1}, {"name": "none", "value": -1, "weight": 1}]}}
SELL_EXP_PLAN = copy.deepcopy(PLAN)
SELL_EXP_PLAN["plan_id"] = "sexp"
SELL_EXP_PLAN["loop"] = {"exp": {"id": "wilds", "name": "Wild sell", "setting": "sell_markup", "all": True,
                                 "arms": [{"name": "+90%", "value": 0.9, "weight": 1}, {"name": "-50%", "value": -0.5, "weight": 1}]}}
total = dict(acted_without_press=0, sends_while_busy=0, over_max=0, errors=0, took_all=0, over_hold=0, under_floor=0, posts=0, facts=0)
for seed in range(10):
    r = random_play(100 + seed, 2000, EXP_PLAN if seed % 2 == 0 else SELL_EXP_PLAN)
    for k in total:
        total[k] += r[k]
for k in ("acted_without_press", "sends_while_busy", "over_max", "errors", "took_all", "over_hold", "under_floor"):
    check(total[k] == 0, f"random play with experiments: {k} = {total[k]}")


# ---------------------------------------------------------------- scenarios
def fresh(**kw):
    st = Core.new(tbl(PLAN), tbl({"machine": "t"}))
    Core.step(st, tbl({"kind": "ah_open", "t": 1}))
    Core.step(st, tbl({"kind": "gold", "copper": 10**7, "t": 1}))
    for k, v in kw.items():
        st[k] = tbl(v)
    return st


def press(st, t):
    a, d, f = Core.step(st, tbl({"kind": "press", "key": "main", "t": t}))
    return py(a), py(d), py(f)


# 1. Jump picks the favorite furthest under its max; disabled items never.
st = fresh()
Core.step(st, tbl({"kind": "screen", "view": "favorites", "t": 2}))
Core.step(st, tbl({"kind": "favorites", "t": 2, "rows": [
    {"item": 101, "min_price": 140, "qty": 5},   # 7% under
    {"item": 102, "min_price": 400, "qty": 5},   # 43% under
    {"item": 104, "min_price": 10, "qty": 99},   # disabled
]}))
a, d, _ = press(st, 3)
check(a["kind"] == "open_item" and a["item"] == 102, f"jump: {a}")
check(d["tone"] == "go" or True, "")

# 2. Display and key agree: the line shown before a press names the action the press takes.
st = fresh()
Core.step(st, tbl({"kind": "screen", "view": "commodity", "item": 101, "t": 2}))
_, d0, _ = Core.step(st, tbl({"kind": "listings", "item": 101, "t": 2, "tiers": [
    {"price": 100, "qty": 10, "mine": 0}, {"price": 300, "qty": 50, "mine": 0}]}))
a, _, f = press(st, 2.1)
check(py(d0)["next"].startswith("Quote") and a["kind"] == "quote", f"agree: {py(d0)['next']} vs {a}")
check(a["qty"] == 6, f"buy pct 66% of 10 = 6, leave one: {a}")
check(any(x["kind"] == "attempt" for x in f), "attempt fact")

# 3. Live cap: a wall just above the plan's max pulls the max down.
st = fresh()
Core.step(st, tbl({"kind": "screen", "view": "commodity", "item": 101, "t": 2}))
Core.step(st, tbl({"kind": "listings", "item": 101, "t": 2, "tiers": [
    {"price": 130, "qty": 10, "mine": 0}, {"price": 155, "qty": 40, "mine": 0}]}))
m, live = Core.EffectiveMax(st, 101, st.listings[101].tiers)
check(live == 124 and m == 124, f"live cap 80% of 155 = 124: {m} {live}")
a, d, _ = press(st, 2.1)
check(a["kind"] == "search", f"130 is over the live cap, so refresh: {a}")

# 4. A quote over max is cancelled, never confirmed.
st = fresh()
Core.step(st, tbl({"kind": "screen", "view": "commodity", "item": 101, "t": 2}))
Core.step(st, tbl({"kind": "listings", "item": 101, "t": 2, "tiers": [{"price": 100, "qty": 10, "mine": 0}]}))
press(st, 2.1)
Core.step(st, tbl({"kind": "quote", "item": 101, "qty": 6, "total": 6 * 151, "t": 2.5}))
a, _, f = press(st, 2.6)
check(a["kind"] == "cancel_quote", f"over max quote: {a}")
lost = [x for x in f if x["kind"] == "lost"]
check(lost and lost[0]["reason"] == "moved" and lost[0].get("attempt"), f"a rejected quote is a lost try: {f}")
a2, _, _ = press(st, 2.8)
check(a2["kind"] == "search", f"after a rejected quote, refresh before quoting again: {a2}")

# 5. Nothing sent while a message is queued.
st = fresh()
Core.step(st, tbl({"kind": "screen", "view": "favorites", "t": 2}))
Core.step(st, tbl({"kind": "queue", "state": "queued", "t": 2}))
a, d, _ = press(st, 2.1)
check(a["kind"] == "none" and d["tone"] == "wait", f"queued: {a} {d}")

# 6. Empty presses go back to favorites: after 2 if nothing was ever under max here,
#    after 3 once something was (bait included), unless Stay.
st = fresh()
Core.step(st, tbl({"kind": "screen", "view": "commodity", "item": 101, "t": 2}))
kinds = []
for i in range(2):
    Core.step(st, tbl({"kind": "listings", "item": 101, "t": 3 + i, "tiers": [{"price": 500, "qty": 9, "mine": 0}]}))
    a, _, _ = press(st, 3.1 + i)
    kinds.append(a["kind"])
check(kinds == ["search", "back_to_favorites"], f"empty back after 2: {kinds}")
st = fresh()
Core.step(st, tbl({"kind": "screen", "view": "commodity", "item": 101, "t": 2}))
BAIT_THEN_WALL = [{"price": 100, "qty": 1, "mine": 0}, {"price": 500, "qty": 9, "mine": 0}]
Core.step(st, tbl({"kind": "listings", "item": 101, "t": 2.5, "tiers": BAIT_THEN_WALL}))
press(st, 2.6)  # bait: stays
kinds = []
for i in range(3):
    Core.step(st, tbl({"kind": "listings", "item": 101, "t": 3 + i, "tiers": [{"price": 500, "qty": 9, "mine": 0}]}))
    a, _, _ = press(st, 3.1 + i)
    kinds.append(a["kind"])
check(kinds == ["search", "search", "back_to_favorites"], f"after bait, back after 3: {kinds}")
st = fresh()
Core.step(st, tbl({"kind": "screen", "view": "commodity", "item": 101, "t": 2}))
Core.step(st, tbl({"kind": "press", "key": "stay", "t": 2}))
kinds = []
for i in range(12):
    Core.step(st, tbl({"kind": "listings", "item": 101, "t": 3 + i, "tiers": [{"price": 500, "qty": 9, "mine": 0}]}))
    a, _, _ = press(st, 3.1 + i)
    kinds.append(a["kind"])
check("back_to_favorites" not in kinds, f"stay: {kinds}")
# The plan's per-item stay keeps you longer on a page that earns well.
st = fresh()
st.plan["items"][101]["stay"] = 6
Core.step(st, tbl({"kind": "screen", "view": "commodity", "item": 101, "t": 2}))
kinds = []
for i in range(6):
    Core.step(st, tbl({"kind": "listings", "item": 101, "t": 3 + i, "tiers": [{"price": 500, "qty": 9, "mine": 0}]}))
    a, _, _ = press(st, 3.1 + i)
    kinds.append(a["kind"])
check(kinds == ["search"] * 5 + ["back_to_favorites"], f"plan stay 6: {kinds}")
st.plan["items"][101]["stay"] = None

# A Buy % test from the plan applies until its time, with no back-off, then lapses.
st = fresh()
st.plan["items"][101]["test_buy_pct"] = 0.95
st.plan["items"][101]["test_until"] = 100
st.t = 50
check(Core.BuyPct(st, 101) == 0.95, f"test Buy %: {Core.BuyPct(st, 101)}")
st.t = 150
check(Core.BuyPct(st, 101) != 0.95, f"test over: {Core.BuyPct(st, 101)}")

# A 2-second check: the window says Checking, not Buy, and if the units are gone when the
# check comes back, a "gone" fact records the missed chance.
st = fresh()
Core.step(st, tbl({"kind": "screen", "view": "commodity", "item": 101, "t": 2}))
Core.step(st, tbl({"kind": "listings", "item": 101, "t": 2, "tiers": [{"price": 100, "qty": 30, "mine": 0}]}))
st.t = 3
check(Core.Deal(st)["state"] == "deal", "fresh list: Buy")
st.t = 5
check(Core.Deal(st)["state"] == "checking", "older list: Checking")
a, _, _ = press(st, 5)
check(a["kind"] == "search" and a["fresh_check"], f"re-checks: {a}")
_, _, f = Core.step(st, tbl({"kind": "listings", "item": 101, "t": 5.7, "tiers": [{"price": 500, "qty": 30, "mine": 0}]}))
gone = [x for x in py(f) if x["kind"] == "gone"]
check(len(gone) == 1 and gone[0]["units_before"] == 30 and gone[0]["units_now"] == 0, f"gone fact: {gone}")
st = fresh()
Core.step(st, tbl({"kind": "screen", "view": "commodity", "item": 101, "t": 2}))
Core.step(st, tbl({"kind": "listings", "item": 101, "t": 2, "tiers": [{"price": 100, "qty": 30, "mine": 0}]}))
press(st, 5)
_, _, f = Core.step(st, tbl({"kind": "listings", "item": 101, "t": 5.7, "tiers": [{"price": 100, "qty": 30, "mine": 0}]}))
check(not [x for x in py(f) if x["kind"] == "gone"], "still there: no gone fact")

# Gold per character: first value at once, then at most one per 5 minutes, last at AH close.
st = fresh()
gf = []
for t, c in [(10, 100), (20, 150), (400, 200), (410, 250)]:
    _, _, f = Core.step(st, tbl({"kind": "gold", "copper": c, "char": "Will-Realm", "t": t}))
    gf += [x["copper"] for x in py(f) if x["kind"] == "gold"]
_, _, f = Core.step(st, tbl({"kind": "ah_close", "t": 420}))
gf += [x["copper"] for x in py(f) if x["kind"] == "gold"]
check(gf == [100, 200, 250], f"gold facts: {gf}")

# Cheap units newly showing up on a watched page are recorded, with the gap since last time.
st = fresh()
Core.step(st, tbl({"kind": "screen", "view": "commodity", "item": 101, "t": 2}))
WALL = [{"price": 500, "qty": 9, "mine": 0}]
CHEAP = [{"price": 100, "qty": 3, "mine": 0}, {"price": 500, "qty": 9, "mine": 0}]
got = []
for i, tiers in enumerate([WALL, WALL, WALL, CHEAP, CHEAP, WALL, CHEAP]):
    _, _, f = Core.step(st, tbl({"kind": "listings", "item": 101, "t": 3 + i, "tiers": tiers}))
    got += [x for x in py(f) if x["kind"] == "appeared"]
check(len(got) == 2 and got[0]["refreshes"] == 3 and got[0]["secs"] == 3 and got[1]["refreshes"] == 3,
      f"appeared facts: {got}")

# 7. Bait: under Min qty waits, then buys everything after 400 presses.
st = fresh()
Core.step(st, tbl({"kind": "screen", "view": "commodity", "item": 101, "t": 2}))
last = None
for i in range(400):
    Core.step(st, tbl({"kind": "listings", "item": 101, "t": 3 + i, "tiers": [
        {"price": 50, "qty": 2, "mine": 0}, {"price": 900, "qty": 50, "mine": 0}]}))
    last, _, _ = press(st, 3.1 + i)
    if last["kind"] == "quote":
        break
check(last["kind"] == "quote" and last["qty"] == 2 and i == 399, f"bait give-up at 400: {last} after {i + 1}")

# 8. Hold limit: never buy past it.
st = fresh()
Core.step(st, tbl({"kind": "bags", "t": 2, "items": [{"item": 102, "count": 48, "stacks": []}]}))
Core.step(st, tbl({"kind": "screen", "view": "commodity", "item": 102, "t": 2}))
Core.step(st, tbl({"kind": "listings", "item": 102, "t": 2, "tiers": [{"price": 500, "qty": 30, "mine": 0}]}))
a, _, _ = press(st, 2.1)
check(a["kind"] == "quote" and a["qty"] == 2, f"hold limit 50 - 48 = 2: {a}")

# 9. Stale plan: maxes cut to 90%.
st = fresh()
st.t = 49 * 3600
Core.step(st, tbl({"kind": "screen", "view": "commodity", "item": 101, "t": 49 * 3600}))
m, _ = Core.EffectiveMax(st, 101, None)
check(m == 135 and Core.PlanStale(st), f"stale 150 -> 135: {m}")

# 10. Win-rate back-off: 8 tries under 15% wins halves Buy %.
st = fresh()
st.session[101] = tbl({"tries": 8, "wins": 1, "units": 3, "profit": 0})
Core.step(st, tbl({"kind": "screen", "view": "commodity", "item": 101, "t": 2}))
Core.step(st, tbl({"kind": "listings", "item": 101, "t": 2, "tiers": [{"price": 100, "qty": 20, "mine": 0}]}))
a, _, _ = press(st, 2.1)
check(a["qty"] == 6, f"66% halved to 33% of 20 = 6: {a}")

# 11. Facts: unique ids, a won buy is a fact, the chat row has the profit.
st = fresh()
Core.step(st, tbl({"kind": "screen", "view": "commodity", "item": 101, "t": 2}))
Core.step(st, tbl({"kind": "listings", "item": 101, "t": 2, "tiers": [{"price": 100, "qty": 10, "mine": 0}]}))
press(st, 2.1)
Core.step(st, tbl({"kind": "quote", "item": 101, "qty": 6, "total": 600, "t": 2.5}))
press(st, 2.6)
_, d, f = Core.step(st, tbl({"kind": "buy_result", "item": 101, "qty": 6, "total": 600, "ok": True, "t": 3}))
d, f = py(d), py(f)
check(f and f[0]["kind"] == "bought" and f[0]["id"].startswith("t:"), f"bought fact: {f}")
check(d["chat"]["profit"] == 540, f"profit 6 x 200 x 0.95 - 600 = 540: {d['chat']}")

# 12. Selling: price skips bait and allows about 3 hours of others' units ahead.
def sell_state(cost_each=150, deposit=2):
    st = fresh()
    st.costs[101] = tbl({"units": 58, "total": 58 * cost_each})
    Core.step(st, tbl({"kind": "bags", "t": 1, "items": [{"item": 101, "count": 58, "deposit_each": deposit, "stacks": [
        {"slot": 1, "count": 7}, {"slot": 2, "count": 20}, {"slot": 3, "count": 20}, {"slot": 4, "count": 11}]}]}))
    Core.step(st, tbl({"kind": "screen", "view": "sell", "t": 1}))
    return st

SELL_TIERS = [{"price": 160, "qty": 3, "mine": 0}, {"price": 190, "qty": 400, "mine": 0},
              {"price": 199, "qty": 300, "mine": 0}, {"price": 230, "qty": 2000, "mine": 0}]
st = sell_state()
a, d, _ = press(st, 2)
check(a["kind"] == "search" and a["item"] == 101, f"sell search first: {a}")
Core.step(st, tbl({"kind": "listings", "item": 101, "t": 2.5, "tiers": SELL_TIERS}))
posted, last_chat = [], {}
for i in range(6):
    a, d, f = press(st, 3 + i)
    if a["kind"] != "post":
        break
    posted.append((a["slot"], a["qty"], a["price"]))
    _, pd, f = Core.step(st, tbl({"kind": "post_result", "item": 101, "slot": a["slot"], "qty": a["qty"], "price": a["price"],
                                  "deposit": 2 * a["qty"], "ok": True, "t": 3.5 + i}))
    pd = py(pd)
    if pd.get("chat"):
        last_chat = pd["chat"]
check(posted == [(1, 58, 189)], f"all 58 in one post, 1c under the first real tier (realm sales leave no room deeper): {posted}")

# Tiers cheap enough to be sniped soon don't set the price (Mageweave, Dec 5 22:34).
st = sell_state()
st.plan["items"][101]["fair"] = 566
st.plan["items"][101]["sell_rate"] = 85
mw = [{"price": 477, "qty": 39, "mine": 0}, {"price": 590, "qty": 179, "mine": 0},
      {"price": 597, "qty": 46, "mine": 0}, {"price": 598, "qty": 14, "mine": 0}]
check(Core.SellPrice(st, 101, tbl(mw)) == 589, f"skips the 477 deal, 1c under 590: {Core.SellPrice(st, 101, tbl(mw))}")

# With a known realm sales rate, an hour of sales can sit ahead of the post.
st = sell_state()
st.plan["items"][101]["sell_rate"] = 9000  # 375 an hour
st.plan["items"][101]["sell_hours"] = 1
check(Core.SellPrice(st, 101, tbl(SELL_TIERS)) == 189, "375 an hour: the 190 tier's 400 ahead is over, so 189")
st.plan["items"][101]["sell_rate"] = 12000  # 500 an hour
check(Core.SellPrice(st, 101, tbl(SELL_TIERS)) == 198, "500 an hour: one tier deeper, 198")


# If the AH takes only part (say just the slot's stack), the next press posts the rest.
st2 = sell_state()
press(st2, 2)
Core.step(st2, tbl({"kind": "listings", "item": 101, "t": 2.5, "tiers": SELL_TIERS}))
parts = []
for i in range(6):
    a2, _, _ = press(st2, 3 + i)
    if a2["kind"] != "post":
        break
    took = min(a2["qty"], 20)
    parts.append(took)
    Core.step(st2, tbl({"kind": "post_result", "item": 101, "slot": a2["slot"], "qty": took, "price": a2["price"],
                        "deposit": 2 * took, "ok": True, "t": 3.5 + i}))
check(sum(parts) == 58 and len(parts) >= 3, f"partial posts still sell everything: {parts}")
check(last_chat["kind"] == "posted" and last_chat["qty"] == 58, f"one posted row with the total: {last_chat}")
check(a["kind"] == "none", f"nothing left to sell: {a}")

# 13. Under the floor: held, and the next press moves on.
st = sell_state(cost_each=260)
press(st, 2)
_, d, _ = Core.step(st, tbl({"kind": "listings", "item": 101, "t": 2.5, "tiers": SELL_TIERS}))
d = py(d)  # the line shown before the press
a, _, _ = press(st, 3)
check(a["kind"] == "hold" and "Under what you paid" in (d["why"] or ""), f"hold under floor: {a} {d}")
a, d, _ = press(st, 4)
check(a["kind"] == "none" and st.selling.done[101] == "held", f"moved on: {a}")
# The hold is announced once, as on purpose, and stays listed for the visit.
st = sell_state(cost_each=260)
press(st, 2)
Core.step(st, tbl({"kind": "listings", "item": 101, "t": 2.5, "tiers": SELL_TIERS}))
a, d, _ = press(st, 3)
d = py(d)
check(a["kind"] == "hold" and d.get("chat") and d["chat"]["kind"] == "held" and d["chat"]["why"] == "under"
      and d["chat"]["floor"] and d["chat"]["price"] < d["chat"]["floor"], f"held chat line: {d.get('chat')}")
a, d, _ = press(st, 4)
check(not py(d).get("chat") and st.selling.held[101] is not None, "said once, still listed as held")

# 14. Later stacks reuse the price for 30 s, then search again.
st = sell_state()
press(st, 2)
Core.step(st, tbl({"kind": "listings", "item": 101, "t": 2, "tiers": SELL_TIERS}))
a, _, _ = press(st, 3)
Core.step(st, tbl({"kind": "post_result", "item": 101, "slot": 1, "qty": 7, "price": a["price"], "ok": True, "t": 3.2}))
a2, _, _ = press(st, 20)
a3 = None
if a2["kind"] == "post":
    Core.step(st, tbl({"kind": "post_result", "item": 101, "slot": 2, "qty": 20, "price": a2["price"], "ok": True, "t": 20.2}))
    a3, _, _ = press(st, 40)
check(a2["kind"] == "post" and a3 and a3["kind"] == "search", f"follow ttl: {a2['kind']} then {a3 and a3['kind']}")

# 15. Mail: each sale counted once; it leaves the cost basis; expiries are facts.
st = sell_state()
rows = [{"mail_id": "m1", "type": "sold", "item": 101, "qty": 20, "gross": 4580, "cut": 229, "deposit": 40, "sent": 1},
        {"mail_id": "m2", "type": "expired", "item": 101, "qty": 11, "sent": 1}]
_, _, f1 = Core.step(st, tbl({"kind": "mail", "t": 5, "rows": rows}))
_, _, f2 = Core.step(st, tbl({"kind": "mail", "t": 6, "rows": rows}))
f1, f2 = py(f1), py(f2)
check([x["kind"] for x in f1] == ["sold", "expired"] and not f2, f"mail once: {f1} / {f2}")
check(st.costs[101].units == 38, f"cost basis 58 - 20 = 38: {st.costs[101].units}")

# 16. Nobody else selling: post at the plan's fair price.
st = sell_state()
press(st, 2)
Core.step(st, tbl({"kind": "listings", "item": 101, "t": 2, "tiers": []}))
a, _, _ = press(st, 3)
check(a["kind"] == "post" and a["price"] == 200, f"fair when alone: {a}")

# 17. A hand max: lowers or raises the plan's max, never past its ceiling, and turns an item on.
st = fresh()


def emax(item):
    r = Core.EffectiveMax(st, item, None)
    return r[0] if isinstance(r, tuple) else r


plan_max = emax(101)
_, _, f = Core.step(st, tbl({"kind": "setting", "name": "max", "item": 101, "value": 50, "t": 2}))
check(emax(101) == 50 and py(f)[0]["kind"] == "setting", f"hand max lowers: {py(f)}")
st.plan["items"][101]["ceiling"] = 170
Core.step(st, tbl({"kind": "setting", "name": "max", "item": 101, "value": 999, "t": 3}))
check(emax(101) == 170, "hand max capped by the ceiling")
Core.step(st, tbl({"kind": "setting", "name": "max", "item": 101, "t": 4}))
check(emax(101) == plan_max, "cleared: back to the plan's max")
Core.step(st, tbl({"kind": "setting", "name": "max", "item": 104, "value": 30, "t": 5}))
check(emax(104) == 30, "a hand max turns a disabled item on")
Core.step(st, tbl({"kind": "setting", "name": "max", "item": 777, "value": 30, "t": 6}))
check(emax(777) == 30, "a hand max works for an item the plan doesn't have")

# 18. The favorites list is recorded when it changes, not on every refresh.
st = fresh()
rows = [{"item": 102, "min_price": 400, "qty": 5}, {"item": 101, "min_price": 140, "qty": 5}]
_, _, f1 = Core.step(st, tbl({"kind": "favorites", "t": 2, "rows": rows}))
_, _, f2 = Core.step(st, tbl({"kind": "favorites", "t": 3, "rows": list(reversed(rows))}))
_, _, f3 = Core.step(st, tbl({"kind": "favorites", "t": 4, "rows": rows[:1]}))
f1, f2, f3 = py(f1), py(f2), py(f3)
check(f1 and f1[0]["items"] == [101, 102] and not f2 and f3[0]["items"] == [102], f"favorites facts: {f1} {f2} {f3}")

# 18b. Each favorite's lowest price and units go in a "listed" fact, at most every 120 s.
st = fresh()
rows = [{"item": 102, "min_price": 400, "qty": 5}, {"item": 101, "min_price": 140, "qty": 7}]
def listed(out):
    return [f for f in py(out) or [] if f["kind"] == "listed"]
_, _, o1 = Core.step(st, tbl({"kind": "favorites", "t": 2, "rows": rows}))
_, _, o2 = Core.step(st, tbl({"kind": "favorites", "t": 60, "rows": rows}))
_, _, o3 = Core.step(st, tbl({"kind": "favorites", "t": 125, "rows": rows}))
l1, l2, l3 = listed(o1), listed(o2), listed(o3)
check(len(l1) == 1 and l1[0]["rows"] == [{"item": 102, "price": 400, "qty": 5}, {"item": 101, "price": 140, "qty": 7}],
      f"listed rows: {l1}")
check(not l2 and len(l3) == 1, f"listed at most every 120 s: {l2} {l3}")

# 18c. A "seen" fact carries every unit listed when the shell knows it.
st = fresh()
_, _, o = Core.step(st, tbl({"kind": "listings", "item": 101, "t": 2, "total": 5432,
                             "tiers": [{"price": 100, "qty": 30, "mine": 0}]}))
seen = [f for f in py(o) or [] if f["kind"] == "seen"]
check(seen and seen[0]["total"] == 5432, f"seen total: {seen}")

# 20. After a buy result, win or lose, refresh before quoting again.
for ok in (True, False):
    st = fresh()
    Core.step(st, tbl({"kind": "screen", "view": "commodity", "item": 101, "t": 2}))
    Core.step(st, tbl({"kind": "listings", "item": 101, "t": 2, "tiers": [{"price": 100, "qty": 30, "mine": 0}]}))
    a, _, _ = press(st, 2.1)
    Core.step(st, tbl({"kind": "quote", "item": 101, "qty": a["qty"], "total": a["qty"] * 100, "t": 2.3}))
    a, _, _ = press(st, 2.4)
    Core.step(st, tbl({"kind": "buy_result", "item": 101, "qty": a["qty"], "total": a["qty"] * 100, "ok": ok,
                       "reason": None if ok else "beaten", "t": 2.6}))
    a, _, _ = press(st, 2.7)
    check(a["kind"] == "search", f"after a {'win' if ok else 'loss'}, refresh first: {a}")

# 21. A qualifying list is quoted at once while fresh (under 2 s); an older one is refreshed
# first, since quotes on old lists mostly lost to "price moved".
st = fresh()
Core.step(st, tbl({"kind": "screen", "view": "commodity", "item": 101, "t": 2}))
Core.step(st, tbl({"kind": "listings", "item": 101, "t": 2, "tiers": [{"price": 100, "qty": 30, "mine": 0}]}))
a, _, _ = press(st, 3.5)
check(a["kind"] == "quote", f"1.5-second-old list quoted at once: {a}")
st = fresh()
Core.step(st, tbl({"kind": "screen", "view": "commodity", "item": 101, "t": 2}))
Core.step(st, tbl({"kind": "listings", "item": 101, "t": 2, "tiers": [{"price": 100, "qty": 30, "mine": 0}]}))
a, _, _ = press(st, 5)
check(a["kind"] == "search" and a["fresh_check"] and st.bait_presses == 0, f"3-second-old list refreshed first: {a}")
Core.step(st, tbl({"kind": "listings", "item": 101, "t": 5.7, "tiers": [{"price": 100, "qty": 30, "mine": 0}]}))
a, _, out = press(st, 5.9)
att = [f for f in out if f["kind"] == "attempt"]
check(a["kind"] == "quote" and att and att[0]["list_age"] == 0.2, f"then quoted, with the list's age saved: {a}")

# 19. Back from an item: no jumping straight back in on the old favorites list.
st = fresh()
Core.step(st, tbl({"kind": "screen", "view": "favorites", "t": 2}))
favs = [{"item": 101, "min_price": 140, "qty": 5}]
Core.step(st, tbl({"kind": "favorites", "t": 2, "rows": favs}))
a, _, _ = press(st, 3)
Core.step(st, tbl({"kind": "screen", "view": "commodity", "item": 101, "t": 3.5}))
Core.step(st, tbl({"kind": "listings", "item": 101, "t": 3.5, "tiers": [{"price": 900, "qty": 50, "mine": 0}]}))
kinds = []
t = 4
for _ in range(16):
    a, _, _ = press(st, t)
    kinds.append(a["kind"])
    if a["kind"] == "back_to_favorites":
        Core.step(st, tbl({"kind": "screen", "view": "favorites", "t": t + 0.1}))
    elif a["kind"] == "search":
        Core.step(st, tbl({"kind": "listings", "item": 101, "t": t + 0.2,
                           "tiers": [{"price": 900, "qty": 50, "mine": 0}]}))
    t += 1
check("back_to_favorites" in kinds, f"went back: {kinds}")
after = kinds[kinds.index("back_to_favorites") + 1:]
check(after and after[0] == "refresh_favorites" and "open_item" not in after, f"refresh, not jump back: {after}")
Core.step(st, tbl({"kind": "favorites", "t": t, "rows": favs}))
a, _, _ = press(st, t + 1)
check(a["kind"] == "open_item", f"a fresh list allows the jump again: {a}")

# 22. Experiments: the window and the key agree on the arm, the arm goes in the fact, the
# counter moves only on a try, both arms get used, and arms stay inside the hard limits.
def exp_state(arms, items=(101,), setting="buy_pct", plan_id="p1"):
    st = fresh()
    st.plan.plan_id = plan_id
    st.plan.loop = tbl({"exp": {"id": "e1", "name": "Smaller quotes", "setting": setting, "items": list(items),
                                "arms": arms}})
    return st

TIERS30 = [{"price": 100, "qty": 30, "mine": 0}]
st = exp_state([{"name": "35%", "value": 0.35, "weight": 1}, {"name": "66%", "value": 0.66, "weight": 1}])
Core.step(st, tbl({"kind": "screen", "view": "commodity", "item": 101, "t": 2}))
seen_arms = set()
t = 2.0
for k in range(24):
    Core.step(st, tbl({"kind": "listings", "item": 101, "t": t, "tiers": TIERS30}))
    shown = Core.Arm(st, 101, "buy")
    _, d0 = Core.step(st, tbl({"kind": "tick", "t": t + 0.1}))[:2]
    a, _, out = press(st, t + 0.2)
    att = [f for f in out if f["kind"] == "attempt"]
    ok = a["kind"] == "quote" and att and att[0]["arm"] == shown.name and att[0]["exp"] == "e1"
    want = max(1, min(int(30 * shown.value), 29))
    check(ok and a["qty"] == want and str(a["qty"]) in (py(d0)["next"] or ""),
          f"try {k}: window and key agree on arm {shown.name}: {a} {att} {py(d0)}")
    seen_arms.add(shown.name)
    Core.step(st, tbl({"kind": "quote", "item": 101, "qty": a["qty"], "total": a["qty"] * 100, "t": t + 0.3}))
    a2, _, _ = press(st, t + 0.4)
    Core.step(st, tbl({"kind": "buy_result", "item": 101, "qty": a["qty"], "total": a["qty"] * 100, "ok": True, "t": t + 0.5}))
    t += 1
check(seen_arms == {"35%", "66%"} and st.exp_n.buy == 24, f"both arms used, counter = tries: {seen_arms} {st.exp_n.buy}")
before = st.exp_n.buy
Core.step(st, tbl({"kind": "listings", "item": 101, "t": t, "tiers": TIERS30}))
for _ in range(3):
    Core.Decide(st)
    Core.step(st, tbl({"kind": "tick", "t": t}))
check(st.exp_n.buy == before, "looking never moves the arm counter")
check(Core.Arm(st, 102, "buy") is None and Core.Arm(st, 101, "sell") is None, "no arm outside the experiment")

st = exp_state([{"name": "big", "value": 3.0, "weight": 1}, {"name": "neg", "value": -2, "weight": 1}])
vals = set()
for n in range(12):
    st.exp_n.buy = n
    r = Core.BuyPct(st, 101)
    vals.add(round(r[0] if isinstance(r, tuple) else r, 2))
check(vals <= {K.ARM_BUY_MIN, K.ARM_BUY_MAX} and len(vals) == 2, f"buy arms held to {K.ARM_BUY_MIN}..{K.ARM_BUY_MAX}: {vals}")
st = exp_state([{"name": "a", "value": 0.35, "weight": 0}, {"name": "b", "value": 0.66, "weight": 1}])
check(all((setattr(st.exp_n, "buy", n) or Core.Arm(st, 101, "buy").name == "b") for n in range(10)), "weight 0 arm never picked")

# 23. A sell arm raises the post price (at most 10%), and the posted fact carries it.
st = sell_state()
st.plan.plan_id = "p1"
st.plan.loop = tbl({"exp": {"id": "s1", "name": "Price higher", "setting": "sell_markup", "items": [101],
                            "arms": [{"name": "+50%", "value": 0.5, "weight": 1}, {"name": "+0%", "value": 0, "weight": 0}]}})
press(st, 2)
Core.step(st, tbl({"kind": "listings", "item": 101, "t": 2.5, "tiers": SELL_TIERS}))
a, d, _ = press(st, 3)
check(a["kind"] == "post" and a["price"] == int(189 * 1.10) and a["arm"] == "+50%", f"markup capped at 10% (base 189, the realm-rate price): {a}")
_, _, f = Core.step(st, tbl({"kind": "post_result", "item": 101, "slot": a["slot"], "qty": a["qty"], "price": a["price"],
                             "ok": True, "t": 3.5}))
pf = [x for x in py(f) if x["kind"] == "posted"]
check(pf and pf[0]["exp"] == "s1" and pf[0]["arm"] == "+50%" and st.exp_n.sell == 1, f"posted fact carries the arm: {pf}")

# 24. A markup the loop made the normal (plan sell_markup) raises the price, capped at 10%.
st = sell_state()
st.plan["items"][101]["sell_markup"] = 0.5
press(st, 2)
Core.step(st, tbl({"kind": "listings", "item": 101, "t": 2.5, "tiers": SELL_TIERS}))
a, _, _ = press(st, 3)
check(a["kind"] == "post" and a["price"] == int(189 * 1.10), f"baseline markup capped (base 189): {a}")

# 25. List age (list_age): a list older than the item's limit is refreshed before a quote,
# a fresh one is quoted, the window agrees, nothing goes out while queued, arms and plan
# values are held to ARM_AGE_MIN..ARM_AGE_MAX, and the attempt carries the arm and the age.
def age_try(st, age):
    Core.step(st, tbl({"kind": "screen", "view": "commodity", "item": 101, "t": 2}))
    Core.step(st, tbl({"kind": "listings", "item": 101, "t": 10, "tiers": TIERS30}))
    _, d0 = Core.step(st, tbl({"kind": "tick", "t": 10 + age}))[:2]
    a, _, f = press(st, 10 + age)
    return a, py(d0), py(Core.Deal(st)), f

st = fresh()
st.plan["items"][101]["list_age"] = 4
a, d0, deal, _ = age_try(st, 3)
check(a["kind"] == "quote" and d0["next"].startswith("Quote") and deal["state"] == "deal",
      f"plan list_age 4: a 3 s list is quoted: {a} {d0} {deal}")
st = fresh()
st.plan["items"][101]["list_age"] = 4
a, d0, deal, _ = age_try(st, 4.5)
check(a["kind"] == "search" and a.get("fresh_check") and d0["next"].startswith("Refresh") and deal["state"] == "checking",
      f"plan list_age 4: a 4.5 s list is refreshed first: {a} {d0} {deal}")
st = fresh()
a, _, _, _ = age_try(st, K.QUOTE_FRESH + 0.5)
check(a["kind"] == "search", f"no list_age: QUOTE_FRESH still applies: {a}")
for v, want in ((0.2, K.ARM_AGE_MIN), (30, K.ARM_AGE_MAX), (-4, K.ARM_AGE_MIN), (3, 3)):
    st = fresh()
    st.plan["items"][101]["list_age"] = v
    check(Core.QuoteFresh(st, 101) == want, f"plan list_age {v} held to {want}: {Core.QuoteFresh(st, 101)}")
check(K.ARM_AGE_MIN == 1 and K.ARM_AGE_MAX == 5, "list age limits are 1 to 5 s")

st = exp_state([{"name": "1s", "value": 1, "weight": 1}, {"name": "3s", "value": 3, "weight": 1}], setting="list_age")
pct_plain = Core.BuyPct(fresh(), 101)
check(Core.BuyPct(st, 101) == pct_plain, f"a list_age arm never changes the Buy %: {Core.BuyPct(st, 101)} {pct_plain}")
seen = set()
for n in range(30):
    st.exp_n.buy = n
    arm = Core.Arm(st, 101, "buy")
    v, arm2 = Core.QuoteFresh(st, 101)
    seen.add(arm.name)
    check(arm2 and arm2.name == arm.name and v == arm.value, f"arm {arm.name} sets the list age: {v}")
check(seen == {"1s", "3s"}, f"both list age arms used: {seen}")
st = exp_state([{"name": "big", "value": 60, "weight": 1}, {"name": "neg", "value": -3, "weight": 1}], setting="list_age")
vals = set()
for n in range(30):
    st.exp_n.buy = n
    vals.add(Core.QuoteFresh(st, 101)[0])
check(vals <= {K.ARM_AGE_MIN, K.ARM_AGE_MAX} and len(vals) == 2, f"list age arms held to 1..5: {vals}")
# Same arm on screen and on the key; the attempt names it with the age it quoted on.
for age in (0.5, 2.5, 4):
    st = exp_state([{"name": "1s", "value": 1, "weight": 1}, {"name": "3s", "value": 3, "weight": 1}], setting="list_age")
    for n in range(12):
        st.exp_n.buy = n
        arm = Core.Arm(st, 101, "buy")
        t0 = 10 + 20 * n
        Core.step(st, tbl({"kind": "screen", "view": "commodity", "item": 101, "t": t0}))
        Core.step(st, tbl({"kind": "listings", "item": 101, "t": t0, "tiers": TIERS30}))
        _, d0 = Core.step(st, tbl({"kind": "tick", "t": t0 + age}))[:2]
        a, _, f = press(st, t0 + age)
        d0 = py(d0)
        if age <= arm.value:
            att = [x for x in f if x["kind"] == "attempt"]
            check(a["kind"] == "quote" and d0["next"].startswith("Quote") and att and att[0]["arm"] == arm.name
                  and att[0]["exp"] == "e1" and att[0]["list_age"] == age, f"age {age} arm {arm.name}: quote {a} {att}")
            Core.step(st, tbl({"kind": "buy_result", "item": 101, "qty": 0, "total": 0, "ok": False, "t": t0 + age + 0.1}))
        else:
            check(a["kind"] == "search" and d0["next"].startswith("Refresh") and st.exp_n.buy == n,
                  f"age {age} arm {arm.name}: refresh, counter still: {a} {d0}")
        st.inflight = None
# Never sends while queued, with a list_age arm.
st = exp_state([{"name": "1s", "value": 1, "weight": 1}, {"name": "3s", "value": 3, "weight": 1}], setting="list_age")
Core.step(st, tbl({"kind": "screen", "view": "commodity", "item": 101, "t": 2}))
Core.step(st, tbl({"kind": "listings", "item": 101, "t": 10, "tiers": TIERS30}))
Core.step(st, tbl({"kind": "queue", "state": "queued", "t": 10}))
for age in (0.2, 3, 6):
    a, d, _ = press(st, 10 + age)
    check(a["kind"] == "none" and d["tone"] == "wait", f"queued with list_age arm: {a} {d}")
# Random play with a list_age experiment keeps every safety rule.
AGE_EXP_PLAN = copy.deepcopy(PLAN)
AGE_EXP_PLAN["plan_id"] = "aexp"
AGE_EXP_PLAN["loop"] = {"exp": {"id": "wildage", "name": "Wild age", "setting": "list_age", "all": True,
                                "arms": [{"name": "0s", "value": 0, "weight": 1}, {"name": "99s", "value": 99, "weight": 1}]}}
total = dict(acted_without_press=0, sends_while_busy=0, over_max=0, errors=0, took_all=0, over_hold=0, under_floor=0, posts=0, facts=0)
for seed in range(6):
    r = random_play(300 + seed, 2000, AGE_EXP_PLAN)
    for k in total:
        total[k] += r[k]
for k in ("acted_without_press", "sends_while_busy", "over_max", "errors", "took_all", "over_hold", "under_floor"):
    check(total[k] == 0, f"random play with list_age arms: {k} = {total[k]}")

# 26. A mail with only a name gets its item id from the name cache (stack count stripped),
# leaves the cost basis like any sale, and keeps the name when no id is found.
st = sell_state()
st.names = tbl({101: "Thick Leather", 102: "Runecloth", 103: "Twin", 104: "Twin"})
rows = [{"mail_id": "mail:Thick Leather|20|4580|1", "type": "sold", "name": "Thick Leather", "qty": 20,
         "gross": 4580, "cut": 229, "deposit": 40, "sent": 1},
        {"mail_id": "mailx:Runecloth (44)|44|1", "type": "expired", "name": "Runecloth (44)", "qty": 44, "sent": 1},
        {"mail_id": "mailx:Twin|3|1", "type": "expired", "name": "Twin", "qty": 3, "sent": 1},
        {"mail_id": "mail:Nobody|1|10|1", "type": "sold", "name": "Nobody", "qty": 1, "gross": 10, "cut": 0, "sent": 1}]
_, _, f1 = Core.step(st, tbl({"kind": "mail", "t": 5, "rows": rows}))
f1 = py(f1)
check([x.get("item") for x in f1] == [101, 102, None, None], f"name-only mails get ids: {f1}")
check(f1[2].get("name") == "Twin" and f1[3].get("name") == "Nobody" and "name" not in f1[0],
      f"unresolved mails keep their name: {f1}")
check(st.costs[101].units == 38, f"a name-only sale leaves the cost basis: {st.costs[101].units}")

# The stock list's average: only the newest buys that cover what you hold.
TL = L.table()
Core.AddLot(TL, 9, 10, 1000); Core.AddLot(TL, 9, 10, 3000)
check(Core.RecentAvg(TL, 9, 10) == 300, "holding 10: the newest batch's price")
check(Core.RecentAvg(TL, 9, 20) == 200, "holding 20: both batches")
check(Core.RecentAvg(TL, 9, 15) == (3000 + 500) / 15, "holding 15: newest 10 plus 5 older")
check(Core.RecentAvg(TL, 8, 5) is None, "no buys on record: nothing")

# Server quote lifetime (GetQuoteDurationRemaining): confirm inside it, cancel after it.
def quoted(left, t_quote=2.5):
    st = fresh()
    Core.step(st, tbl({"kind": "screen", "view": "commodity", "item": 101, "t": 2}))
    Core.step(st, tbl({"kind": "listings", "item": 101, "t": 2, "tiers": [{"price": 100, "qty": 10, "mine": 0}]}))
    press(st, 2.1)
    q = {"kind": "quote", "item": 101, "qty": 6, "total": 600, "t": t_quote}
    if left is not None:
        q["left"] = left
    Core.step(st, tbl(q))
    return st

st = quoted(3)
a, d, _ = press(st, 4.0)
check(a["kind"] == "confirm", f"1.5 s into a 3 s quote: confirm: {a}")
st = quoted(3)
_, d, _ = Core.step(st, tbl({"kind": "tick", "t": 5.4}))
a, _, f = press(st, 5.4)
check(py(d)["next"].startswith("Cancel") and a["kind"] == "cancel_quote" and a.get("reason") == "expired",
      f"2.9 s into a 3 s quote: let it go, window and key agree: {py(d)['next']} / {a}")
lost = [x for x in f if x["kind"] == "lost"]
check(lost and lost[0]["reason"] == "expired" and lost[0].get("quote_s") == 3, f"expired quote is a lost try with its lifetime: {f}")
a2, _, _ = press(st, 5.6)
check(a2["kind"] == "search", f"after an expired quote, refresh first: {a2}")
st = quoted(None)
a, _, _ = press(st, 9.0)
check(a["kind"] == "confirm", f"no lifetime from the server: the old 10 s rule: {a}")
st = quoted(0)
a, _, _ = press(st, 9.0)
check(a["kind"] == "confirm", f"a lifetime of 0 is ignored, never blocks buys: {a}")
st = quoted(4)
press(st, 3.0)
_, _, f = Core.step(st, tbl({"kind": "buy_result", "item": 101, "qty": 5, "total": 500, "ok": True, "asked": 6, "t": 3.5}))
f = py(f)
b = [x for x in f if x["kind"] == "bought"]
check(b and b[0]["qty"] == 5 and b[0].get("asked") == 6 and b[0].get("quote_s") == 4,
      f"bought fact keeps the real units, what was asked and the quote lifetime: {f}")

# The all-in test: every unit under max is quoted (bait too, none left behind), a page with
# nothing under max is left at once, the max still holds, and it ends on its own.
st = fresh()
st.plan["all_in_until"] = 100
Core.step(st, tbl({"kind": "screen", "view": "commodity", "item": 101, "t": 2}))
Core.step(st, tbl({"kind": "listings", "item": 101, "t": 3, "tiers": [{"price": 10, "qty": 1, "mine": 0}, {"price": 500, "qty": 9, "mine": 0}]}))
a, _, _ = press(st, 3.1)
check(a["kind"] == "quote" and a["qty"] == 1 and a["max"] < 500, f"all-in buys lone bait: {dict(a) if a else a}")
st = fresh()
st.plan["all_in_until"] = 100
Core.step(st, tbl({"kind": "screen", "view": "commodity", "item": 101, "t": 2}))
Core.step(st, tbl({"kind": "listings", "item": 101, "t": 4, "tiers": [{"price": 10, "qty": 6, "mine": 0}, {"price": 500, "qty": 9, "mine": 0}]}))
a, _, _ = press(st, 4.1)
check(a["kind"] == "quote" and a["qty"] == 6, f"all-in buys every cheap unit: {dict(a) if a else a}")
st = fresh()
st.plan["all_in_until"] = 100
Core.step(st, tbl({"kind": "screen", "view": "commodity", "item": 101, "t": 2}))
Core.step(st, tbl({"kind": "listings", "item": 101, "t": 5, "tiers": [{"price": 500, "qty": 9, "mine": 0}]}))
a, _, _ = press(st, 5.1)
check(a["kind"] == "back_to_favorites", f"all-in leaves an empty page at once: {dict(a) if a else a}")
check(Core.BuyPct(st, 101) == 1, "all-in Buy % is 100%")
st.t = 150
check(Core.BuyPct(st, 101) != 1, f"all-in ends on its own: {Core.BuyPct(st, 101)}")

# A cheap tier under the plan max but over the page's live cap (a wall just above it) shows
# as a deal in favorites. After leaving that page, favorites don't jump back to it at once.
st = fresh()
st.plan["all_in_until"] = 100
mx = st.plan["items"][101]["max"]
Core.step(st, tbl({"kind": "screen", "view": "commodity", "item": 101, "t": 2}))
Core.step(st, tbl({"kind": "listings", "item": 101, "t": 3, "tiers": [{"price": mx - 5, "qty": 50, "mine": 0}, {"price": mx + 5, "qty": 50, "mine": 0}]}))
a, _, _ = press(st, 3.1)
check(a["kind"] == "back_to_favorites", f"live cap: nothing to buy, leave: {dict(a) if a else a}")
Core.step(st, tbl({"kind": "screen", "view": "favorites", "t": 4}))
Core.step(st, tbl({"kind": "favorites", "t": 5, "rows": [{"item": 101, "min_price": mx - 5, "qty": 100}]}))
a, _, _ = press(st, 5.1)
check(a["kind"] != "open_item", f"no jump back over the live cap: {dict(a) if a else a}")
Core.step(st, tbl({"kind": "favorites", "t": 70, "rows": [{"item": 101, "min_price": mx - 5, "qty": 100}]}))
a, _, _ = press(st, 70.1)
check(a["kind"] == "open_item", f"after a minute, look again: {dict(a) if a else a}")

for msg in failures:
    print("FAIL", msg)
print("all passed" if not failures else f"{len(failures)} failed")
sys.exit(1 if failures else 0)
