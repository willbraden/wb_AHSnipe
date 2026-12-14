# Rebuild contracts (step 1)

The data that crosses each boundary in the new design, and nothing about how any part is written. Everything later (core, planner, shell, sync, tests) is built against these. Status: **agreed** (2026-11-29). Commodities only for now.

The new addon is **wb_Trader**, with its own saved data, so it never touches wb_AHSnipe's.

## The shape

```
            observations                      facts
 Game  ─────────────────────▶  Core  ─────────────────────▶  Fact log (saved)
 shell ◀─────────────────────  (pure)                              │
            action + display     ▲                                  │ after play: sync out
                                 │ plan (loaded at login)           ▼
                                 └──────────────────  Planner (PC, between sessions)
                                                         ▲
                                                         │ TSM region data, both machines' facts
```

- **Game shell:** turns game events into observations, carries out the one action the core returns, draws the display. No decisions.
- **Core:** one pure function, `step(state, observation) -> state, action, display, facts`. Same input, same output, anywhere (game, tests, replays).
- **Planner:** runs on the PC between sessions. Facts from both machines plus TSM data in, one plan file out.
- **Sync:** one shared folder. Plans flow out to both machines, fact logs flow in.

Prices are always whole copper. Times are Unix seconds (whole) unless marked `_ms`. Item = numeric item ID.

## 1. Observations (shell to core)

Every observation has `kind` and `t` (time). The core never reads the game itself.

| kind | fields | when |
|---|---|---|
| `press` | `key` (`main`, `sell`, `stay`) | the player presses a bound key |
| `ah_open` / `ah_close` | `tab` (`buy`, `sell`) | the auction house opens, closes or switches tab |
| `screen` | `view` (`favorites`, `commodity`, `sell`, `none`), `item?` | what the AH is showing changed |
| `favorites` | `rows: [{item, min_price, qty}]` | the favorites list loaded |
| `listings` | `item`, `tiers: [{price, qty, mine}]` (cheapest first, up to 40), `full`, `total?` (every unit listed) | a commodity search returned |
| `quote` | `item`, `qty`, `total`, `left?` (seconds the server holds the price, from `GetQuoteDurationRemaining`; ignored if 0 or missing) | the server confirmed a commodity price |
| `buy_result` | `item`, `qty`, `total`, `ok`, `reason?`, `asked?` | a purchase finished (`reason`: `beaten`, `moved`, `expired`, `sold_out`, `no_answer`, `error`). `COMMODITY_PURCHASED` or `COMMODITY_PURCHASE_SUCCEEDED` ends a buy, whichever comes first; when the server gave fewer units than asked, `qty` is what arrived and `asked` what was quoted |
| `queue` | `state` (`queued`, `sent`, `ready`, `busy`) | the AH message queue changed |
| `post_result` | `item`, `slot`, `qty`, `price`, `deposit`, `ok`, `reason?` | an auction post finished |
| `bags` | `items: [{item, count, deposit_each, stacks: [{slot, count}]}]` (`deposit_each`: the deposit per unit for the shortest auction, 2 hours in this client) | bag contents changed (only items the plan knows) |
| `gold` | `copper` | the player's money changed |
| `mail` | `rows: [{mail_id, type (sold, expired), item?, name, qty, gross?, cut?, deposit?, sent}]` | the mailbox was read. The shell makes `mail_id` from sender, subject, item, qty and sent time, so the same mail always gets the same id on any machine. `name` is the item name without a stack count. An expired row whose item gives no count takes `qty` from the subject's "(44)", else 1 (its `mail_id` still uses the count, or 0). With no `item`, the core looks it up in the name cache (only when one id has that name) |
| `tick` | (none) | about 4 times a second while the AH is open, so time-based rules can act |
| `setting` | `name` (`max`), `item`, `value?` | the player typed their own max in the window (no value clears it) |
| `held_back` | `action`, `item?` | the shell's edge check held an action back (nothing was sent), so the core stops waiting for its answer |

A quote the server can't give (sold out) arrives as `buy_result` with `ok = false`, `reason = "sold_out"`; it ends the quote wait. `queue.state` is `busy` when the AH's throttle says it isn't ready, even with nothing queued.

## 2. Actions (core to shell)

At most one per step. The shell carries it out only if it needs a key press and this step came from one.

| kind | fields | needs a key press |
|---|---|---|
| `none` | | no |
| `refresh_favorites` | | no |
| `open_item` | `item` | no |
| `search` | `item` | no |
| `quote` | `item`, `qty` | yes |
| `confirm` | `item`, `qty`, `max_total` | yes |
| `cancel_quote` | `item` | no |
| `post` | `item`, `slot`, `qty`, `price`, `hours` | yes |
| `hold` | `item` | no (sends nothing: skip this item for the rest of the AH visit, e.g. its price is under the floor) |
| `back_to_favorites` | | no |
| `sound` | `name` | no |

The core exports the press-only kinds as `Core.NEEDS_PRESS` so the shell checks the same list.

`confirm` carries `max_total`: the shell refuses it if the server's quote is above it (safety rule 3 checked twice, once in the core and once at the edge).

## 3. Display (core to shell)

One small record, redrawn on every step. The shell draws it and nothing else.

| field | meaning |
|---|---|
| `next` | what the next press will do, in plain words ("Quote 18 Thick Leather at 3s50c") |
| `tone` | `go` (will buy, jump or post), `wait`, `idle` (will refresh), `stop` (blocked) |
| `why` | one line, only for `idle` and `stop` |
| `item?` | the open item: name, effective max, this session's wins and expected profit |
| `chat?` | a row to print: `bought`, `posted`, `failed`, `drop`, `notice`, with its cells |

Because the display comes from the same step that picks the action, the status line and the key cannot disagree.

## 4. Facts (core to fact log)

The only thing saved during play. Append-only. Every fact has:

- `id`: `<machine>:<counter>` (for example `pc:10482`), unique forever. Merging machines = combining logs and dropping repeated IDs.
- `t`, `kind`, and the fields below.

| kind | fields | from |
|---|---|---|
| `session` | `machine`, `addon_version`, `plan_id`, `start` / `end` | AH open and close (gives AH time) |
| `seen` | `item`, `tiers` (others' only, cheapest 20), `total?` (every unit listed, all sellers) | a `listings` observation, at most once per item per 60 s |
| `attempt` | `item`, `qty_asked`, `buy_pct`, `max`, `plan_max`, `live_cap`, `list_age` (seconds old the list was), `exp?`, `arm?` | a `quote` action |
| `bought` / `lost` | `attempt`, `qty`, `total`, `reason?`, `quote_s?` (the server's quote lifetime), `asked?` | a `buy_result`, or a quote let go (`moved` over max, `expired` past its lifetime) |
| `posted` | `item`, `qty`, `price`, `deposit`, `exp?`, `arm?` | a successful `post_result` |
| `sold` | `mail_id`, `item` (or `name` when no id was found), `qty`, `gross`, `cut`, `deposit_back` | a `mail` row, once per `mail_id`. The planner fills a missing `item` in memory from the name cache (`--names`: the addons' saved names, plus TSM's mail names from TradeSkillMaster.lua on the PC for ids the addons never named), else the oldest unmatched earlier post of the ids sharing that name (`factlog.fill_mail_items`) |
| `expired` | `mail_id`, `item` (or `name`), `qty` | a `mail` row, once per `mail_id`; a missing `item` is filled like `sold`. The planner gives old facts with `qty` 0 the "(N)" in their `mail_id`, else 1 |
| `press` | `key`, `action_kind`, `tone` | every press (folded: repeats of the same action within 10 s count up one fact) |
| `setting` | `name`, `item?`, `value` | the player changes something (`max` per item, `stay`) |
| `favorites` | `items` | the favorites list loaded and its items changed (so the planner can suggest stars) |
| `listed` | `rows: [{item, price, qty}]` (each favorite's lowest price and total units listed, yours included) | the favorites list loaded, at most once per 120 s |

What is **not** saved: win rates, Buy % learning, market by hour, missed deals, dips, profit. All are calculated from facts, by the core at login and by the planner offline, with the same code.

**Saved as** `wb_TraderFacts = { machine, counters = { [machine] = n }, rows = { fact, ... } }` (`wb_Trader/facts.lua`). The counter is kept even after rows go, so an id is never reused.

**Size:** a row is dropped only when it is older than 3 days **and** the plan's basis already counts it (its number is at or under `basis.synced[machine]`). Without a fresh plan, nothing is dropped. The full history lives in the synced folder.

**Login:** the core starts from the plan's `basis` (below), then replays this machine's own rows newer than `basis.synced[machine]` through `Core.Account`, the same function the core uses live and the planner uses offline. A buy adds units at what was paid; a sale takes units out at the average cost, once per `mail_id`. This replaces the earlier idea of a `checkpoint` fact: the planner sees every machine, so its basis also covers a buy on the Deck sold from the PC's mailbox.

**Imported history** uses machine names `v1.pc` and `v1.deck` (`tools/import_v1.py`). It adds kinds only the planner reads: `v1_tune` (wins per Buy %), `v1_market`, `v1_dip`, `v1_missed`, `v1_ah_time`, `v1_item_time`. Imported buys carry `src` (`snipe`, `tsm` before the ledger started, `hand` for TSM AH buys that weren't snipes).

## 5. The plan (planner to both machines)

One file, loaded at login. The same file on every machine.

**Header:** `plan_id`, `built` (time), `from_facts_until` (time of the newest fact used), `tsm_as_of`, `version`.

**Basis:** `synced` (`{ [machine] = last fact number counted }`), `costs` (`{ [item] = { units, total } }` held right now, across machines), `mail_seen` (`{ [mail_id] = time }`, last 31 days). Built by `tools/factlog.py`'s `basis()`.

**Global:** `default_max_pct` (of fair, for items without enough data), `margin` (target profit after the cut, starting at 20%), `stale_after_hours` (48), and the guard settings below.

**Per item:**

| field | meaning |
|---|---|
| `fair` | what it really sells for now (recency-weighted own sales, market seen, TSM anchor; crash guard applied) |
| `max` | the most to pay per unit: the player's own max if set, capped by `ceiling`; else `ceiling` |
| `ceiling` | the most any max may be: fair after the cut less the margin, and at most 90% of TSM's sale average. A max typed in game is capped by it too |
| `min_qty` | fewest cheap units worth a quote |
| `buy_pct` | share of cheap units to ask for |
| `list_age` | optional: most seconds old a list may be when quoted, held to 1 to 5 (default 2); older lists are refreshed first |
| `sell_per_day` | units the player sells per day (own data, else region share) |
| `market_per_day` | units the whole region sells per day (TSM region sold/day). Not this realm's pace: don't price posts from it |
| `sell_rate` | this realm's sales per day for pricing posts: the player's own, else 1% of the region's |
| `hold_limit` | most units to hold (about one day of sales); above it, don't buy |
| `priority` | how worth a refresh this item is right now, by hour of day (24 numbers) |
| `sell_hours` | hours of `sell_rate` sales allowed ahead of a post (1: auctions last 2 hours) |
| `floor_margin` | least profit to accept when selling |
| `enabled` | false = never buy (losing items, slow sellers, no price). A max typed in game turns it back on |

**Suggestions:** `suggest.star` (items you made money on in the last 30 days but don't have starred) and `suggest.unstar` (starred items the plan turned off, with why). They're listed in the plan's report; nothing stars or unstars on its own.

**Loop:** `loop.status` and `loop.status_at` (the agents' latest line, from `sync/loop/status.json`) and `loop.exp`, the one running experiment from `sync/loop/experiment.json`: `id`, `name`, `setting` (`buy_pct`, `sell_markup` or `list_age`), `items` or `all`, `arms` (`name`, `value`, `weight`, `tries`, `score`, `p_best`), `leader`, `decided`. Each buy try or post on an item in it uses one arm, picked by weight from a hash of the machine, experiment, plan and a counter that moves only when a try or post is sent, so the window and the key agree. A `list_age` arm counts as a buy try and only changes how fresh a list must be to quote on (scored on units won per try like `buy_pct`). The core holds arms to Buy % 0.10 to 0.95, list age 1 to 5 s and at most 10% over the usual post price, whatever the plan says; the max never changes. The addon shows it under Details. See `LOOP.md`.

## 6. Rules the core enforces live (not in the plan)

These must react within one AH visit, so they run on live observations every step:

1. **Never send while busy:** no action that talks to the AH while `queue` is `queued` or `busy`, a purchase or post is in flight, or a search is waiting.
2. **Spend only on a press:** `quote`, `confirm` and `post` only on a step caused by a `press`.
3. **Never over max:** the effective max is the lowest of the plan's `max`, the live cap below and any setting override. `confirm` only when the quote is at or under it.
4. **Live cap:** never more than 80% of the wall in front of you right now (the first tier of 20+ units above the cheap ones), so a crash mid-session lowers what you'll pay at once.
5. **Leave one:** a buy never takes every cheap unit (bait), except after 400 presses parked on bait.
6. **Hold limit:** no buy that would take holdings above `hold_limit`.
7. **Never sell under the floor:** cost plus `floor_margin`, plus the deposit, after the cut.
8. **Stale plan:** past `stale_after_hours`, maxes shrink toward the live cap and the display says the plan is old.
9. **Win-rate back-off:** if an item's wins this session collapse (under 15% over 8+ attempts), halve its Buy % until the session ends.

Each of these gets a test in the core's test suite. The 2000-press test from the current addon is ported first.

## 7. Sync

GitHub stays the transport (always online, even when the PC is off), behind this folder layout in the repo, so it can be swapped later without touching anything else:

```
sync/
  facts/pc/<date>.jsonl            the PC's facts, one file per UTC day
  facts/deck/<date>.jsonl          the Deck's
  facts/v1.pc/import.jsonl         wb_AHSnipe's history from the PC (one time)
  facts/v1.deck/import.jsonl       ...and from the Deck
  tsm/AppData.lua                  TSM's region prices, from the PC
  plans/latest.json                the newest plan (with its basis)
  plans/report.txt                 the plan as a table, for reading
  scan/<machine>.json              the latest /trader scan from that machine (units and cheapest tiers per item)
```

**Full-market scan.** `/trader scan` (`wb_Trader/scan.lua`) asks for every listing once (`ReplicateItems`), only when the AH is idle and at most every 15 minutes; the shell holds back every other send until it's read. Saved as `wb_TraderScan` = `{ t, machine, listings, read, skipped, items = { [item] = { u = units, a = listings, t = { {price, qty}, ... cheapest 8 } }, sample }`. The sync uploads it and the planner's report lists items with units under 70% of TSM's sale average (`planner.scan_leads`). It changes no plan value.

`rebuild/tools/sync.py` does one whole run on either machine: pull `sync/`, copy new facts out of the saved data, import wb_AHSnipe's saved data again whenever it changed (you may still trade with it), copy TSM prices (PC), rebuild the plan when facts or prices changed or it's 6+ hours old, upload this machine's files in one commit, then, only where wb_Trader is installed, write its `Plan.lua` and `Machine.lua` and update its files from the repo; the tools update themselves too. With `--data-upload` (the schedule passes it) it also runs `tools/upload-data.py` for wb_AHSnipe's files.

- **Each machine uploads only its own files:** its facts, its import, TSM prices (PC only) and a plan it just built. A plan pulled from the other machine is installed, never uploaded back, so the two settle instead of trading commits.
- **Any machine can plan:** the planner reads the PC's TSM prices from `sync/tsm/`, so the Deck keeps a fresh plan when the PC is off.
- **Automatic:** Windows Task Scheduler on the PC and a systemd user timer on the Deck run it every 15 minutes and at login (`sync.py --install-schedule`). The PC's Upload icon and the Deck's updater also run it once, on demand.
- **Safe while playing:** the game reads `Plan.lua` only at login and writes its saved data only on exit or `/reload`, so a sync mid-session takes effect next login.
- **Standard library only:** no installs on either machine. `tools/luadata.py` reads the game's saved files; `factlog.account` is a line-for-line copy of `Core.Account`, and the tests check they agree.

## 8. Moving over from wb_AHSnipe

- **One-time import:** today's ledger (buys, posts, sales, expired), win stats, market samples, dips and missed deals become facts with machine `v1`. The planner learns from them on day one.
- **Maxes:** the player's hand-set maxes are imported as `setting` facts. The planner starts each item's `max` at the lower of the hand max and its own, and moves toward its own as the go-live checks pass.
- **Both installed, one enabled.** Switching is turning one off and the other on.

## Decisions

1. Name: **wb_Trader**.
2. Sync: GitHub, made automatic by a 15-minute schedule on both machines, with the existing one-press upload kept.
3. Plan format in game: a Lua file converted from `plan.json`.
4. Commodities only. Single-item (gear) sniping is not coming over for now.
