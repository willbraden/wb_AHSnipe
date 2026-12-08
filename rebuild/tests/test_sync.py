"""Sync tests: a folder stands in for GitHub, two fake game installs for the PC and
the Deck. Checks the first run (import, plan, install), that nothing is uploaded
twice, that each machine uploads only its own files, that the two converge
instead of trading commits, and that the installed Plan.lua works in the game."""
import json
import os
import shutil
import sys
import tempfile
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "tools"))
import factlog  # noqa: E402
import sync  # noqa: E402

failures = []


def check(cond, msg):
    if not cond:
        failures.append(msg)
        print("FAIL", msg)


ROOT = os.path.join(HERE, "..")
V1 = r'''
wb_AHSnipeDB = {
  ledger = { start = 1000,
    buys = { { id = 101, qty = 10, unit = 50, ts = 1100, src = "snipe" } },
    sales = { { id = 101, name = "Thing", qty = 4, gross = 360, net = 342, dep = 5, ts = 1300 } },
  },
  caps = { [101] = 70 }, minQty = 10,
}
wb_AHSnipeLog = { names = { [101] = "Thing" }, favs = { { at = 1500, d = "101:60:20" } } }
'''
APPDATA = ('select(2, ...).LoadData("AUCTIONDB_REGION_SALE","US",[[return {downloadTime=1700000000,'
           'fields={"itemString","regionSale","regionSoldPerDay","regionSalePercent"},'
           'data={{101,2S,7Q00,0}}}]])\n')  # base 32: sale 2S = 92c, sold 7Q00 = 254 a day


def game(root, with_tsm, trader_rows=None):
    sv = os.path.join(root, "WTF", "Account", "ACC", "SavedVariables")
    os.makedirs(sv)
    with open(os.path.join(sv, "wb_AHSnipe.lua"), "w") as fh:
        fh.write(V1)
    if with_tsm:
        app = os.path.join(root, "Interface", "AddOns", "TradeSkillMaster_AppHelper")
        os.makedirs(app)
        with open(os.path.join(app, "AppData.lua"), "w") as fh:
            fh.write(APPDATA)
    os.makedirs(os.path.join(root, "Interface", "AddOns", "wb_Trader"))
    if trader_rows is not None:
        set_trader(root, trader_rows)
    return root


def set_trader(root, rows):
    sv = os.path.join(root, "WTF", "Account", "ACC", "SavedVariables")
    body = ",\n".join("{" + ", ".join(f"{k} = {lua(v)}" for k, v in r.items()) + "}" for r in rows)
    with open(os.path.join(sv, "wb_Trader.lua"), "w") as fh:
        fh.write("wb_TraderFacts = {\n machine = \"x\",\n rows = {\n" + body + "\n }\n}\n"
                 "wb_TraderNames = { [101] = \"Thing\" }\n")


def lua(v):
    if isinstance(v, str):
        return '"' + v + '"'
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, list):
        return "{" + ", ".join(lua(x) for x in v) + "}"
    return str(v)


tmp = tempfile.mkdtemp()
try:
    remote_dir = os.path.join(tmp, "github")
    for sub in ("wb_Trader", "tools"):
        shutil.copytree(os.path.join(ROOT, sub), os.path.join(remote_dir, "rebuild", sub),
                        ignore=shutil.ignore_patterns("__pycache__"))
    remote = sync.FolderRemote(remote_dir)
    pc = game(os.path.join(tmp, "pc_wow"), True, [
        {"id": "pc:1", "t": 2000, "kind": "bought", "item": 101, "qty": 5, "total": 300},
        {"id": "pc:2", "t": 2100, "kind": "setting", "name": "max", "item": 101, "value": 65},
    ])
    deck = game(os.path.join(tmp, "deck_wow"), False)
    pc_home, deck_home = os.path.join(tmp, "pc_home"), os.path.join(tmp, "deck_home")
    tools_copy = os.path.join(tmp, "tools_copy")  # where update_from_repo may write tools
    sync.HERE = tools_copy
    os.makedirs(tools_copy)
    quiet = lambda *_: None  # noqa: E731

    # First PC run: import, facts, TSM, plan, upload, install.
    notes = sync.run("pc", pc, remote, pc_home, now=10000, log=quiet)
    check(any("imported" in n for n in notes) and any("new facts" in n for n in notes), f"pc first run: {notes}")
    up = remote.commits[-1][1]
    check("sync/tsm/AppData.lua" in up and "sync/plans/latest.json" in up
          and any(p.startswith("sync/facts/pc/") for p in up)
          and "sync/facts/v1.pc/import.jsonl" in up, f"pc uploads: {up}")
    addon = os.path.join(pc, "Interface", "AddOns", "wb_Trader")
    check(os.path.exists(os.path.join(addon, "core.lua")) and os.path.exists(os.path.join(addon, "wb_Trader.toc")),
          "addon files installed from the repo")
    with open(os.path.join(addon, "Machine.lua")) as fh:
        check('"pc"' in fh.read(), "Machine.lua says pc")
    check(os.path.exists(os.path.join(tools_copy, "sync.py")), "tools updated from the repo")

    # The installed plan works in the game: the core loads it with the basis.
    import lupa
    L = lupa.LuaRuntime(unpack_returned_tuples=True)
    ns = L.table()
    for name in ("Plan.lua", "core.lua", "facts.lua"):
        with open(os.path.join(addon, name)) as fh:
            L.execute(fh.read(), "wb_Trader", ns)
    plan = L.globals().wb_TraderPlan
    check(plan is not None and plan["items"][101].max == 65, "Plan.lua: your max 65 under the ceiling")
    log = ns.Facts.Open(L.table(), "pc")
    st = ns.Core.new(plan, ns.Facts.Login(log, plan))
    check(st.costs[101].units == 11, f"basis: 10 + 5 bought, 4 sold = {st.costs[101].units}")
    check(plan.basis.synced["pc"] == 2, "the plan counts pc's facts")

    # Second PC run with nothing new: no commit.
    n = len(remote.commits)
    notes = sync.run("pc", pc, remote, pc_home, now=10100, log=quiet)
    check(len(remote.commits) == n, f"nothing new, nothing uploaded: {notes}")

    # Deck: pulls the PC's files, imports its own history, uploads only its own.
    notes = sync.run("deck", deck, remote, deck_home, now=10200, log=quiet)
    up = remote.commits[-1][1]
    check(all(p.startswith(("sync/facts/v1.deck/", "sync/facts/deck/", "sync/plans/")) for p in up),
          f"deck uploads only its own files: {up}")
    check(os.path.exists(os.path.join(deck_home, "sync", "tsm", "AppData.lua")), "deck has the PC's TSM prices")
    with open(os.path.join(deck, "Interface", "AddOns", "wb_Trader", "Machine.lua")) as fh:
        check('"deck"' in fh.read(), "Machine.lua says deck")

    # PC again: the Deck's facts came in, so a new plan; then the Deck only pulls it.
    notes = sync.run("pc", pc, remote, pc_home, now=10300, log=quiet)
    check(any("new plan" in n for n in notes), f"pc replans on the deck's facts: {notes}")
    n = len(remote.commits)
    notes = sync.run("deck", deck, remote, deck_home, now=10400, log=quiet)
    notes2 = sync.run("pc", pc, remote, pc_home, now=10500, log=quiet)
    check(len(remote.commits) == n, f"the machines settle instead of trading commits: {notes} / {notes2}")

    # The same sale seen by both machines' imports counts once.
    b = factlog.basis(factlog.load_facts(os.path.join(pc_home, "sync")), now=10500)
    check(b["costs"][101]["units"] == 21, f"pc 10 + 5, deck 10, one shared sale of 4: {b['costs']}")

    # New play on the PC: only those facts go up.
    set_trader(pc, [
        {"id": "pc:1", "t": 2000, "kind": "bought", "item": 101, "qty": 5, "total": 300},
        {"id": "pc:2", "t": 2100, "kind": "setting", "name": "max", "item": 101, "value": 65},
        {"id": "pc:3", "t": 20000, "kind": "bought", "item": 101, "qty": 7, "total": 350},
    ])
    notes = sync.run("pc", pc, remote, pc_home, now=20100, log=quiet)
    check(any("1 new facts" in n for n in notes), f"one new fact: {notes}")

    # wb_AHSnipe still in use: its data is imported again when it changes, not otherwise.
    old = os.path.join(pc, "WTF", "Account", "ACC", "SavedVariables", "wb_AHSnipe.lua")
    notes = sync.run("pc", pc, remote, pc_home, now=20200, log=quiet)
    check(not any("imported" in n for n in notes), f"unchanged old data isn't re-imported: {notes}")
    time.sleep(0.05)
    with open(old, "a") as fh:
        fh.write("\n")
    future = time.time() + 5
    os.utime(old, (future, future))
    notes = sync.run("pc", pc, remote, pc_home, now=20300, log=quiet)
    check(any("imported" in n for n in notes), f"changed old data is re-imported: {notes}")
    ids = [f["id"] for f in factlog.load_facts(os.path.join(pc_home, "sync"))]
    check(len(ids) == len(set(ids)), "re-import leaves no duplicates")

    # wb_Trader isn't installed by the sync where it isn't already.
    bare = os.path.join(tmp, "bare_wow")
    shutil.copytree(deck, bare)
    shutil.rmtree(os.path.join(bare, "Interface", "AddOns", "wb_Trader"))
    sync.run("deck", bare, remote, os.path.join(tmp, "bare_home"), now=20400, log=quiet)
    check(not os.path.exists(os.path.join(bare, "Interface", "AddOns", "wb_Trader")), "no wb_Trader where it wasn't")

    # A plan older than 6 hours is rebuilt even with nothing new.
    notes = sync.run("deck", deck, remote, deck_home, now=20100 + 7 * 3600, log=quiet)
    check(any("new plan" in n for n in notes), f"stale plan rebuilt: {notes}")

    # The command line: a folder remote, lock file, log.
    rc = sync.main(["--machine", "pc", "--wow", pc, "--home", pc_home, "--remote-folder", remote_dir, "--quiet",
                    "--no-update"])
    check(rc == 0 and os.path.exists(os.path.join(pc_home, "sync.log")), "main runs and logs")
    check(not os.path.exists(os.path.join(pc_home, "sync.lock")), "lock released")
finally:
    shutil.rmtree(tmp)

# ---------------------------------------------------------------- full-market scan upload
tmp2 = tempfile.mkdtemp()
try:
    sc = {"t": 500, "machine": "pc", "read": 3, "items": {101: {"u": 3, "a": 1, "t": [[10, 3]]}}}
    check(sync.write_scan(sc, tmp2, "pc"), "scan: written the first time")
    check(not sync.write_scan(sc, tmp2, "pc"), "scan: the same scan isn't written again")
    with open(os.path.join(tmp2, "scan", "pc.json")) as fh:
        got = json.load(fh)
    check(got["items"]["101"]["t"] == [[10, 3]] and got["t"] == 500, f"scan: saved as JSON: {got}")
    check(not sync.write_scan({"t": 400, "items": {1: {}}}, tmp2, "pc"), "scan: an older scan never replaces a newer")
    check(not sync.write_scan(None, tmp2, "pc"), "scan: no scan, nothing written")
    check(sync.mine("sync/scan/pc.json", "pc") and not sync.mine("sync/scan/deck.json", "pc"),
          "scan: each machine uploads only its own")
finally:
    shutil.rmtree(tmp2)

print("all passed" if not failures else f"{len(failures)} failed")
sys.exit(1 if failures else 0)
