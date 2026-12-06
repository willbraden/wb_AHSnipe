# wb_Trader (rebuild)

A from-scratch rebuild of wb_AHSnipe around one idea: facts in, one pure function deciding, a plan made outside the game. `CONTRACTS.md` is the spec. Both machines trade with wb_Trader since 2026-11-29/30; wb_AHSnipe's saved data stopped changing then. Scheduled agents improve it through experiments and pushes (`LOOP.md`).

| Step | What | Status |
|---|---|---|
| 1 | Contracts: observations, actions, display, facts, plan, live rules, sync | Done: `CONTRACTS.md` |
| 2 | The pure core with safety tests | Done: `wb_Trader/core.lua` |
| 3 | Fact log and a one-time import of wb_AHSnipe's history | Done: `wb_Trader/facts.lua`, `tools/factlog.py`, `tools/import_v1.py` |
| 4 | The planner: facts + TSM in, plan out | Done: `tools/planner.py` |
| 5 | The thin game shell | Done: `wb_Trader/shell.lua`, `wb_Trader/ui.lua` |
| 6 | Automatic sync | Done: `tools/sync.py` |
| 7 | Switch over in game | Done: both machines, 2026-11-29/30 |
| 8 | Market tracking (`listed` facts, full unit totals) | Done |
| 9 | Agent loop: experiments in the plan, Details in the window, push guard | Done: `LOOP.md`, `tools/loop_guard.py` |

## What's where

| Part | File | Runs |
|---|---|---|
| Decides every press (pure, no WoW API) | `wb_Trader/core.lua` | in game |
| Fact log in the saved data, login state | `wb_Trader/facts.lua` | in game |
| Talks to WoW: events in, one action out, edge checks | `wb_Trader/shell.lua` | in game |
| Window, chat lines, `/trader` | `wb_Trader/ui.lua` | in game |
| The plan and which machine this is (written by the sync) | `wb_Trader/Plan.lua`, `Machine.lua` | in game |
| One sync: pull, facts out, import, plan, upload, install | `tools/sync.py` | both machines |
| Plan from facts + TSM | `tools/planner.py` | inside the sync |
| Fact files, the basis | `tools/factlog.py` | inside the sync |
| wb_AHSnipe history to facts (one time) | `tools/import_v1.py` | inside the sync |
| Dashboard data files from `sync/` | `tools/dashboard_data.py` | scheduled dashboard refresh |
| The check agents pass before pushing | `tools/loop_guard.py` | the agent loop |
| Reads the game's saved files | `tools/luadata.py` | inside the sync |

The tools use only Python's standard library, so nothing needs installing on the PC or the Deck.

## In game

- **Keys** (Key Bindings > AddOns > wb_Trader): **Trade** (the one button: refresh favorites, jump to a deal, quote, buy; sells when the AH's Sell tab is open), **Sell next stack** (from any AH tab), **Stay on the open item**.
- **Window** next to the AH: what the next press does (green buy or jump, yellow waiting, gray refresh, red blocked), the open item's max, this visit's wins, and **Details** (click to fold): the agent loop's last status, the running experiment and the variant this item uses. Maxes come from the plan only. The plan's star suggestions are in `sync/plans/report.txt`, not the window. With wb_AHSnipe also on, the window waits for your first wb_Trader key press so the two don't overlap.
- **Your favorites** decide what gets checked; **the plan** decides what to pay. An item is bought only if it's starred and the plan has a max for it (or you typed one).
- `/trader` shows the machine, the plan's age, items on and facts waiting to sync. `/trader window` and `/trader ping` turn the window and the jump sound on or off.
- **Old plan:** after 48 hours without a sync, maxes are cut 10% and the window says so.

## Switching over

1. Push this to `main` (the sync and the Deck's updater read `rebuild/` from `main`).
2. **PC:** copy `rebuild/tools/*.py` to `%APPDATA%\wb_AHSnipe\trader\tools\` and run
   `py "%APPDATA%\wb_AHSnipe\trader\tools\sync.py" --machine pc --wow "C:\Program Files (x86)\World of Warcraft\_forever_" --install-schedule`.
   It installs the addon, imports your history, builds the first plan and sets up the 15-minute schedule. The Upload icon runs it too.
3. **Deck:** run the updater (the Steam button). It installs wb_Trader beside wb_AHSnipe, imports the Deck's history, builds a plan and sets up the 15-minute timer. Until the PC syncs its TSM prices to GitHub, the Deck's plan takes TSM numbers from wb_AHSnipe's `Snapshot.lua`.
4. In game: AddOns menu, turn **wb_AHSnipe off** and **wb_Trader on**, fully restart, bind the Trade key. To go back, flip them.

## Tests

`python rebuild/tests/run_all.py` (the tests need `pip install lupa`; the tools don't).

- `test_core.py`: the core against a simulated AH, 10 × 2,000 random presses checking every live rule, plus scenarios. Breaking any safety rule makes it fail (checked by deliberately breaking each one).
- `test_facts.py`: counters, login on a plan basis, pruning, a round trip where the planner's basis must equal what the game rebuilds at login, and the import.
- `test_planner.py`: fair price (steady, crash, spike, old data, bait), maxes and ceiling, Buy %, hold, losing and slow items, suggestions, and that the game loads the Plan.lua it writes.
- `test_shell.py`: the real addon files against a stubbed WoW API with a simulated AH: a buy step by step, selling stack by stack, the floor, mail, a hand max surviving a reload, and 8 × 1,500 random presses checking no quote, confirm or post without a press, nothing sent while busy, no confirm over max, no Lua errors.
- `test_sync.py`: a folder standing in for GitHub and two fake installs: first run, nothing uploaded twice, each machine uploads only its own files, the two settle, a stale plan is rebuilt.

Lint: `luacheck wb_Trader` and `flake8 tools tests` (configs in this folder).
