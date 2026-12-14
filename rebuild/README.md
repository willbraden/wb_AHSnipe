# wb_Trader

One key snipes commodities on your AH favorites, from what's listed right now. No plan, no history, no syncing: version 1.0, finished 2026-12-13.

## How it trades

- **Your favorites** are the items it works on. Star an item in the AH to add it.
- **The 20% rule.** On an item's page it looks for a gap: the first listing at least 25% over the one below it. It pays at most 80% of that listing's price, so whatever it buys can be relisted under what's left. No gap, nothing to buy.
- **How much.** Half of the units under the max, leaving one behind. Fewer than 10 is bait: it refreshes 3 times, then buys it.
- **Watching.** Once an hour it takes a quick look at each favorite and saves 80% of its market price (what you'd have to undercut, past a few bait units). In between it only refreshes favorites, and jumps in when an item's cheapest price drops under that, biggest discount first. A jump for bait gets 3 refreshes; a quick look with nothing to buy leaves at once.
- **Selling.** 1c under the first 10 units of other sellers past any cheap listings under the gap (snipers take those). Never under what you paid plus 5%, the deposit and the 5% AH cut. Below that it holds and says so in chat.
- **Your own max** for an item (if you set one) can only lower the max.

What each held item cost and your own maxes are saved in `wb_TraderSettings`. The first time, they start from `Seed.lua` (what the old fact log knew).

## The rules it never breaks

1. One AH request at a time: nothing goes out while a message is queued or a request is in flight.
2. Gold only on a key press: quotes, confirms and posts never run from a timer or event.
3. Never over the max: a confirm goes out only when the server's quote is at or under the units asked for times the max they were asked at.
4. The window and the key agree: `Core.Decide` drives both.

## Files

| Part | File |
|---|---|
| Every decision a press makes (pure, no WoW API) | `wb_Trader/core.lua` |
| Talks to WoW: events in, one action out, edge checks | `wb_Trader/shell.lua` |
| Window, chat lines, `/trader` | `wb_Trader/ui.lua` |
| The spreadsheet cover (`/trader cover`) | `wb_Trader/cover.lua` |
| Costs and maxes from the old fact log, read once | `wb_Trader/Seed.lua` |
| The last sync: installs this version, then removes its own schedule | `tools/sync.py` |
| Tests (`pip install lupa`, then `python3 rebuild/tests/run_all.py`) | `tests/` |

## In game

- **Keys** (Key Bindings > AddOns > wb_Trader): **Trade** (refresh favorites, jump, quote, buy; sells on the AH's Sell tab), **Sell next stack**, **Stay on the open item**, **Cover**.
- `/trader window`, `/trader ping` (jump sound), `/trader cover`.
