# AGENTS.md: wb_Trader

**wb_Trader** is Will's one-button commodity sniping addon for the World of Warcraft: Forever auction house (retail-style AH, client interface 16001). Since 2026-12-13 it is finished and works from live listings only: no plan, fact log, sync, dashboard or agent loop. `rebuild/README.md` says how it trades.

Will prefers concise, plain language and no em dashes, in code comments, chat text and replies alike.

## The rules you never break

1. **One AH request at a time.** The core sends nothing while the queue is busy or a request is in flight, and the shell's edge check holds back anything that slips through (`held_back`).
2. **Gold only on a key press.** Quotes, confirms and posts (`Core.NEEDS_PRESS`) happen only inside a press. Searches may run from code.
3. **Never over the max.** A confirm only goes out when the server's quote is at or under the units asked for times the max they were asked at.
4. **The window and the key agree.** `Core.Decide` drives both.
5. **Test before you hand it over.** `python3 rebuild/tests/run_all.py` (`pip install lupa`). The random-play tests in `test_core.py` and `test_shell.py` are safety tests: add to them, never weaken them.

## Shipping

There's no sync any more. To change the addon, commit to `main`; the PC gets it by copying `rebuild/wb_Trader/` into `Interface/AddOns/wb_Trader`, the Deck by its "Update AH Snipe" icon (`tools/install-steamdeck.sh`, keep its path).

## Facts about this game client (learned the hard way)

- **Auctions last 2 hours at the shortest** (`PostCommodity` duration 1). Always post the shortest.
- **Cheap tiers get sniped within minutes**, so a sell price doesn't undercut them.
- **Character names can be two words**, and `UnitName` may give only the first.
- **`GetCoinTextureString` doesn't exist.** Build coin icons from `Interface\MoneyFrame\UI-GoldIcon` and its silver and copper siblings.

## History

`archive/wb_AHSnipe/` (the first addon) and `archive/wb_Trader_planned/` (the plan, fact log, agent loop and dashboard tools), with their data in `sync/` and `data/`. Nothing live uses them.
