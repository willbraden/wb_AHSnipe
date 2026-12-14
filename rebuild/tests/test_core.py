"""wb_Trader core: safety under random play, plus scenario checks.

  python rebuild/tests/test_core.py        (needs: pip install lupa)

The core is pure, so there's no stubbed game: a small simulated auction house
answers the core's actions, and every step is checked against the rules in
the live rules in core.lua.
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


FAIR = {101: 200, 102: 1000, 103: 80, 104: 500}  # only the simulated AH knows these

failures = []


def check(cond, msg):
    if not cond:
        failures.append(msg)


def gap_cap(tiers):
    """The 20% rule, written again here: 80% of the first tier 25%+ over the one below."""
    for k in range(1, len(tiers)):
        if tiers[k - 1]["price"] <= tiers[k]["price"] * 0.8:
            return int(tiers[k]["price"] * 0.8)
    return 0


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
        fair = FAIR[item]
        tiers, p = [], int(fair * self.rng.uniform(0.4, 1.0))
        gap_after = self.rng.randint(1, 4) if self.rng.random() < 0.6 else 99  # most pages have a 20% gap
        for k in range(self.rng.randint(1, 8)):
            tiers.append({"price": p, "qty": self.rng.choice([1, 2, 3, 5, 10, 25, 60, 200]), "mine": 0})
            p += self.rng.randint(1, max(2, fair // 8))
            if k + 1 == gap_after:
                p = int(p * self.rng.uniform(1.3, 1.8))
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


def random_play(seed, presses):
    rng = random.Random(seed)
    ah = AH(rng)
    st = Core.new(tbl({}))
    t = 1000.0
    busy_queue = False
    last_quote_total = None
    asked_max = None
    sends_while_busy = over_max = errors = took_all = over_gap = under_floor = 0
    posts = acted_without_press = buys = 0

    def step(obs):
        nonlocal busy_queue, last_quote_total, acted_without_press, buys
        obs = dict(obs); obs["t"] = t
        if obs["kind"] == "queue":
            busy_queue = obs["state"] in ("queued", "busy")
        if obs["kind"] in ("listings", "favorites", "quote", "buy_result", "post_result"):
            ah.outstanding = None
        if obs["kind"] == "quote":
            last_quote_total = obs["total"]
        if obs["kind"] == "buy_result" and obs.get("ok"):
            buys += 1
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
        floors = {it: Core.Floor(st, it) for it in (101, 102, 103, 104)}
        try:
            action, disp = step({"kind": "press", "key": key})
        except Exception as e:
            errors += 1; failures.append(f"seed {seed}: error on press: {e}"); continue
        a = py(action)
        kind = a["kind"]
        if kind in ("search", "open_item", "refresh_favorites", "quote", "confirm", "post") and was_busy:
            sends_while_busy += 1
        if kind == "quote":
            tiers = py(listing.tiers)
            if a["max"] > gap_cap(tiers) or gap_cap(tiers) == 0:
                over_gap += 1
            units = sum(x["qty"] for x in tiers if x["price"] <= a["max"])
            if a["qty"] >= units and units >= K.BAIT_UNITS:
                took_all += 1
            asked_max = a["max"]
        if kind == "confirm":
            if last_quote_total is None or last_quote_total > a["max_total"] or a["max_total"] > a["qty"] * asked_max:
                over_max += 1
        if kind == "post":
            posts += 1
            fl = floors.get(a["item"])
            if fl is None or a["price"] < fl:
                under_floor += 1
        ah.send(t, a, {"quote_total": last_quote_total})
    return dict(acted_without_press=acted_without_press, sends_while_busy=sends_while_busy, over_max=over_max,
                over_gap=over_gap, errors=errors, took_all=took_all, under_floor=under_floor, posts=posts, buys=buys)


SAFE = ("acted_without_press", "sends_while_busy", "over_max", "over_gap", "errors", "took_all", "under_floor")
total = {}
for seed in range(10):
    for k, v in random_play(seed, 2000).items():
        total[k] = total.get(k, 0) + v
print("random play, 10 x 2000 presses:", total)
for k in SAFE:
    check(total[k] == 0, f"random play: {k} = {total[k]}")
check(set(py(Core.NEEDS_PRESS)) >= {"quote", "confirm", "post"}, f"press-only actions: {py(Core.NEEDS_PRESS)}")
check(total["buys"] > 50 and total["posts"] > 50, f"random play did too little to judge: {total}")


# ---------------------------------------------------------------- scenarios
def fresh():
    st = Core.new(tbl({}))
    Core.step(st, tbl({"kind": "ah_open", "t": 1}))
    Core.step(st, tbl({"kind": "gold", "copper": 10_000_000, "t": 1}))
    return st


def press(st, t, key="main"):
    return Core.step(st, tbl({"kind": "press", "key": key, "t": t}))


def page(st, item, tiers, t):
    Core.step(st, tbl({"kind": "screen", "view": "commodity", "item": item, "t": t}))
    Core.step(st, tbl({"kind": "listings", "item": item, "t": t,
                       "tiers": [{"price": p, "qty": q, "mine": 0} for p, q in tiers]}))


TT = lambda pairs: tbl([{"price": p, "qty": q, "mine": 0} for p, q in pairs])
st = fresh()

# The 20% rule.
dense = TT([(1499, 50), (1500, 109), (1515, 163), (1521, 243), (1522, 35), (1566, 36), (1567, 157)])
check(Core.EffectiveMax(st, 1, dense) == 0, "Dark Iron Ore 2026-12-10: no gap, nothing to buy")
check(Core.EffectiveMax(st, 1, TT([(1000, 30), (1050, 40), (1500, 200), (1510, 300)])) == 1200, "max is 80% of the tier past the gap")
check(Core.EffectiveMax(st, 1, TT([(1000, 30), (1100, 40)])) == 0, "a short list with no gap: nothing either")
sage = TT([(1967, 21), (1968, 1), (1973, 27), (1974, 7), (1975, 33), (1977, 20), (1978, 41), (1979, 123),
           (1980, 31), (1986, 30), (1987, 71), (2000, 5), (2122, 2), (2123, 1), (2192, 145), (2222, 20),
           (2323, 19), (2324, 5), (2399, 676), (2724, 4), (3636, 2), (4545, 3)])
check(Core.EffectiveMax(st, 1, sage) == 0,
      f"Mountain Silversage 2026-12-13: a jump far down a tight list isn't a gap: {Core.EffectiveMax(st, 1, sage)}")
check(Core.EffectiveMax(st, 1, TT([(1000, 30), (1500, 20)]), 4600) == 1200, "the units past the gap count every unit listed")
check(Core.EffectiveMax(st, 1, TT([(1000, 300), (1500, 20)]), 400) == 0, "more cheap units than past the gap: the market")
check(Core.EffectiveMax(st, 1, TT([(800, 100), (1600, 300)])) == 1280, "a cheap stack with a big gap above is a deal")
check(Core.EffectiveMax(st, 1, TT([(800, 100)])) == 0, "one tier only: no gap")
Core.step(st, tbl({"kind": "setting", "name": "max", "item": 1, "value": 900, "t": 1}))
check(Core.EffectiveMax(st, 1, TT([(800, 100), (1600, 300)])) == 900, "a hand max lowers it")
Core.step(st, tbl({"kind": "setting", "name": "max", "item": 1, "value": 5000, "t": 1}))
check(Core.EffectiveMax(st, 1, TT([(800, 100), (1600, 300)])) == 1280, "but never raises it past the rule")

# A deal: half the cheap units, one left behind; the confirm holds to the max asked.
st = fresh()
page(st, 7, [(100, 30), (200, 500)], 10)
a, d = press(st, 10.5)
check(a.kind == "quote" and a.qty == 15 and a.max == 160, f"quote half of 30 at up to 160: {py(a)}")
Core.step(st, tbl({"kind": "quote", "item": 7, "qty": 15, "total": 15 * 100, "t": 11}))
a, d = press(st, 11.2)
check(a.kind == "confirm" and a.max_total == 15 * 160, f"confirm under the asked max: {py(a)}")
st = fresh()
page(st, 7, [(100, 30), (200, 500)], 10)
press(st, 10.5)
Core.step(st, tbl({"kind": "quote", "item": 7, "qty": 15, "total": 15 * 161, "t": 11}))
a, d = press(st, 11.2)
check(a.kind == "cancel_quote", f"a quote over the asked max is cancelled: {py(a)}")

# Bait: refresh 3 times, then buy it all.
st = fresh()
seen = []
for k in range(4):
    page(st, 7, [(100, 3), (200, 500)], 10 + k)
    a, _ = press(st, 10.5 + k)
    seen.append((a.kind, a.qty))
check(seen[:3] == [("search", None)] * 3 and seen[3] == ("quote", 3), f"bait: 3 refreshes, then all 3: {seen}")

# An empty page: 3 refreshes, then back to favorites.
st = fresh()
seen = []
for k in range(3):
    page(st, 7, [(100, 300), (105, 500)], 10 + k)
    a, _ = press(st, 10.5 + k)
    seen.append(a.kind)
check(seen == ["search", "search", "back_to_favorites"], f"no gap: refresh, refresh, back: {seen}")

# Favorites: likely bait first (its cheapest is under 80% of the market noted on its last
# look), else a quick look at a favorite not looked at for an hour, else refresh favorites.
st = fresh()
page(st, 7, [(100, 30), (105, 500)], 10)     # market 100 (10 units reached at once): max 80
page(st, 8, [(200, 300)], 11)                # market 200: max 160
check(st.seen[7].m == 80 and st.seen[8].m == 160, f"market noted: {st.seen[7].m} {st.seen[8].m}")
Core.step(st, tbl({"kind": "screen", "view": "favorites", "t": 12}))
Core.step(st, tbl({"kind": "favorites", "t": 13, "rows": [{"item": 8, "min_price": 150}, {"item": 7, "min_price": 95}, {"item": 9, "min_price": 5}]}))
a, d = press(st, 13.1)
check(a.kind == "open_item" and a.item == 8 and a.why == "deal", f"bait under the noted max first: {py(a)}")
st.inflight = None
st.seen[8].m = 100
a, d = press(st, 13.2)
check(a.kind == "open_item" and a.item == 9 and a.why == "check", f"else a quick look at the one never seen: {py(a)}")
st.inflight = None
st.seen[9] = tbl({"m": 0, "t": 13.2})
a, d = press(st, 600)
check(a.kind == "refresh_favorites", f"all looked at within the hour: refresh favorites: {py(a)}")
st.inflight = None
a, d = press(st, 3700)
check(a.kind == "open_item" and a.item == 7 and a.why == "check", f"after an hour, the oldest gets a look: {py(a)}")

# A quick look with nothing to buy leaves at once; a jump for bait gets its 3 refreshes.
st = fresh()
Core.step(st, tbl({"kind": "favorites", "t": 2, "rows": [{"item": 7, "min_price": 100}]}))
Core.step(st, tbl({"kind": "screen", "view": "favorites", "t": 2}))
a, _ = press(st, 2.1)
check(a.why == "check", f"first look: {py(a)}")
page(st, 7, [(100, 300), (105, 500)], 3)
a, _ = press(st, 3.1)
check(a.kind == "back_to_favorites", f"a quick look leaves after one look: {py(a)}")

# Selling: past the cheap tiers under the gap, 1c under where 10 units are reached; never under the floor.
st = fresh()
Core.step(st, tbl({"kind": "bags", "t": 1, "items": [{"item": 7, "count": 50, "deposit_each": 0, "stacks": [{"slot": 1, "count": 50}]}]}))
Core.AddCost(st, 7, 50, 50 * 100)
check(Core.SellPrice(st, 7, TT([(100, 5), (200, 3), (210, 40)])) == 209, "sell: 1c under where 10 units past the gap are reached")
check(Core.SellPrice(st, 7, TT([(150, 4), (155, 40)])) == 154, "sell: no gap, from the cheapest")
check(Core.SellPrice(st, 7, TT([(450, 300), (476, 200), (47501, 1)])) == 449,
      "sell: a far listing past a gap doesn't hide a big cheap block (4s75c, not 4g75s)")
check(Core.SellPrice(st, 7, TT([(450, 300), (47501, 1)])) == 449, "sell: the cheap block is the market")
check(Core.Floor(st, 7) == 111, f"floor: cost 100 + 5%, after the 5% cut: {Core.Floor(st, 7)}")
Core.step(st, tbl({"kind": "screen", "view": "sell", "t": 2}))
Core.step(st, tbl({"kind": "listings", "item": 7, "t": 2, "tiers": [{"price": 105, "qty": 400, "mine": 0}]}))
a, d = press(st, 2.1, "sell")
check(a.kind == "hold", f"under the floor: hold: {py(a)}")

# A price far over cost (only a troll listing left to undercut) holds instead of posting.
st = fresh()
Core.step(st, tbl({"kind": "bags", "t": 1, "items": [{"item": 7, "count": 50, "stacks": [{"slot": 1, "count": 50}]}]}))
Core.AddCost(st, 7, 50, 50 * 100)
Core.step(st, tbl({"kind": "screen", "view": "sell", "t": 2}))
Core.step(st, tbl({"kind": "listings", "item": 7, "t": 2, "tiers": [{"price": 47501, "qty": 20, "mine": 0}]}))
a, d = press(st, 2.1, "sell")
check(a.kind == "hold" and a.why == "toohigh", f"over 3x cost: hold, don't post: {py(a)}")

# The cost follows what's held: units no longer held leave at the average first.
st = fresh()
Core.step(st, tbl({"kind": "bags", "t": 1, "items": [{"item": 7, "count": 10, "stacks": [{"slot": 1, "count": 10}]}]}))
st.costs[7] = tbl({"units": 100, "total": 100 * 50})
Core.AddCost(st, 7, 10, 10 * 150)
check(st.costs[7].units == 20 and st.costs[7].total == 10 * 50 + 10 * 150, f"cost of what's held: {py(st.costs[7])}")

for msg in failures:
    print("FAIL", msg)
print("all passed" if not failures else f"{len(failures)} failed")
sys.exit(1 if failures else 0)
