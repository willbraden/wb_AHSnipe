"""Shell tests: the real addon files (toc order) against a stubbed WoW API with a
simulated auction house (wow_stub.lua). Checks the flows end to end and the rules
at the edge: no quote, confirm or post without a key press; nothing sent while a
message is queued, the AH isn't ready, or a buy or post is in flight; no confirm
over max; facts saved; a reload picks up where it left off."""
import os
import re
import sys

import lupa

HERE = os.path.dirname(os.path.abspath(__file__))
ADDON = os.path.join(HERE, "..", "wb_Trader")
failures = []


def check(cond, msg):
    if not cond:
        failures.append(msg)
        print("FAIL", msg)


def toc_files():
    with open(os.path.join(ADDON, "wb_Trader.toc")) as fh:
        return [ln.strip() for ln in fh if ln.strip() and not ln.startswith("#")]


PLAN = r'''
wb_TraderPlan = {
  plan_id = "test", built = WALL + NOW - 3600, stale_after_hours = 48, default_buy_pct = 0.5,
  basis = { synced = {}, costs = { [301] = { units = 40, total = 40 * 100 } }, mail_seen = {} },
  suggest = { star = { { item = 303, why = "made 1g" } }, unstar = {} },
  items = {
    [301] = { fair = 200, max = 150, ceiling = 160, min_qty = 3, buy_pct = 0.66, hold_limit = 400,
              market_per_day = 9000, sell_hours = 3, floor_margin = 0.05, enabled = true },
    [302] = { fair = 500, max = 400, min_qty = 3, buy_pct = 0.5, hold_limit = 400, enabled = true },
    [303] = { fair = 50, max = 40, enabled = false },
  },
  loop = { status = "e1 running, 41 tries", status_at = WALL + NOW - 7200,
    exp = { id = "e1", name = "Smaller quotes", setting = "buy_pct", items = { 302 }, leader = "66%",
      arms = { { name = "35%", value = 0.35, weight = 0.4 }, { name = "66%", value = 0.66, weight = 0.6 } } } },
}
'''


def new_game(seed=1, saved=None):
    L = lupa.LuaRuntime(unpack_returned_tuples=True)
    with open(os.path.join(HERE, "wow_stub.lua")) as fh:
        L.execute(fh.read())
    L.execute(f"math.randomseed({seed}); SIM.rng = math.random")
    L.execute('SIM.names = { [301] = "Thick Leather", [302] = "Runecloth", [303] = "Wool Cloth" }')
    L.execute('SIM.favorites = { 301, 302, 303 }')
    L.execute('SIM.books = { [301] = { {price=120,qty=30}, {price=190,qty=200} },'
              ' [302] = { {price=450,qty=100} }, [303] = { {price=10,qty=100} } }')
    if saved:
        saved(L)
    ns = L.table()
    for name in toc_files():
        with open(os.path.join(ADDON, name)) as fh:
            src = fh.read()
        if name == "Plan.lua":
            src = PLAN
        L.execute(src, "wb_Trader", ns)
    L.globals().FIRE("ADDON_LOADED", "wb_Trader")
    return L, ns


def facts(L):
    rows = L.globals().wb_TraderFacts.rows
    return [rows[i] for i in range(1, len(rows) + 1)]


def calls(L, name=None):
    c = L.globals().SIM.calls
    out = [c[i] for i in range(1, len(c) + 1)]
    return [x for x in out if name is None or x.name == name]


# ---------------------------------------------------------------- 1. a buy, step by step
L, ns = new_game()
G = L.globals()
S = G.wb_Trader_State
check(S.st.machine == "pc" and S.st.costs[301].units == 40, "login: machine and basis from the plan")
G.OPEN_AH()
check(G.wb_TraderWindow and G.wb_TraderWindow.IsShown(G.wb_TraderWindow), "window opens with the AH")
check(S.st.view == "favorites", f"a fresh AH counts as the favorites list: {S.st.view}")
G.PRESS("main"); G.PUMP(1)
check(len(calls(L, "FavoritesSearch")) == 1 and len(S.st.favorites) == 3, "press 1 loads favorites")
G.PRESS("main"); G.PUMP(1)
sel = calls(L, "SelectBrowseResult")
# 301: max 150, cheapest 120 (20% under); 302: max 400, cheapest 450 (over); 303 is off.
check(len(sel) == 1 and sel[0].args[1] == 301, f"press 2 jumps to 301: {[c.args[1] for c in sel]}")
check(S.st.view == "commodity" and S.st.item == 301 and S.st.listings[301], "landed on 301 with listings")
_seen = [f for f in G.wb_TraderFacts.rows.values() if f.kind == "seen" and f.item == 301]
_book = sum(t.qty for t in L.eval("SIM.books[301]").values())
check(_seen and _seen[-1].total == _book, f"seen carries every unit listed: {[f.total for f in _seen]} vs {_book}")
_listed = [f for f in G.wb_TraderFacts.rows.values() if f.kind == "listed"]
check(_listed and len(_listed[0].rows) >= 2, "favorites load writes a listed fact")
win = G.wb_TraderWindow
check(win.cardDone and win.cardDone._shown and not win.card._shown and win.ribbonDone._shown
      and not win.cardSelected._shown, "a Buy wears the completed card with its blue ribbon")
check(win.state._text == "Buy" and "30 under max" in win.detail._text, f"band says Buy: {win.state._text} / {win.detail._text}")
check(win.item._text == "Thick Leather" and win.max._text, f"item and max shown: {win.item._text} {win.max._text}")
_plain = lambda f: re.sub(r"\|c[0-9a-f]{8}|\|r", "", f._text or "")
check(_plain(win.loopLine) == "Loop  e1 running, 41 tries, 2h ago" and win.loopLine._shown,
      f"details: loop status: {_plain(win.loopLine)}")
check(_plain(win.testLine) == "Test  Smaller quotes: 66% leads", f"details: experiment: {_plain(win.testLine)}")
check(not win.nowLine._shown, "details: no arm line on an item outside the experiment")
win.detailsBtn._scripts.OnClick(win.detailsBtn)
check(not win.loopLine._shown and not win.testLine._shown and "[+]" in win.detailsHead._text, "details fold")
win.detailsBtn._scripts.OnClick(win.detailsBtn)
check(win.loopLine._shown, "details unfold")
G.PRESS("main"); G.PUMP(1)
q = calls(L, "StartCommoditiesPurchase")
check(len(q) == 1 and q[0].args[2] == 19, f"quote 66% of 30 cheap units = 19: {q and q[0].args[2]}")
G.PRESS("main"); G.PUMP(1)
c = calls(L, "ConfirmCommoditiesPurchase")
check(len(c) == 1 and c[0].args[3] == 19 * 120, f"confirm at the quoted total: {c and c[0].args[3]}")
kinds = [f.kind for f in facts(L)]
check("attempt" in kinds and "bought" in kinds and "seen" in kinds and "favorites" in kinds, f"facts: {kinds}")
check(any("Bought" in str(m) and "Thick Leather" in str(m) for m in G.CHAT.values()), "Bought line in chat")
check(any("Bought" in str(m) and "SilverIcon" in str(m) for m in G.CHAT.values()), "chat money uses coin icons")
check("CopperIcon" in G.wb_TraderWindow.max._text or "SilverIcon" in G.wb_TraderWindow.max._text, "window max uses coin icons")
check(S.st.bags[301].count == 19, f"bags rescanned after the buy: {S.st.bags[301] and S.st.bags[301].count}")
check(G.wb_TraderNames[301] == "Thick Leather", "names saved")
plain = re.sub(r"\|c[0-9a-f]{8}|\|r", "", G.wb_TraderWindow.session._text)
stats = re.sub(r"\|c[0-9a-f]{8}|\|r", "", G.wb_TraderWindow.stats._text)
check(plain.startswith("Session") and stats == "won 1 of 1   19 units", f"session lines: {plain} / {stats}")
check(win.framed and win.TitleContainer.TitleText._text == "wb_Trader", "standard frame, title in its title bar")
L.execute("wb_Trader_State.st.costs[999] = { units = 5, total = 500 }; wb_Trader_Render()")  # bought by hand
# Stock counts what's really there once your auctions are known: bags + still listed
# (a sold auction whose mail is unread doesn't count). The check goes out once per visit,
# and nothing else is sent until it's answered.
item0 = next(iter(k for k in G.wb_Trader_State.st.flips.keys()))
L.execute(f"SIM.owned = {{ {{ itemKey = {{ itemID = {item0} }}, quantity = 5, status = 0 }}, {{ itemKey = {{ itemID = {item0} }}, quantity = 7, status = 1 }} }}")
n0 = L.eval("#SIM.calls")
L.execute('FIRE("AUCTION_HOUSE_CLOSED")'); G.OPEN_AH()
for i in range(3):
    G.PRESS("main"); G.PUMP(0.2)
G.PUMP(1)
sent = [L.eval(f"SIM.calls[{k}]") for k in range(n0 + 1, L.eval("#SIM.calls") + 1)]
names = [c.name for c in sent]
q = [c for c in sent if c.name == "QueryOwnedAuctions"]
after = [c for c in sent if q and c.at > q[0].at]
check(len(q) == 1 and all(c.at >= G.SIM.owned_answered for c in after), f"one auction check, nothing sent over it: {names}")
bags = G.wb_Trader_State.st.bags[item0]
want = (bags.count if bags else 0) + 5
check(G.wb_Trader_State.st.owned[item0] == 5, "listed units counted, sold ones not")
L.execute("wb_Trader_Render()")
rows = win.stockRows
check(win.stockBtn._shown and "Bought, not sold (1)" in win.stockHead._text and rows[1].name._shown
      and int(rows[1].qty._text) == want and "|T" in rows[1].avg._text,
      f"stock list: {win.stockHead._text} | {rows[1].name._shown} {rows[1].qty._text} {rows[1].avg._text}")
check(not win.PortraitContainer._shown, "frame's round portrait hidden")
L.execute(f"local st = wb_Trader_State.st; st.bags[{item0}] = nil; st.owned = {{}}; wb_Trader_Render()")  # all sold
check(not (win.stockBtn._shown and rows[1].name._shown), "sold out: gone from the list")

# The cover: a spreadsheet over the game, with the session as a budget ledger.
L.execute('CVARS = { Sound_EnableAllSound = "1", gxMaximize = "0" }; GetCVar = function(k) return CVARS[k] end; SetCVar = function(k, v) CVARS[k] = v end; APPLIED = 0; UpdateWindow = function() APPLIED = APPLIED + 1 end')
G.wb_Trader_Cover(True)
cov = G.wb_TraderCover
led = G.wb_Trader_CoverLedger
nled = L.eval("#wb_Trader_CoverLedger")
check(cov._shown and G.CVARS.Sound_EnableAllSound == "0", "cover up, sound off")
check(G.CVARS.gxMaximize == "1" and G.APPLIED == 1, "cover up, fullscreen")
check(nled >= 1 and led[1].note == "Purchase" and led[1].total and led[1].qty > 0, f"ledger has the buy: {dict(led[1]) if nled else None}")
check(cov.cells[1][1]._text == "Line item" and cov.cells[2][6]._text != "", f"budget rows drawn: {cov.cells[2][6]._text}")
G.PRESS("main"); G.PUMP(1)
check(cov._shown, "the trade key works with the cover up")
G.wb_Trader_Cover()
check(not cov._shown and G.CVARS.Sound_EnableAllSound == "1", "cover down, sound back")
check(G.CVARS.gxMaximize == "0" and G.APPLIED == 2, "cover down, windowed again")

# A client without the frame template falls back to the plain box, and still works.
L, ns = new_game(saved=lambda L: L.execute("TEMPLATES = {}"))
G = L.globals()
G.OPEN_AH(); G.PRESS("main"); G.PUMP(1); G.PRESS("main"); G.PUMP(1)
win = G.wb_TraderWindow
check(not win.framed and win.title._text == "wb_Trader" and win.state._text == "Buy", "no template: plain window still works")

# ---------------------------------------------------------------- 2. confirm checked at the edge
L, ns = new_game(2)
G = L.globals()
S = G.wb_Trader_State
G.OPEN_AH()
for _ in range(2):
    G.PRESS("main"); G.PUMP(1)
G.SIM.move_quote = 100000  # the server quotes far above max
G.PRESS("main"); G.PUMP(1)
check(calls(L, "StartCommoditiesPurchase"), "quoted")
G.PRESS("main"); G.PUMP(1)
check(not calls(L, "ConfirmCommoditiesPurchase"), "no confirm over max")
check(calls(L, "CancelCommoditiesPurchase"), "the quote is cancelled")

# ---------------------------------------------------------------- 3. queued: nothing goes out
L, ns = new_game(3)
G = L.globals()
S = G.wb_Trader_State
G.OPEN_AH()
G.SIM.queued = True
G.FIRE("AUCTION_HOUSE_THROTTLED_MESSAGE_QUEUED")
n0 = len(calls(L))
for _ in range(5):
    G.PRESS("main"); G.PUMP(0.1)
check(len(calls(L)) == n0, "no sends while a message is queued")
G.SIM.queued = False
G.FIRE("AUCTION_HOUSE_THROTTLED_MESSAGE_SENT")
G.SIM.ready = False
G.PUMP(0.5)
for _ in range(5):
    G.PRESS("main"); G.PUMP(0.1)
check(len(calls(L)) == n0, "no sends while the AH isn't ready")
G.SIM.ready = True
G.PUMP(0.5)
G.PRESS("main"); G.PUMP(1)
check(len(calls(L)) > n0, "sends again once ready")

# ---------------------------------------------------------------- 4. selling
L, ns = new_game(4)
G = L.globals()
S = G.wb_Trader_State
L.execute("GIVE(301, 250)")
G.OPEN_AH()
G.OPEN_SELL_TAB()
check(S.st.view == "sell", f"sell tab seen: {S.st.view}")
G.PRESS("main"); G.PUMP(1)
check(calls(L, "SendSearchQuery"), "first sell press searches")
posts = []
for _ in range(6):
    G.PRESS("main"); G.PUMP(1)
posts = calls(L, "PostCommodity")
check(len(posts) == 1 and posts[0].args[2] == 250, f"one post of all 250 (two stacks): {[p.args[2] for p in posts]}")
check(all(p.args[3] == 189 for p in posts),
      f"skips the 120 deal (sniped soon), 1c under the 190 wall: {[p.args[3] for p in posts]}")
check(sum(p.args[2] for p in posts) == 250 and all(p.args[6] == 1 for p in posts), "every unit, 12h")
check(all(p.pressing for p in posts), "posts only on a press")
pf = [f for f in facts(L) if f.kind == "posted"]
check(len(pf) == 1 and pf[0].deposit == 750, f"posted fact with deposit: {[(f.qty, f.deposit) for f in pf]}")
check(any("Posted" in str(m) for m in G.CHAT.values()), "Posted line in chat")
check(any("Posted" in str(m) and "Icon" in str(m) for m in G.CHAT.values()), "Posted price in coin icons")

# ---------------------------------------------------------------- 5. floor holds
L, ns = new_game(5)
G = L.globals()
S = G.wb_Trader_State
L.execute("GIVE(301, 10); SIM.books[301] = { {price=90,qty=500} }")
G.OPEN_AH()
G.PRESS("sell"); G.PUMP(1)
G.PRESS("sell"); G.PUMP(1)
check(not calls(L, "PostCommodity"), "never posts under the floor (cost 100)")
check(S.st.selling.done[301] == "held", f"held for this visit: {S.st.selling.done[301]}")

# ---------------------------------------------------------------- 6. mail
L, ns = new_game(6)
G = L.globals()
S = G.wb_Trader_State
L.execute('SIM.inbox = { { kind = "seller", name = "Thick Leather", qty = 20, bid = 4000, deposit = 60,'
          ' consignment = 200, days = 29.5 }, { kind = "expired", name = "Thick Leather", item = 301, qty = 5, days = 29 } }')
G.FIRE("MAIL_SHOW")
G.FIRE("MAIL_INBOX_UPDATE")
sold = [f for f in facts(L) if f.kind == "sold"]
exp = [f for f in facts(L) if f.kind == "expired"]
check(len(sold) == 1 and len(exp) == 1, f"each mail once: {len(sold)} sold, {len(exp)} expired")
check(sold and re.match(r"^mail:Thick Leather\|20\|4000\|\d+$", sold[0].mail_id),
      f"mail key: {sold and sold[0].mail_id}")
check(sold and sold[0].item == 301 and sold[0].cut == 200 and sold[0].deposit_back == 60, "sale fields")
check(S.st.costs[301].units == 20, f"the sale leaves the cost basis: {S.st.costs[301].units}")

# ---------------------------------------------------------------- 7. hand max and a reload
L, ns = new_game(7)
G = L.globals()
S = G.wb_Trader_State
G.OPEN_AH()
G.wb_Trader_SetMax(302, 470)
emax = ns.Core.EffectiveMax(S.st, 302, None)
emax = emax[0] if isinstance(emax, tuple) else emax
check(emax == 470, f"hand max over the plan's max, no ceiling: {emax}")
G.wb_Trader_SetMax(301, 999)
emax = ns.Core.EffectiveMax(S.st, 301, None)
emax = emax[0] if isinstance(emax, tuple) else emax
check(emax == 160, f"hand max capped by the ceiling: {emax}")
saved_rows = facts(L)
counter = S.st.counter


def keep_saves(L2):
    t = L2.table()
    t.machine = "pc"
    t.counters = L2.table_from({"pc": counter})
    t.rows = L2.table_from([{k: v for k, v in r.items()} for r in saved_rows])
    L2.globals().wb_TraderFacts = t


L2, ns2 = new_game(7, keep_saves)
S2 = L2.globals().wb_Trader_State
emax = ns2.Core.EffectiveMax(S2.st, 302, None)
emax = emax[0] if isinstance(emax, tuple) else emax
check(emax == 470 and S2.st.counter == counter, f"after a reload: hand max {emax}, counter {S2.st.counter}")

# ---------------------------------------------------------------- 7b. busy right after a buy: no stall
# Right after a purchase the AH is briefly busy. A press then must not leave the core
# waiting for a refresh the edge check held back: the next refresh goes out once it's free.
L, ns = new_game(9)
G = L.globals()
S = G.wb_Trader_State
G.SIM.busy_after_buy = 0.5
G.SIM.no_tick = True  # no ticks: the press itself must see that the AH is busy
G.OPEN_AH()
results, gaps = 0, []
for _ in range(120):
    n_before = len([f for f in facts(L) if f.kind in ("bought", "lost")])
    G.PRESS("main"); G.PUMP(0.15)
    if len([f for f in facts(L) if f.kind in ("bought", "lost")]) > n_before:
        t0 = G.NOW
        for _ in range(40):
            G.PRESS("main"); G.PUMP(0.15)
            later = [c for c in calls(L) if c.name in ("Refresh", "SendSearchQuery") and c.at > t0]
            if later:
                gaps.append(later[0].at - t0)
                break
        else:
            gaps.append(99)
        results += 1
        if results >= 3:
            break
check(results >= 2, f"buy results to judge: {results}")
check(gaps and max(gaps) < 1.5, f"refresh soon after each buy result, not after a 5 s stall: {gaps}")

# ---------------------------------------------------------------- 7c. refresh button off after a lost buy
# The game keeps its refresh button off for a moment after a failed buy. The AH itself is
# ready, so the next press searches directly instead of waiting for the button.
L, ns = new_game(11)
G = L.globals()
S = G.wb_Trader_State
G.SIM.fail_confirm = True
G.SIM.button_off_after_fail = 0.4
G.OPEN_AH()
for _ in range(60):
    G.PRESS("main"); G.PUMP(0.15)
wall = L.eval("WALL")
losses = [f.t - wall for f in facts(L) if f.kind == "lost" and f.reason == "beaten"]
searches = [c.at for c in calls(L) if c.name in ("Refresh", "SendSearchQuery")]
gaps = [round(min([t for t in searches if t >= lt - 1e-6] or [99]) - lt, 2) for lt in losses]
check(len(gaps) >= 3 and max(gaps) < 0.35, f"after a lost buy the next press refreshes at once: {gaps}")

# ---------------------------------------------------------------- 8. random play
totals = dict(press_only=0, busy_sends=0, over_max=0, errors=0, buys=0, posts=0)
for seed in range(8):
    L, ns = new_game(100 + seed)
    G = L.globals()
    S = G.wb_Trader_State
    G.SIM.queue_chance = 0.25
    G.SIM.win_chance = 0.6
    L.execute("GIVE(301, 120)")
    G.OPEN_AH()
    rnd = L.eval("math.random")
    for n in range(1500):
        r = rnd()
        if r < 0.03:
            G.OPEN_SELL_TAB()
        elif r < 0.06:
            G.AuctionHouseFrame.SetDisplayMode(G.AuctionHouseFrame, 1)
        elif r < 0.07:
            L.execute("SIM.books[301][1] = {price=100+math.random(60), qty=math.random(40)}")
        elif r < 0.08:
            L.execute("table.insert(SIM.books[302], 1, {price=300+math.random(150), qty=math.random(30)})"
                      "; table.sort(SIM.books[302], function(a,b) return a.price < b.price end)")
        elif r < 0.09:
            G.SIM.ready = not G.SIM.ready
        if n % 400 == 399:
            G.CLOSE_AH(); G.PUMP(1); G.OPEN_AH()
        G.PRESS("sell" if rnd() < 0.2 else "main")
        G.PUMP(rnd() * 0.8)
    for x in calls(L):
        if x.name in ("StartCommoditiesPurchase", "ConfirmCommoditiesPurchase", "PostCommodity") and not x.pressing:
            totals["press_only"] += 1
        if x.name != "CancelCommoditiesPurchase" and (x.queued or not x.ready or x.confirm_pending or x.post_pending):
            totals["busy_sends"] += 1
        if x.name == "ConfirmCommoditiesPurchase":
            item, qty, total = x.args[1], x.args[2], x.args[3]
            limit = {301: 160, 302: 400}.get(item, 0)
            if total is None or total > qty * limit:
                totals["over_max"] += 1
    totals["errors"] += S.errors + sum(1 for m in G.CHAT.values() if "Window error" in str(m))
    totals["buys"] += len([f for f in facts(L) if f.kind == "bought"])
    totals["posts"] += len(calls(L, "PostCommodity"))
print("shell random play, 8 x 1500 presses:", totals)
for k in ("press_only", "busy_sends", "over_max", "errors"):
    check(totals[k] == 0, f"random play: {k} = {totals[k]}")
check(totals["buys"] > 20 and totals["posts"] > 5, f"random play did enough to judge: {totals}")

# ---------------------------------------------------------------- 8. mail with a stack count in the name
L, ns = new_game(8)
G = L.globals()
L.execute('SIM.inbox = { { kind = "expired", name = "Runecloth (44)", qty = 44, days = 29 },'
          ' { kind = "seller", name = "Wool Cloth", qty = 5, bid = 500, deposit = 10, consignment = 25, days = 29.5 } }')
G.FIRE("MAIL_SHOW")
G.FIRE("MAIL_INBOX_UPDATE")
exp = [f for f in facts(L) if f.kind == "expired"]
sold = [f for f in facts(L) if f.kind == "sold"]
check(exp and exp[0].item == 302 and exp[0].mail_id.startswith("mailx:Runecloth (44)|"),
      f"expired mail with a count gets its id, key unchanged: {exp and (exp[0].item, exp[0].mail_id)}")
check(sold and sold[0].item == 303, f"sold mail id from its name: {sold and sold[0].item}")

# ---------------------------------------------------------------- 9. expired mail with no count from the item
L, ns = new_game(9)
G = L.globals()
L.execute('SIM.inbox = { { kind = "expired", name = "Runecloth (44)", qty = 44, no_count = true, days = 29 },'
          ' { kind = "expired", name = "Thick Leather", qty = 5, no_count = true, days = 28 },'
          ' { kind = "expired", name = "Silk Cloth (29)", qty = 20, days = 27 } }')
G.FIRE("MAIL_SHOW")
G.FIRE("MAIL_INBOX_UPDATE")
exp = {f.mail_id.split("|")[0]: f for f in facts(L) if f.kind == "expired"}
rc, tl, sc = exp.get("mailx:Runecloth (44)"), exp.get("mailx:Thick Leather"), exp.get("mailx:Silk Cloth (29)")
check(rc and rc.qty == 44 and rc.mail_id.startswith("mailx:Runecloth (44)|0|"),
      f"no count: qty from the subject, mail_id keeps 0: {rc and (rc.qty, rc.mail_id)}")
check(tl and tl.qty == 1 and tl.mail_id.startswith("mailx:Thick Leather|0|"),
      f"no count and none in the subject: qty 1: {tl and (tl.qty, tl.mail_id)}")
check(sc and sc.qty == 20 and sc.mail_id.startswith("mailx:Silk Cloth (29)|20|"),
      f"a count from the item wins over the subject: {sc and (sc.qty, sc.mail_id)}")

# ---------------------------------------------------------------- 10. the server's quote lifetime
def to_quote(seed, setup=""):
    L, ns = new_game(seed)
    G = L.globals()
    L.execute("SIM.win_chance = 1 " + setup)
    G.OPEN_AH()
    for _ in range(3):
        G.PRESS("main"); G.PUMP(1)
    return L, G, G.wb_Trader_State

L, G, S = to_quote(10, "SIM.quote_secs = 5")
check(calls(L, "StartCommoditiesPurchase") and S.st.quote and S.st.quote.left, "quote carries the server's lifetime")
L.execute("SIM.quote.at = NOW - 10")  # the server dropped it early; the core still thinks it's good
G.PRESS("main"); G.PUMP(1)
check(not calls(L, "ConfirmCommoditiesPurchase"), "edge: no confirm on a quote the server no longer holds")
check(calls(L, "CancelCommoditiesPurchase"), "edge: that quote is cancelled")
lost = [f for f in facts(L) if f.kind == "lost"]
check(lost and lost[-1].reason == "expired", f"edge: counted as expired: {[f.reason for f in lost]}")

L, G, S = to_quote(11, "SIM.quote_secs = 0")
G.PRESS("main"); G.PUMP(1)
check(calls(L, "ConfirmCommoditiesPurchase"), "a client that always says 0 never blocks a buy")

L, G, S = to_quote(12)
G.PRESS("main"); G.PUMP(1)
check(calls(L, "ConfirmCommoditiesPurchase"), "no quote lifetime API: buys as before")

# ---------------------------------------------------------------- 11. COMMODITY_PURCHASED
L, G, S = to_quote(13, "SIM.purchased = true; SIM.no_succeeded = true")
G.PRESS("main"); G.PUMP(1)
b = [f for f in facts(L) if f.kind == "bought"]
check(len(b) == 1 and b[0].qty == 19 and not [f for f in facts(L) if f.kind == "lost"],
      f"COMMODITY_PURCHASED alone counts the buy: {[(f.kind, f.qty) for f in facts(L) if f.kind in ('bought', 'lost')]}")
G.PUMP(12)
check(not [f for f in facts(L) if f.kind == "lost"], "and no 'no answer' loss 10 s later")

L, G, S = to_quote(14, "SIM.purchased = true")
G.PRESS("main"); G.PUMP(1)
b = [f for f in facts(L) if f.kind == "bought"]
check(len(b) == 1, f"both events: one buy, not two: {len(b)}")

L, G, S = to_quote(15, "SIM.purchased = 10")
G.PRESS("main"); G.PUMP(1)
b = [f for f in facts(L) if f.kind == "bought"]
check(b and b[0].qty == 10 and b[0].asked == 19 and b[0].total == round(19 * 120 * 10 / 19),
      f"a short fill counts what arrived: {b and (b[0].qty, b[0].asked, b[0].total)}")

# ---------------------------------------------------------------- 12. a post the client wants a second OK for
L, ns = new_game(16)
G = L.globals()
S = G.wb_Trader_State
L.execute("GIVE(301, 250); SIM.post_needs_confirm = true")
G.OPEN_AH()
G.OPEN_SELL_TAB()
for _ in range(3):
    G.PRESS("main"); G.PUMP(1)
check(calls(L, "PostCommodity") and calls(L, "CancelSell"), "post that needs a second OK: let go at once")
check(S.pendingPost is None, "nothing left waiting for an answer")
check(not [f for f in facts(L) if f.kind == "posted"], "and not logged as posted")

# ---------------------------------------------------------------- 13. full-market scan
L, ns = new_game(17)
G = L.globals()
S = G.wb_Trader_State
G.SlashCmdList.WBTRADER("scan")
check(not calls(L, "ReplicateItems"), "scan: not with the AH closed")
G.OPEN_AH()
L.execute("""SIM.replicate = { {301, 10, 1000}, {301, 5, 600}, {301, 1, 99}, {302, 20, 9000}, {999, 0, 50},
  {303, 3, 300}, {303, 2, 200} }""")
G.SlashCmdList.WBTRADER("scan")
check(len(calls(L, "ReplicateItems")) == 1 and S.scanning, "scan: asked once, trading paused")
n0 = len(calls(L))
G.PRESS("main")
check(len(calls(L)) == n0, "scan: a press while it waits sends nothing")
G.PUMP(1); G.PUMP(0.1); G.PUMP(0.1)
sc = G.wb_TraderScan
check(sc and sc["items"] and not S.scanning, "scan: saved, trading back on")
i301 = sc["items"][301]
check(i301.u == 16 and i301.a == 3 and i301.t[1][1] == 99 and i301.t[1][2] == 1 and i301.t[2][1] == 100 and i301.t[3][1] == 120,
      f"scan: units, listings, unit prices cheapest first: {i301.u} {i301.a} {[(i301.t[k][1], i301.t[k][2]) for k in (1, 2, 3)]}")
check(sc["items"][303].t[1][1] == 100 and sc["items"][303].t[1][2] == 5, "scan: same unit price from two listings is one tier")
check(sc["items"][999] is None and sc.skipped == 1 and sc.read == 6, f"scan: a bad row is skipped: {sc.skipped} {sc.read}")
check(sc.sample and sc.sample[1].item == 301 and sc.sample[1].buyout == 1000, "scan: raw sample kept for checking")
G.SlashCmdList.WBTRADER("scan")
check(len(calls(L, "ReplicateItems")) == 1, "scan: no second scan inside 15 minutes")
G.PRESS("main"); G.PUMP(1)
check(len(calls(L)) > n0, "scan: trading sends again after it")
L.execute("NOW = NOW + 901")
G.SlashCmdList.WBTRADER("scan")
check(len(calls(L, "ReplicateItems")) == 2, "scan: allowed again after 15 minutes")
G.CLOSE_AH()
check(not S.scanning, "scan: the AH closing before the list comes ends the wait")

print("all passed" if not failures else f"{len(failures)} failed")
sys.exit(1 if failures else 0)
