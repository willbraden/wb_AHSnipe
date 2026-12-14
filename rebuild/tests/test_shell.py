"""Shell tests: the real addon files (toc order) against a stubbed WoW API with a
simulated auction house (wow_stub.lua). Checks the flows end to end and the rules
at the edge: no quote, confirm or post without a key press; nothing sent while a
message is queued, the AH isn't ready, or a buy or post is in flight; no confirm
over max; costs and your own maxes survive a reload."""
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


# 301's page: 30 at 120, then 200 at 190. The gap is at 190, so the max is 80% of it, 152.
# 302 and 303 have a single tier each: no gap, nothing to buy.
SETTINGS = "wb_TraderSettings = { costs = { [301] = { units = 40, total = 40 * 100 } } }"


def new_game(seed=1, saved=None):
    L = lupa.LuaRuntime(unpack_returned_tuples=True)
    with open(os.path.join(HERE, "wow_stub.lua")) as fh:
        L.execute(fh.read())
    L.execute(f"math.randomseed({seed}); SIM.rng = math.random")
    L.execute('SIM.names = { [301] = "Thick Leather", [302] = "Runecloth", [303] = "Wool Cloth" }')
    L.execute('SIM.favorites = { 301, 302, 303 }')
    L.execute('SIM.books = { [301] = { {price=120,qty=30}, {price=190,qty=200} },'
              ' [302] = { {price=450,qty=100} }, [303] = { {price=10,qty=100} } }')
    L.execute(SETTINGS)
    if saved:
        saved(L)
    ns = L.table()
    for name in toc_files():
        with open(os.path.join(ADDON, name)) as fh:
            L.execute(fh.read(), "wb_Trader", ns)
    L.globals().FIRE("ADDON_LOADED", "wb_Trader")
    return L, ns


def calls(L, name=None):
    c = L.globals().SIM.calls
    out = [c[i] for i in range(1, len(c) + 1)]
    return [x for x in out if name is None or x.name == name]


def chat(G):
    return [str(m) for m in G.CHAT.values()]


def session(S):
    wins = tries = units = 0
    for x in S.st.session.values():
        wins, tries, units = wins + x.wins, tries + x.tries, units + x.units
    return wins, tries, units


plain = lambda f: re.sub(r"\|c[0-9a-f]{8}|\|r", "", f._text or "")

# ---------------------------------------------------------------- 1. a buy, step by step
L, ns = new_game()
G = L.globals()
S = G.wb_Trader_State
check(S.st.costs[301].units == 40, "login: costs from the saved settings")
check(G.wb_Trader_Seed and G.wb_Trader_Seed.costs, "the baked seed loads")
G.OPEN_AH()
check(G.wb_TraderWindow and G.wb_TraderWindow.IsShown(G.wb_TraderWindow), "window opens with the AH")
check(S.st.view == "favorites", f"a fresh AH counts as the favorites list: {S.st.view}")
G.PRESS("main"); G.PUMP(1)
check(len(calls(L, "FavoritesSearch")) == 1 and len(S.st.favorites) == 3, "press 1 loads favorites")
G.PRESS("main"); G.PUMP(1)
sel = calls(L, "SelectBrowseResult")
check(len(sel) == 1 and sel[0].args[1] == 301, f"press 2 checks the first favorite: {[c.args[1] for c in sel]}")
check(S.st.view == "commodity" and S.st.item == 301 and S.st.listings[301], "landed on 301 with listings")
win = G.wb_TraderWindow
check(win.cardDone and win.cardDone._shown and not win.card._shown and win.ribbonDone._shown
      and not win.cardSelected._shown, "a Buy wears the completed card with its blue ribbon")
check(win.state._text == "Buy" and "30 under max" in win.detail._text, f"band says Buy: {win.state._text} / {win.detail._text}")
check(win.item._text == "Thick Leather" and "SilverIcon" in win.max._text, f"item and max shown: {win.item._text} {win.max._text}")
check(not win.detailsBtn._shown and not win.loopLine._shown, "no experiment details any more")
G.PRESS("main"); G.PUMP(1)
q = calls(L, "StartCommoditiesPurchase")
check(len(q) == 1 and q[0].args[2] == 15, f"quote half of 30 cheap units = 15: {q and q[0].args[2]}")
G.PRESS("main"); G.PUMP(1)
c = calls(L, "ConfirmCommoditiesPurchase")
check(len(c) == 1 and c[0].args[3] == 15 * 120, f"confirm at the quoted total: {c and c[0].args[3]}")
check(any("Bought" in m and "Thick Leather" in m and "SilverIcon" in m for m in chat(G)), "Bought line in chat, coin icons")
check(S.st.bags[301].count == 15, f"bags rescanned after the buy: {S.st.bags[301] and S.st.bags[301].count}")
check(G.wb_TraderNames[301] == "Thick Leather", "names saved")
# The 40 saved units aren't held any more (empty bags), so the cost now follows the 15 bought.
check(G.wb_TraderSettings.costs[301].units == 15 and G.wb_TraderSettings.costs[301].total == 15 * 120,
      f"the buy is in the saved costs: {G.wb_TraderSettings.costs[301].units} {G.wb_TraderSettings.costs[301].total}")
check(plain(win.session).startswith("Spent") and plain(win.stats) == "won 1 of 1   15 units",
      f"session lines: {plain(win.session)} / {plain(win.stats)}")
check(win.framed and win.TitleContainer.TitleText._text == "wb_Trader", "standard frame, title in its title bar")
check(not win.PortraitContainer._shown, "frame's round portrait hidden")

# Stock counts what's really there once your auctions are known: bags + still listed.
# The check goes out once per visit, and nothing else is sent until it's answered.
L.execute("SIM.owned = { { itemKey = { itemID = 301 }, quantity = 5, status = 0 }, { itemKey = { itemID = 301 }, quantity = 7, status = 1 } }")
n0 = L.eval("#SIM.calls")
L.execute('FIRE("AUCTION_HOUSE_CLOSED")'); G.OPEN_AH()
for i in range(3):
    G.PRESS("main"); G.PUMP(0.2)
G.PUMP(1)
sent = [L.eval(f"SIM.calls[{k}]") for k in range(n0 + 1, L.eval("#SIM.calls") + 1)]
qo = [x for x in sent if x.name == "QueryOwnedAuctions"]
after = [x for x in sent if qo and x.at > qo[0].at]
check(len(qo) == 1 and all(x.at >= G.SIM.owned_answered for x in after), f"one auction check, nothing sent over it: {[x.name for x in sent]}")
check(S.st.owned[301] == 5, "listed units counted, sold ones not")
L.execute("wb_Trader_Render()")
rows = win.stockRows
want = S.st.bags[301].count + 5
check(win.stockBtn._shown and "Bought, not sold (1)" in win.stockHead._text and int(rows[1].qty._text) == want
      and "|T" in rows[1].avg._text, f"stock list: {win.stockHead._text} | {rows[1].qty._text} {rows[1].avg._text}")
L.execute("local st = wb_Trader_State.st; st.bags[301] = nil; st.owned = {}; wb_Trader_Render()")  # all sold
check(not (win.stockBtn._shown and rows[1].name._shown), "sold out: gone from the list")

# The cover: a spreadsheet over the game, with the session as a budget ledger.
L.execute('CVARS = { Sound_EnableAllSound = "1", gxMaximize = "0" }; GetCVar = function(k) return CVARS[k] end; SetCVar = function(k, v) CVARS[k] = v end; APPLIED = 0; UpdateWindow = function() APPLIED = APPLIED + 1 end')
G.wb_Trader_Cover(True)
cov = G.wb_TraderCover
check(cov._shown and G.CVARS.Sound_EnableAllSound == "0" and G.CVARS.gxMaximize == "1", "cover up: sound off, fullscreen")
G.PRESS("main"); G.PUMP(1)
check(cov._shown, "the trade key works with the cover up")
G.wb_Trader_Cover()
check(not cov._shown and G.CVARS.Sound_EnableAllSound == "1" and G.CVARS.gxMaximize == "0", "cover down: sound back, windowed")

# A client without the frame template falls back to the plain box, and still works.
L, ns = new_game(saved=lambda L: L.execute("TEMPLATES = {}"))
G = L.globals()
G.OPEN_AH(); G.PRESS("main"); G.PUMP(1); G.PRESS("main"); G.PUMP(1)
win = G.wb_TraderWindow
check(not win.framed and win.title._text == "wb_Trader" and win.state._text == "Buy", "no template: plain window still works")

# ---------------------------------------------------------------- 2. no gap, no buy; and back to favorites
L, ns = new_game(2)
G = L.globals()
S = G.wb_Trader_State
L.execute("SIM.favorites = { 302 }")
G.OPEN_AH()
for _ in range(6):
    G.PRESS("main"); G.PUMP(1)
check(not calls(L, "StartCommoditiesPurchase"), "a page with no 20% gap is never quoted")
check(G.wb_TraderWindow.state._text in ("No 20% gap", "No deals in favorites"), f"band: {G.wb_TraderWindow.state._text}")
check(len(calls(L, "SelectBrowseResult")) >= 1 and S.st.view == "favorites", "after 3 refreshes, back to favorites")

# ---------------------------------------------------------------- 3. confirm checked at the edge
L, ns = new_game(3)
G = L.globals()
G.OPEN_AH()
for _ in range(2):
    G.PRESS("main"); G.PUMP(1)
G.SIM.move_quote = 100000  # the server quotes far above max
G.PRESS("main"); G.PUMP(1)
check(calls(L, "StartCommoditiesPurchase"), "quoted")
G.PRESS("main"); G.PUMP(1)
check(not calls(L, "ConfirmCommoditiesPurchase"), "no confirm over max")
check(calls(L, "CancelCommoditiesPurchase"), "the quote is cancelled")

# ---------------------------------------------------------------- 4. queued: nothing goes out
L, ns = new_game(4)
G = L.globals()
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

# ---------------------------------------------------------------- 5. selling
L, ns = new_game(5)
G = L.globals()
S = G.wb_Trader_State
L.execute("GIVE(301, 250)")
G.OPEN_AH()
G.OPEN_SELL_TAB()
check(S.st.view == "sell", f"sell tab seen: {S.st.view}")
G.PRESS("main"); G.PUMP(1)
check(calls(L, "SendSearchQuery"), "first sell press searches")
for _ in range(6):
    G.PRESS("main"); G.PUMP(1)
posts = calls(L, "PostCommodity")
check(len(posts) == 1 and posts[0].args[2] == 250, f"one post of all 250 (two stacks): {[p.args[2] for p in posts]}")
check(all(p.args[3] == 189 for p in posts), f"skips the 120 tier under the gap, 1c under 190: {[p.args[3] for p in posts]}")
check(all(p.args[6] == 1 and p.pressing for p in posts), "2-hour auction, only on a press")
check(any("Posted" in m and "Icon" in m for m in chat(G)), "Posted line in chat, coin icons")

# ---------------------------------------------------------------- 6. floor holds
L, ns = new_game(6)
G = L.globals()
S = G.wb_Trader_State
L.execute("GIVE(301, 10); SIM.books[301] = { {price=90,qty=500} }")
G.OPEN_AH()
G.PRESS("sell"); G.PUMP(1)
G.PRESS("sell"); G.PUMP(1)
check(not calls(L, "PostCommodity"), "never posts under the floor (cost 100)")
check(S.st.selling.done[301] == "held", f"held for this visit: {S.st.selling.done[301]}")
check(any("Holding" in m for m in chat(G)), "says it's holding on purpose")

# ---------------------------------------------------------------- 7. hand max and a reload
L, ns = new_game(7)
G = L.globals()
S = G.wb_Trader_State
G.OPEN_AH()
tiers = L.eval("{ {price=120,qty=30}, {price=190,qty=200} }")
G.wb_Trader_SetMax(301, 140)
check(ns.Core.EffectiveMax(S.st, 301, tiers) == 140, "a hand max lowers the max")
G.wb_Trader_SetMax(301, 999)
check(ns.Core.EffectiveMax(S.st, 301, tiers) == 152, "a hand max never raises it past the 20% rule")
G.wb_Trader_SetMax(301, 130)
saved = G.wb_TraderSettings


def keep_saves(L2):
    L2.execute(f"wb_TraderSettings = {{ costs = {{ [301] = {{ units = {saved.costs[301].units}, total = {saved.costs[301].total} }} }},"
               f" overrides = {{ [301] = {saved.overrides[301]} }} }}")


L2, ns2 = new_game(7, keep_saves)
S2 = L2.globals().wb_Trader_State
check(ns2.Core.EffectiveMax(S2.st, 301, L2.eval("{ {price=120,qty=30}, {price=190,qty=200} }")) == 130,
      "after a reload: the hand max is still there")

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
for _ in range(160):
    n_before = session(S)[1]
    G.PRESS("main"); G.PUMP(0.15)
    if session(S)[1] > n_before:
        t0 = G.NOW
        for _ in range(40):
            G.PRESS("main"); G.PUMP(0.15)
            later = [x for x in calls(L) if x.name in ("Refresh", "SendSearchQuery") and x.at > t0]
            if later:
                gaps.append(later[0].at - t0)
                break
        else:
            gaps.append(99)
        results += 1
        if results >= 3:
            break
        L.execute("SIM.books[301] = { {price=120,qty=30}, {price=190,qty=200} }")
check(results >= 2, f"buy results to judge: {results}")
check(gaps and max(gaps) < 1.5, f"refresh soon after each buy result, not after a 5 s stall: {gaps}")

# ---------------------------------------------------------------- 7c. refresh button off after a lost buy
# The game keeps its refresh button off for a moment after a failed buy. The AH itself is
# ready, so the next press searches directly instead of waiting for the button.
L, ns = new_game(11)
G = L.globals()
G.SIM.fail_confirm = True
G.SIM.button_off_after_fail = 0.4
G.OPEN_AH()
for _ in range(60):
    G.PRESS("main"); G.PUMP(0.15)
confirms = [x.at for x in calls(L, "ConfirmCommoditiesPurchase")]
searches = [x.at for x in calls(L) if x.name in ("Refresh", "SendSearchQuery")]
gaps = [round(min([t for t in searches if t > ct] or [99]) - ct, 2) for ct in confirms]
check(len(gaps) >= 3 and max(gaps) < 0.6, f"after a lost buy the next press refreshes at once: {gaps}")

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
            # The highest max the 20% rule can give on these pages: 80% of 190 (301) or 450 (302).
            item, qty, total = x.args[1], x.args[2], x.args[3]
            limit = {301: 152, 302: 360}.get(item, 0)
            if total is None or total > qty * limit:
                totals["over_max"] += 1
    totals["errors"] += S.errors + sum(1 for m in chat(G) if "Window error" in m)
    totals["buys"] += session(S)[0]
    totals["posts"] += len(calls(L, "PostCommodity"))
print("shell random play, 8 x 1500 presses:", totals)
for k in ("press_only", "busy_sends", "over_max", "errors"):
    check(totals[k] == 0, f"random play: {k} = {totals[k]}")
check(totals["buys"] > 20 and totals["posts"] > 5, f"random play did enough to judge: {totals}")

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
check(any("Missed" in m and "expired" in m for m in chat(G)), "edge: counted as expired")

L, G, S = to_quote(11, "SIM.quote_secs = 0")
G.PRESS("main"); G.PUMP(1)
check(calls(L, "ConfirmCommoditiesPurchase"), "a client that always says 0 never blocks a buy")

L, G, S = to_quote(12)
G.PRESS("main"); G.PUMP(1)
check(calls(L, "ConfirmCommoditiesPurchase"), "no quote lifetime API: buys as before")

# ---------------------------------------------------------------- 11. COMMODITY_PURCHASED
L, G, S = to_quote(13, "SIM.purchased = true; SIM.no_succeeded = true")
G.PRESS("main"); G.PUMP(1)
check(session(S)[:2] == (1, 1) and S.st.session[301].units == 15, f"COMMODITY_PURCHASED alone counts the buy: {session(S)}")
G.PUMP(12)
check(session(S)[1] == 1, "and no 'no answer' loss 10 s later")

L, G, S = to_quote(14, "SIM.purchased = true")
G.PRESS("main"); G.PUMP(1)
check(session(S)[:2] == (1, 1), f"both events: one buy, not two: {session(S)}")

L, G, S = to_quote(15, "SIM.purchased = 10")
G.PRESS("main"); G.PUMP(1)
c = S.st.costs[301]
check(S.st.session[301].units == 10 and c.units == 10 and c.total == round(15 * 120 * 10 / 15),
      f"a short fill counts what arrived: {S.st.session[301].units} {c.total}")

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

print("all passed" if not failures else f"{len(failures)} failed")
sys.exit(1 if failures else 0)
