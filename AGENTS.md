# AGENTS.md: wb_Trader

You are working on **wb_Trader**, Will's one-button commodity trading addon for the World of Warcraft: Forever auction house (retail-style AH, client interface 16001). A plan built outside the game sets what to pay; one key does the next useful step; scheduled agents improve it through experiments.

Will prefers concise, plain language and no em dashes, in code comments, chat text and replies alike.

## What's live

- **wb_Trader** (`rebuild/`) trades on both machines, the PC and the Steam Deck, since 2026-11-29/30.
- **`archive/wb_AHSnipe/`** is the old addon, kept as history. Nothing live uses it. Don't read or change it unless Will asks. (Its old saved data is still imported as history facts by `rebuild/tools/import_v1.py`.)

## Where things are

| You need | You look at |
|---|---|
| What the addon is and how it's laid out | `rebuild/README.md` |
| The spec: observations, actions, facts, the plan, live rules | `rebuild/CONTRACTS.md` |
| Every decision a press makes (pure, no WoW API) | `rebuild/wb_Trader/core.lua` |
| Game shell, window, fact log | `rebuild/wb_Trader/shell.lua`, `ui.lua`, `facts.lua` |
| Full-market scan (`/trader scan`) and its uploads | `rebuild/wb_Trader/scan.lua`, `sync/scan/` |
| The plan from facts and TSM prices | `rebuild/tools/planner.py` |
| The 15-minute sync on each machine | `rebuild/tools/sync.py` (with `factlog.py`, `import_v1.py`, `luadata.py`) |
| Dashboard data | `rebuild/tools/dashboard_data.py` |
| The agent loop: roles, files, limits | `rebuild/LOOP.md`, `rebuild/tools/loop_guard.py`, `sync/loop/` |
| Synced facts, plans, TSM prices (written by the machines) | `sync/facts/`, `sync/plans/`, `sync/tsm/` |
| Raw saved files uploaded from each machine | `data/pc/`, `data/deck/` (by `tools/upload-data.py`) |
| Steam Deck updater | `tools/install-steamdeck.sh` (keep its path: the Deck's "Update AH Snipe" icon downloads it by URL) |
| PC upload and sync launcher | `tools/upload-ah-data.bat` |
| Tests | `python3 rebuild/tests/run_all.py` (`pip install lupa`) |

## The rules you never break

1. **One AH request at a time.** The AH holds one queued message; a second knocks the first out. The core sends nothing while the queue is busy or a request is in flight, and the shell's edge check holds back anything that slips through (`held_back`).
2. **Gold only on a key press.** Quotes, confirms and posts (`Core.NEEDS_PRESS`) happen only inside a press, never from a timer, event or `OnUpdate`. Searches may run from code.
3. **Never over the max.** A confirm only goes out when the server's quote is at or under `qty x max` (and the live cap). Otherwise cancel and refresh.
4. **The window and the key agree.** `Core.Decide` drives both, so the window always shows what the next press does. Change one, you've changed both.
5. **Test before you hand it over.** Run `python3 rebuild/tests/run_all.py` after every change and add tests for new features. Existing tests in `rebuild/tests/test_core.py` and `test_shell.py` are safety tests: add to them, never weaken them.

## Shipping

- Commit to `main` and push. Each machine's sync installs wb_Trader's files from `main` within 15 minutes; they take effect at the next `/reload` (new files need a full restart).
- `git pull` first: both machines and the agents commit to `main`.
- A plan change reaches the game once a sync builds the plan and Will reloads.
- The repo is public, and so is everything in it.

## Facts about this game client (learned the hard way)

These differ from what retail WoW docs and addon code online say. Check here before assuming.

- **Auctions last 2 hours at the shortest.** `PostCommodity` duration 1 is the shortest option, 2 hours here (then 8, then 24), not retail's 12. Always post the shortest: longer ones only cost a bigger deposit. Anything a post's price relies on has to happen well inside 2 hours.
- **TSM's sold per day is region-wide.** `DBRegionSoldPerDay` (the plan's `market_per_day`) counts every realm, not this realm's pace. Pricing posts from it put Mageweave behind hundreds of cheaper units (714c against a 590c wall) and it expired. Price from the plan's `sell_rate` (the player's own sales, else 1% of the region's).
- **Cheap tiers get sniped within minutes.** Listings under 85% of fair are deals other snipers take fast, so a sell price doesn't undercut them (`SNIPED_BELOW`).
- **Character names can be two words** ("Send Funds"), and `UnitName` may give only the first.
- **`GetCoinTextureString` doesn't exist.** Build coin icons from `Interface\MoneyFrame\UI-GoldIcon` and its silver and copper siblings.

## Data you should know about

- Sale times come from mail and mark when the mailbox was opened, not when the sale happened.
- TSM logs PC buys too. `factlog.drop_tsm_doubles` removes TSM records that duplicate wb_Trader's own buys.

## The agent loop

Scheduled agents (Analyst, Experimenter, Builder) run one experiment at a time through the plan and push code to `main` after `rebuild/tools/loop_guard.py` passes. The window shows their status under Details. `rebuild/LOOP.md` has their rules and limits, and they come first for loop work.
