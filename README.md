# wb_AHSnipe

A World of Warcraft: Forever addon for fast auction house sniping with the stock AH window. One key refreshes, quotes and buys anything listed under your max price, jumps to deals on your favorites list, and never jams the auction house.

## Features

- **One-button snipe.** Each press does the next step: refresh, quote, confirm, then refresh again after a buy.
- **Stay on an item.** Check **Stay** on the Snipe tab's item card (or `/snipe stay`) and Snipe won't jump back to favorites from that item until you uncheck it.
- **Jump sound.** Plays when Snipe jumps from your favorites into an item that's under your max. Pick the sound (Ping, Coins, Whisper, Raid warning, Soft click, or Say item, which speaks the item name with the game's text to speech) or turn it off on the Setup tab.
- **Profit on every buy.** Each Bought line shows what that buy should make when you resell it (at TSM's sale average, after the AH cut) and your expected gold per hour and total so far this session, counting only time the AH is open.
- **Next press line.** The AH Snipe window says what your next press will do and why: buy, quote, jump to a deal, bait, nothing under max, can't afford, waiting for the server. Green means it will buy or jump, gray means it will refresh, red means something is blocking it.
- **One window, four tabs.** **Snipe** shows the next press and the open item (its max and this session's win rate and profit; hover the name for the rest), or your favorites under max when no item is open. **Sell** shows what the next press sells and the sniped items in your bags. **Setup** holds your defaults, Explore and Check prices. **Buy %** shows win rates. The window follows the AH's own Buy and Sell tabs.
- **Never jams the AH.** It won't send a new request while one is still waiting, so a confirmed purchase can't be knocked out by your next press.
- **Max price per item**, set in AH-style gold, silver and copper boxes (click to select, type, Enter). Items without their own max use your default.
- **Min qty** for commodities. Skips bait listings smaller than this (never less than 2). If you stay parked on bait for 400 presses with no real deal, Snipe buys the bait so you can move on.
- **Buy %.** Each commodity buy asks for this share of the cheap units, so another buyer taking a few doesn't sink your whole purchase. It tops out at 95% and always leaves at least 1 cheap unit on the list.
- **Favorites mode.** On your favorites list, Snipe opens the best deal (furthest under its max). After 10 presses with nothing under max, it goes back to favorites, or after 3 if the cheap units were already gone when it landed (no deal and no bait). Check **Stay** on the item card (or use the keybind) to camp one item.
- **Check prices.** One click checks every favorite automatically and suggests a max at your **Check %** of market (default 70%). If it's been an hour since your last check, opening the AH asks you to check first, and Snipe won't buy until you answer.
- **Explore Buy %.** Tries each Buy % (35 to 85%) 4 times per item, then sticks to the best and tests another only 1 try in 5. With Explore off, each item uses its best automatically (your general Buy % until it has one). The **Buy %** tab shows win rate and tries for each.
- **Real profit and gold per hour.** Follows every snipe until it sells: sale mails (after the AH cut), expired auctions (their deposits count as lost), what you still hold, and how long the AH was open. TSM's records cover history and buys you made by hand. `/snipe profit` shows your real profit, the last 7 days and gold per AH hour, what you're holding, and each item, flagging ones losing money after a week (`lose`) or piling up past 3 days of sales (`stock`). Hover an item's name for its line. `python tools/profit_report.py` shows the same for both machines together, from the data they upload.
- **TSM buy ceiling.** Never pays more than **Max % TSM** (default 90%) of what buyers actually paid across the region (TSM's sale average). Items without their own max use it as their max, so new favorites work right away.
- **Resale gap.** Only buys units at least **Resale gap %** (default 20%) under the next price tier above your max, about where you'd relist them.
- **Works without TSM (Steam Deck).** Each update carries a snapshot of TSM's sale averages and sold per day, plus your PC's max prices, so the buy ceiling and Sold/day work on a machine without TSM. Your PC's maxes are copied in once per new snapshot.
- **Sold per day (TSM).** If you use TSM with its desktop app, Snipe skips items that sell fewer than **Sold/day** across the region (default 200, Setup tab, 0 turns it off). Items TSM has no number for aren't blocked.
- **Market price by hour.** Every time an item's listings load, its market price is noted by hour of day (at most every 10 minutes per item). Hover an item's name on the Snipe tab for the market now as a % of usual and, once it has 4 hours of data, the cheapest and priciest hours. `/snipe market` lists every item; the CSV export adds `market.csv` for charts.
- **One-button selling.** On the AH's Sell tab, or with the Sell tab picked in the Snipe window, the Snipe key sells what you sniped (there's also a separate Sell keybind): one press searches the item, then each press posts one of its stacks at that price. The price skips tiny bait listings, aims to sell within about 3 hours (from TSM sold/day), and never goes under what you paid plus 5% after the cut and deposit. Under that, the item is held and the next press moves on.
- **Bought vs selling.** On the AH's Sell tab, shows what you paid for that item (this session and all-time average), the price you're posting at after the 5% AH cut, and your profit per unit and in total.
- **Green prices** in the native AH lists for anything at or under your max, plus `-32%` / `+40%` badges on favorites that moved 25% or more between refreshes and a `no max` tag on favorites without a max.
- **Its own "AH Snipe" chat tab** with table-style results: buys with expected profit, the session's rate per hour and total; failures with the reason (grayed out); and favorites whose price drops under your max. Columns line up exactly with the bundled monospace font (JetBrains Mono); `/snipe tab` sends messages back to your main chat.
- **Session log** of every press, search, quote and purchase, plus a saved list of bait listings.

## Install

Copy the `wb_AHSnipe` folder into:

```
World of Warcraft\_forever_\Interface\AddOns\
```

Restart the game (new files such as the font are only picked up on a full restart).

### Steam Deck / Linux

From Desktop Mode, in Konsole:

```
curl -fsSL https://raw.githubusercontent.com/willbraden/wb_AHSnipe/main/tools/install-steamdeck.sh | bash
```

It finds your `World of Warcraft/_forever_` folder (Steam Proton prefix, SD card, Heroic or Lutris), downloads the latest version and installs it. It remembers the folder and adds an **Update AH Snipe** icon to your desktop: double-click it to update, or right-click it > Add to Steam to update from Game Mode (it runs without a window there). Each update stamps the install time; the AH Snipe chat tab shows "Installed: <time>" at login (or `/snipe version`), and the full output is in `~/.config/wb_AHSnipe/last-update.log`. If it can't find WoW, pass the folder: `bash install-steamdeck.sh "/path/to/World of Warcraft/_forever_"`.

### Uploading your data to GitHub (optional)

Both machines can upload their saved data to `data/deck/` and `data/pc/` in this repo, so it can be analyzed (and the Deck's snapshot rebuilt) even when the PC is off. **This repo is public, so those files are too.** One script does it on both: `tools/upload-data.py`. It sends only files that changed, in one commit.

- **Deck:** the updater runs it after each update. It uploads Snipe's saved data.
- **PC:** double-click **Upload AH data** (`tools/upload-ah-data.bat`, needs Python 3 from the Microsoft Store). It uploads Snipe's saved data, TSM's saved data and TSM's region prices (`AppData.lua`).

Exit WoW first: the game only writes its saved data when it closes.

Each machine needs a GitHub token: on github.com, Settings > Developer settings > Fine-grained tokens, for this repo only, with **Contents: Read and write** (one token can serve both). The first upload asks for it and saves it:
- Deck: run **Update AH Snipe** from Desktop Mode and paste it in the window with Ctrl+Shift+V. Saved to `~/.config/wb_AHSnipe/github-token`.
- PC: double-click **Upload AH data** and paste it. Saved to `%APPDATA%\wb_AHSnipe\github-token`.

## Setup

1. In Keybindings, under **wb_AH Snipe**, bind:
   - **Snipe (one button: refresh, quote, buy)**
   - **Refresh favorites**
   - Optional: **Sell next sniped item** (sells from any AH tab), **Refresh AH**, **Check prices**, **Toggle Stay on the open item**
2. Open the AH. In the AH Snipe window to the right, set a default max on the **Setup** tab, or click into an item and set its own max on the **Snipe** tab.
3. Spam the Snipe key.

Macros, if you prefer:

```
/run wb_AHSnipe_Buy()
/run wb_AHSnipe_Refresh()
/run wb_AHSnipe_Favorites()
/run wb_AHSnipe_Check()
/run wb_AHSnipe_SellPress()   -- sell the next sniped item
/run wb_AHSnipe_ToggleRoam()   -- toggles Stay on the open item
```

## Commands

| Command | What it does |
| --- | --- |
| `/snipe max <gold>` | Max for the open item, or your default if none is open |
| `/snipe default <gold>` | Default max for items without their own |
| `/snipe clear` | Remove the open item's max |
| `/snipe stay` | Stay on the open item (or stop staying) |
| `/snipe profit` | Real profit: total, last 7 days, gold per AH hour, what you're holding, and each item's profit with flags for losers and overstock |
| `/snipe model` | Preview of the price model: your max next to the max it would set, from TSM and your own sales |
| `/snipe market` | Each item's market now vs usual, and its cheapest and priciest hours |
| `/snipe tune` | Open the Buy % tab |
| `/snipe explore` | Turn Explore Buy % on or off |
| `/snipe version` | Show when this copy was installed |
| `/snipe stats` | Win rate, units and average price per item this session (`/snipe stats all` for all-time) |
| `/snipe status` | Show whether the AH is ready |
| `/snipe mono` | Turn the monospace chat font on or off |
| `/snipe tab` | Use the AH Snipe chat tab, or your main chat |
| `/snipe log` | Log size. `clear`, `on`, `off` |

## Log and CSV export

The log saves to `WTF\Account\<ACCOUNT>\SavedVariables\wb_AHSnipe.lua` on `/reload` or logout.

`tools/export.py` turns it into CSV files next to the script (needs Python and `pip install lupa`):

```
python tools/export.py "<path to>/wb_AHSnipe.lua"
```

- `purchases.csv`: every buy attempt with price, max, timing and result
- `deals.csv`: favorites dips at or under your max, and whether you bought
- `bait.csv`: bait listings seen, with the next real price
- `prices.csv`: Check prices results
- `winrates.csv`: win rate by item, Buy %, hour and weekday
- `market.csv`: each item's market price over time
- `profit.csv`, `profit_items.csv`, `profit_daily.csv`: realized profit from TSM's records (needs `TradeSkillMaster.lua` next to `wb_AHSnipe.lua`)
- `dips.csv`: thin dips (a few cheap units, then a 15%+ jump to a wall), with the profit from buying and relisting them

Running it again only adds new rows.

## Notes

- Commodities (herbs, ore, cloth) take two presses to buy: one for the server's price quote, one to confirm. Blizzard requires a separate key press for each.
- Every action needs a real key press. The addon never buys on its own.
- JetBrains Mono is free to redistribute under the SIL Open Font License; see `fonts/JetBrainsMono-OFL.txt`.
