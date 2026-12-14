-- wb_Trader core: one pure step function, live listings only.
--
--   Core.new(opts)                          -> state
--   Core.step(state, observation)           -> action, display
--
-- No game calls. The game shell turns events into observations, carries out
-- the action, and draws the display. Tests call step() directly.
--
-- How it trades, from what's on the AH right now (no plan, no history):
--   * It works on your AH favorites. Once an hour it takes a quick look at each one and
--     notes 80% of its market price (what you'd have to undercut, past a few bait units).
--     In between it only refreshes favorites, and jumps in when an item's cheapest price
--     drops under that: likely bait.
--   * The 20% rule: on an item's page it finds the first tier at least 25% over
--     the one below it (a gap), and pays at most 80% of that tier's price. No gap,
--     nothing to buy. So whatever it buys can be relisted under what's left.
--   * Fewer than BAIT_UNITS cheap units is bait: refresh RETRIES times, then buy it.
--     Otherwise it asks for BUY_PCT of the cheap units, leaving one behind.
--   * A page with nothing to buy gets RETRIES refreshes, then back to favorites.
--   * Selling: 1c under the first BAIT_UNITS of other sellers' units past any
--     cheap (snipeable) tiers, never under what you paid plus the AH cut.
--
-- The display is computed by the same Decide() that picks the action, so the
-- status line and the key can never disagree.

local _, ns = ...
ns = type(ns) == "table" and ns or {}

local Core = {}

local K = {
  LIVE_CAP = 0.80,         -- the 20% rule: never pay more than this share of the tier past the gap
  BAIT_UNITS = 5,          -- fewer cheap units than this is bait (and, for the market price, the units that don't set it)
  RETRIES = 3,             -- refreshes on bait before buying it, and on an empty page before leaving
  BUY_PCT = 0.50,          -- share of the cheap units asked for
  LEAVE = 1,               -- cheap units always left behind (bait), except when buying bait itself
  SWEEP = 3600,            -- seconds between quick looks at each favorite to note its market price
  STALE_LIST = 10,         -- seconds a list may be acted on
  QUOTE_FRESH = 2,         -- ...but a quote needs a list this fresh: older ones mostly lost to "price moved"
  QUOTE_TTL = 10,          -- seconds a quote may be confirmed (shorter if the server says so)
  QUOTE_MARGIN = 0.3,      -- a quote with less than this left is treated as run out
  WAIT = 2.5,              -- seconds before a search or quote in flight is given up
  CONFIRM_WAIT = 10,       -- seconds before a confirm in flight counts as no answer
  BACKOFF_TRIES = 8,       -- session tries before the win-rate back-off can apply
  BACKOFF_WIN = 0.15,      -- below this win rate, halve the share asked for
  AH_CUT = 0.05,
  FLOOR_MARGIN = 0.05,     -- selling: least profit over what you paid
  SELL_TTL = 10,           -- selling: seconds a searched list is trusted for the first post
  FOLLOW_TTL = 30,         -- selling: seconds later stacks of the same item reuse that price
  AUCTION_HOURS = 2,
  SANE_OVER_COST = 3,      -- selling: a price over this many times what you paid looks wrong (a troll listing); hold
}
Core.K = K

-- Reading listings -------------------------------------------------------------

-- Other sellers' tiers only, cheapest first.
local function Others(tiers)
  local out = {}
  for _, tr in ipairs(tiers or {}) do
    local q = tr.qty - (tr.mine or 0)
    if q > 0 then out[#out + 1] = { price = tr.price, qty = q } end
  end
  return out
end

-- The 20% rule from a list: 80% of the first tier at least 25% over the one below it,
-- and the index of that tier. nil when there's no such gap.
-- The gap has to sit right above a small cheap block: the units under it must be fewer
-- than the units past it (total: every unit listed, when known). A jump far down a long,
-- tight list (Mountain Silversage 2026-12-13: thousands at 19s to 36s, then 45s) isn't a
-- deal: everything under it is the market itself.
local function Gap(tiers, total)
  local below = 0
  for k = 2, #(tiers or {}) do
    below = below + tiers[k - 1].qty
    if tiers[k - 1].price <= tiers[k].price * K.LIVE_CAP then
      local past = 0
      if total then past = total - below else for j = k, #tiers do past = past + tiers[j].qty end end
      if below < past then return math.floor(tiers[k].price * K.LIVE_CAP), k end
      return nil
    end
  end
end
Core.Gap = Gap

-- The most to pay per unit for this item from this list. With the player's own max set
-- for the item, never above that either. 0 when there's nothing to buy (no gap).
function Core.EffectiveMax(st, item, tiers, total)
  if not tiers then return nil end
  if total == nil then
    local L = st.listings[item]
    total = L and L.tiers == tiers and L.total or nil
  end
  local m = Gap(tiers, total) or 0
  local o = st.overrides[item]
  if o and o < m then m = o end
  return m
end

local function Holding(st, item) return (st.bags[item] and st.bags[item].count) or 0 end

-- The share of cheap units to ask for: halved when this session keeps losing on the item.
local function BuyPct(st, item)
  local pct = K.BUY_PCT
  local s = st.session[item]
  if s and s.tries >= K.BACKOFF_TRIES and s.wins / s.tries < K.BACKOFF_WIN then pct = pct / 2 end
  return pct
end
Core.BuyPct = BuyPct

local function Busy(st)
  if st.queue_busy then return "the AH is busy" end
  local f = st.inflight
  if f then
    local limit = f.kind == "confirm" and K.CONFIRM_WAIT or K.WAIT
    if st.t - f.at < limit then return "waiting for the AH" end
  end
end

-- Coins for display text: 41729 -> "4g 17s" (zero parts left out).
local function C(c)
  c = math.floor((c or 0) + 0.5)
  local neg = c < 0
  if neg then c = -c end
  local g, s, cp = math.floor(c / 10000), math.floor(c / 100) % 100, c % 100
  local parts = {}
  if g > 0 then parts[#parts + 1] = g .. "g" end
  if s > 0 or (g > 0 and cp > 0) then parts[#parts + 1] = s .. "s" end
  if cp > 0 or #parts == 0 then parts[#parts + 1] = cp .. "c" end
  if g > 0 then parts[3] = nil end
  return (neg and "-" or "") .. table.concat(parts, " ")
end

local function Name(st, item) return (st.names and st.names[item]) or ("item " .. tostring(item)) end

-- Units under a max in a list, and what they cost.
local function Under(tiers, m)
  local units, cost = 0, 0
  for _, tr in ipairs(tiers or {}) do
    if m and tr.price <= m then units, cost = units + tr.qty, cost + tr.qty * tr.price else break end
  end
  return units, cost
end

-- Deciding ---------------------------------------------------------------------
-- decide(st) -> action, display. Pure: reads state, changes nothing.

local function D(next, tone, why) return { next = next, tone = tone, why = why } end

-- Which favorite to open. The favorites list shows only each item's cheapest price, so it
-- goes by the market noted on the item's last look: an item whose cheapest price is now
-- under 80% of it is likely bait (best first). Otherwise the favorite whose last look is
-- over an hour old (never looked at first), for a quick look.
local function BestFavorite(st)
  local best, bestUnder, oldest, oldestT
  for _, r in ipairs(st.favorites or {}) do
    local seen = st.seen[r.item]
    if r.min_price then
      if seen and seen.m and seen.m > 0 and r.min_price <= seen.m and (st.favorites_t or 0) > seen.t then
        local under = (seen.m - r.min_price) / seen.m
        if not best or under > bestUnder then best, bestUnder = r, under end
      end
      local t = seen and seen.t or -math.huge
      if st.t - t >= K.SWEEP and (not oldest or t < oldestT) then oldest, oldestT = r, t end
    end
  end
  if best then return best, "deal", bestUnder end
  if oldest then return oldest, "check" end
end

local function DecideFavorites(st)
  local r, why = BestFavorite(st)
  if r and why == "deal" then
    return { kind = "open_item", item = r.item, why = "deal" }, D("Jump to " .. Name(st, r.item) .. " at " .. C(r.min_price), "go")
  elseif r then
    return { kind = "open_item", item = r.item, why = "check" }, D("Check " .. Name(st, r.item), "idle", "Hourly look at its market price")
  end
  return { kind = "refresh_favorites" }, D("Refresh favorites", "idle", "Watching for bait")
end

local function DecideCommodity(st)
  local item = st.item

  -- A quote is back: confirm only at or under max, else cancel.
  local q = st.quote
  if q and q.item == item and q.expires and st.t >= q.expires - K.QUOTE_MARGIN then
    return { kind = "cancel_quote", item = item, reason = "expired" },
      D("Cancel: the quote ran out", "stop", "Quotes last " .. q.left .. " s here")
  end
  if q and q.item == item and st.t - q.t < K.QUOTE_TTL then
    local m = q.max
    if m and q.total <= q.qty * m then
      return { kind = "confirm", item = item, qty = q.qty, max_total = q.qty * m },
        D("Buy " .. q.qty .. " " .. Name(st, item) .. " for " .. C(q.total), "go")
    end
    return { kind = "cancel_quote", item = item }, D("Cancel: the price moved", "stop", "Quote " .. C(q.total) .. " is over max")
  end

  local L = st.listings[item]
  if not L or st.t - L.t > K.STALE_LIST then
    return { kind = "search", item = item }, D("Refresh " .. Name(st, item), "idle", "Listing is old")
  end

  local m = Core.EffectiveMax(st, item, L.tiers)
  local units, cost = Under(L.tiers, m)

  -- Nothing to buy: refresh RETRIES times (new cheap listings often show up on a page
  -- you're watching), then back to favorites, unless Stay.
  if units == 0 then
    local why = m > 0 and ("Nothing under " .. C(m)) or "No 20% gap"
    if st.stay ~= item and (st.visit == "check" or st.empty_presses + 1 >= K.RETRIES) then
      return { kind = "back_to_favorites" }, D("Back to favorites", "idle", why)
    end
    return { kind = "search", item = item }, D("Refresh " .. Name(st, item), "idle", why)
  end

  -- Bait: a few cheap units. Wait RETRIES refreshes for more, then buy it.
  local giveUp = st.bait_presses + 1 > K.RETRIES
  if units < K.BAIT_UNITS and not giveUp then
    return { kind = "search", item = item },
      D("Refresh " .. Name(st, item), "idle", "Only " .. units .. " cheap (bait); buying it in " .. (K.RETRIES - st.bait_presses))
  end

  local afford = st.gold and math.floor(st.gold / (cost / units)) or math.huge
  local want
  if units < K.BAIT_UNITS then
    want = units
  else
    want = math.max(1, math.floor(units * BuyPct(st, item)))
    want = math.min(want, units - K.LEAVE)
  end
  want = math.min(want, afford)
  if want < 1 then
    return { kind = "search", item = item }, D("Refresh " .. Name(st, item), "stop", afford < 1 and "Can't afford it" or "Too few to buy")
  end
  if st.t - L.t > K.QUOTE_FRESH then
    return { kind = "search", item = item }, D("Refresh " .. Name(st, item), "idle", units .. " under max; checking they're still there")
  end
  return { kind = "quote", item = item, qty = want, max = m },
    D("Quote " .. want .. " " .. Name(st, item) .. " at up to " .. C(m), "go")
end

-- Selling ----------------------------------------------------------------------

-- What a unit cost, on average, from what's still held.
local function CostEach(st, item)
  local c = st.costs[item]
  if c and c.units > 0 then return c.total / c.units end
end
Core.CostEach = CostEach

-- The floor: never sell under cost plus FLOOR_MARGIN, plus the deposit, after the cut.
function Core.Floor(st, item)
  local cost = CostEach(st, item)
  if not cost then return end
  local b = st.bags[item]
  local dep = (b and b.deposit_each) or 0
  return math.ceil((cost * (1 + K.FLOOR_MARGIN) + dep) / (1 - K.AH_CUT))
end

-- The market price: what you'd have to undercut, past a few cheap units under a gap.
-- (The cheap side is skipped only when it's the smaller side, see SellPrice.)
local function Market(tiers)
  if #(tiers or {}) == 0 then return nil end
  local _, gapAt = Gap(tiers)
  local start = 1
  if gapAt then
    local cheap, past = 0, 0
    for k = 1, #tiers do
      if k < gapAt then cheap = cheap + tiers[k].qty else past = past + tiers[k].qty end
    end
    if cheap < past then start = gapAt end
  end
  local ahead = 0
  for k = start, #tiers do
    ahead = ahead + tiers[k].qty
    if ahead >= K.BAIT_UNITS or k == #tiers then return tiers[k].price end
  end
end
Core.Market = Market

-- The price to post at, from a fresh list of other sellers' tiers: skip the cheap units
-- under a gap (snipers take those fast), then 1c under the tier where BAIT_UNITS are reached.
-- The cheap side is skipped only when it's the smaller side: a big cheap block with a few
-- far listings past the gap (a troll at 100x) is the market itself.
function Core.SellPrice(_, _, tiers)
  local m = Market(tiers)
  if not m then return nil, "no one else is selling" end
  return m - 1
end

-- Items you paid for in the bags, most valuable stack first.
local function SellList(st)
  local out = {}
  for item, b in pairs(st.bags) do
    if b.count > 0 and CostEach(st, item) then out[#out + 1] = item end
  end
  local function value(item) return st.bags[item].count * CostEach(st, item) end
  table.sort(out, function(a, b)
    local va, vb = value(a), value(b)
    if va ~= vb then return va > vb end
    return a < b
  end)
  return out
end

local function NextToSell(st)
  local s = st.selling
  if s.item and st.bags[s.item] and st.bags[s.item].count > 0 and not s.done[s.item] then return s.item end
  for _, item in ipairs(SellList(st)) do
    if not s.done[item] then return item end
  end
end

local function NextStack(st, item)
  local b = st.bags[item]
  for _, sk in ipairs((b and b.stacks) or {}) do
    if sk.count > 0 and not st.selling.posted_slots[sk.slot] then return sk end
  end
end

local function DecideSell(st)
  local item = NextToSell(st)
  if not item then return { kind = "none" }, D("Nothing to sell", "idle", "Only items it bought are offered") end
  local s = st.selling
  local L = st.listings[item]
  local ttl = (s.item == item and s.posted > 0) and K.FOLLOW_TTL or K.SELL_TTL
  if not L or st.t - L.t > ttl then
    return { kind = "search", item = item }, D("Search " .. Name(st, item), "idle", st.bags[item].count .. " in your bags")
  end
  local price = Core.SellPrice(st, item, L.tiers)
  local floor = Core.Floor(st, item)
  local cost = CostEach(st, item)
  if price and cost and price > cost * K.SANE_OVER_COST then
    return { kind = "hold", item = item, price = price, floor = floor, cost = cost,
        count = st.bags[item].count, why = "toohigh" },
      D("Hold " .. Name(st, item), "stop", "Price looks wrong: " .. C(price) .. " is over " .. K.SANE_OVER_COST .. "x what you paid")
  end
  if not price or (floor and price < floor) then
    return { kind = "hold", item = item, price = price, floor = floor, cost = CostEach(st, item),
        count = st.bags[item].count, why = price and "under" or "noprice" },
      D("Hold " .. Name(st, item), "stop",
        price and ("Under what you paid: " .. C(price) .. " < " .. C(floor)) or "No price to go by")
  end
  local sk = NextStack(st, item)
  if not sk then return { kind = "hold", item = item, count = st.bags[item].count, why = "nostack" },
    D("Hold " .. Name(st, item), "stop", "No stack to post") end
  -- Everything you hold goes up in one auction from the first stack's slot: in this client
  -- the AH counts the item across all your bags. If it ever takes less, the next press posts the rest.
  local qty = st.bags[item].count
  return { kind = "post", item = item, slot = sk.slot, qty = qty, price = price, hours = K.AUCTION_HOURS },
    D("Post " .. qty .. " " .. Name(st, item) .. " at " .. C(price), "go")
end

-- For the window: does what's on screen qualify? Same rules as the decisions above.
-- Commodity page: "deal", "bait", "none", "checking" or "unknown" (no list yet), with
-- max, cheapest and units under max. Favorites: the item the next press opens, if any.
function Core.Deal(st)
  if st.view == "favorites" then
    local r, why, under = BestFavorite(st)
    if not r or why ~= "deal" then return { view = "favorites", state = "none" } end
    return { view = "favorites", state = "deal", item = r.item, price = r.min_price,
      under = math.floor(under * 100 + 0.5) }
  end
  if st.view ~= "commodity" or not st.item then return nil end
  local item = st.item
  local L = st.listings[item]
  local tiers = L and L.tiers
  local m = Core.EffectiveMax(st, item, tiers)
  local d = { view = "commodity", item = item, max = m, min_qty = K.BAIT_UNITS, units = 0 }
  if not tiers then d.state = "unknown" return d end
  d.cheapest = tiers[1] and tiers[1].price
  d.units = Under(tiers, m)
  d.state = d.units == 0 and "none" or (d.units < K.BAIT_UNITS and "bait" or "deal")
  if d.state == "deal" and st.t - (L.t or 0) > K.QUOTE_FRESH then d.state = "checking" end
  return d
end

function Core.Decide(st, mode)
  if not st.ah_open then return { kind = "none" }, D("Auction house closed", "stop") end
  local busy = Busy(st)
  if busy then return { kind = "none" }, D("Waiting", "wait", busy) end
  if mode == "sell" or st.view == "sell" then return DecideSell(st) end
  if st.view == "favorites" then return DecideFavorites(st) end
  if st.view == "commodity" and st.item then return DecideCommodity(st) end
  return { kind = "none" }, D("Nothing to do here", "idle", "Open favorites or an item")
end

-- Actions that send a request to the AH (and so wait for an answer).
local SENDS = { refresh_favorites = true, search = true, open_item = true, quote = true, confirm = true, post = true }
-- Actions the game only allows on a real key press.
local NEEDS_PRESS = { quote = true, confirm = true, post = true }
Core.NEEDS_PRESS = NEEDS_PRESS

-- Applying observations ----------------------------------------------------------

local function ClearInflight(st, kind, item)
  local f = st.inflight
  if f and f.kind == kind and (item == nil or f.item == item) then st.inflight = nil end
end

local function Session(st, item)
  st.session[item] = st.session[item] or { tries = 0, wins = 0, units = 0 }
  return st.session[item]
end

-- Units held right now: bags plus still listed (once your auctions are known).
local function Held(st, item)
  return Holding(st, item) + ((st.owned and st.owned[item]) or 0)
end

-- A buy adds to the average cost of what's held. Units no longer held (sold) leave at the
-- average first, so the average follows what you hold, with no record of sales needed.
local function AddCost(st, item, qty, total)
  local c = st.costs[item] or { units = 0, total = 0 }
  local held = Held(st, item)
  if c.units > held then
    local each = c.units > 0 and c.total / c.units or 0
    c.units, c.total = held, held * each
  end
  c.units, c.total = c.units + qty, c.total + total
  st.costs[item] = c
end
Core.AddCost = AddCost

local Apply = {}

function Apply.queue(st, obs)
  st.queue_busy = (obs.state == "queued" or obs.state == "busy")
end

function Apply.ah_open(st, obs)
  st.ah_open, st.tab = true, obs.tab or "buy"
  st.selling = { done = {}, posted_slots = {}, item = nil, posted = 0 }
end

-- Your units still listed on the AH, by item (once per visit).
function Apply.owned(st, obs)
  st.owned = obs.items or {}
end

function Apply.ah_close(st)
  st.ah_open, st.inflight, st.quote, st.queue_busy = false, nil, nil, false
end

function Apply.screen(st, obs)
  local landed = obs.view == "commodity" and obs.item ~= st.item
  st.view, st.item = obs.view, obs.item
  if obs.view == "favorites" then ClearInflight(st, "open_item") end
  if landed then
    st.empty_presses, st.bait_presses = 0, 0
    ClearInflight(st, "open_item")
  end
end

function Apply.favorites(st, obs)
  st.favorites, st.favorites_t = obs.rows or {}, st.t
  ClearInflight(st, "refresh_favorites")
end

-- The player set (or cleared, value = nil) their own max for an item.
function Apply.setting(st, obs)
  if obs.name == "max" and obs.item then st.overrides[obs.item] = obs.value end
end

function Apply.listings(st, obs)
  local tiers = Others(obs.tiers)
  local mine = 0
  for _, tr in ipairs(obs.tiers or {}) do mine = mine + (tr.mine or 0) end
  local total = type(obs.total) == "number" and obs.total - mine or nil
  st.listings[obs.item] = { tiers = tiers, t = st.t, total = total }
  local market = Market(tiers)
  st.seen[obs.item] = { m = market and math.floor(market * K.LIVE_CAP) or 0, market = market, t = st.t }
  ClearInflight(st, "search", obs.item)
  ClearInflight(st, "open_item", obs.item)
end

function Apply.quote(st, obs)
  -- left: seconds the server will hold this price, when it says.
  local left = type(obs.left) == "number" and obs.left > 0 and obs.left or nil
  local a = st.asked
  st.quote = { item = obs.item, qty = obs.qty, total = obs.total, t = st.t, left = left,
    expires = left and st.t + left or nil, max = a and a.item == obs.item and a.max or 0 }
  ClearInflight(st, "quote", obs.item)
end

function Apply.buy_result(st, obs, disp)
  ClearInflight(st, "confirm", obs.item)
  ClearInflight(st, "quote", obs.item) -- a quote the server couldn't give (sold out) ends here too
  -- Whatever the result, the list the buy came from is out of date: refresh before quoting again.
  if obs.item and st.listings[obs.item] then st.listings[obs.item].t = -1e9 end
  st.quote, st.asked = nil, nil
  local s = Session(st, obs.item)
  s.tries = s.tries + 1
  if obs.ok then
    s.wins, s.units = s.wins + 1, s.units + obs.qty
    AddCost(st, obs.item, obs.qty, obs.total or 0)
    local b = st.bags[obs.item] or { count = 0, stacks = {} }
    b.count = b.count + obs.qty
    st.bags[obs.item] = b
    st.session_spent = st.session_spent + (obs.total or 0)
    disp.chat = { kind = "bought", item = obs.item, qty = obs.qty, total = obs.total, session_total = st.session_spent }
  else
    disp.chat = { kind = "failed", item = obs.item, reason = obs.reason }
  end
end

function Apply.bags(st, obs)
  st.bags = {}
  for _, b in ipairs(obs.items or {}) do
    st.bags[b.item] = { count = b.count, stacks = b.stacks or {}, deposit_each = b.deposit_each }
  end
  st.selling.posted_slots = {} -- the bags were re-read: slots now hold what's really there
end

-- A post finished. On success the stack leaves the bags; when the item's
-- last stack is up, one chat row gives the total.
function Apply.post_result(st, obs, disp)
  ClearInflight(st, "post", obs.item)
  local s = st.selling
  if not obs.ok then
    s.done[obs.item] = "held"
    disp.chat = { kind = "failed", item = obs.item, reason = obs.reason or "post_failed" }
    return
  end
  local b = st.bags[obs.item]
  if b then
    b.count = math.max(0, b.count - obs.qty)
    if obs.slot then s.posted_slots[obs.slot] = true end
  end
  st.owned = st.owned or {}
  st.owned[obs.item] = (st.owned[obs.item] or 0) + obs.qty
  if s.item ~= obs.item then s.item, s.posted, s.price = obs.item, 0, obs.price end
  s.posted = s.posted + obs.qty
  if not b or b.count == 0 or not NextStack(st, obs.item) then
    s.done[obs.item] = "posted"
    local cost = CostEach(st, obs.item) or 0
    disp.chat = { kind = "posted", item = obs.item, qty = s.posted, price = obs.price,
      profit = math.floor(s.posted * (obs.price * (1 - K.AH_CUT) - cost) + 0.5) }
    s.item, s.posted = nil, 0
  end
end

function Apply.gold(st, obs)
  st.gold = obs.copper
end

-- The shell held an action back at its own edge check (the AH turned busy before the
-- core heard). Nothing was sent, so stop waiting for an answer to it.
function Apply.held_back(st, obs)
  ClearInflight(st, obs.action, obs.item)
end

function Apply.tick(st, disp)
  -- A confirm with no answer counts as lost; other waits simply expire.
  local f = st.inflight
  if f and f.kind == "confirm" and st.t - f.at >= K.CONFIRM_WAIT then
    Apply.buy_result(st, { item = f.item, qty = f.qty, ok = false, reason = "no_answer" }, disp)
  elseif f and f.kind ~= "confirm" and st.t - f.at >= K.WAIT then
    st.inflight = nil
  end
end

-- What the key does --------------------------------------------------------------

local function Press(st, obs)
  if obs.key == "stay" then
    st.stay = (st.stay == st.item) and nil or st.item
    return { kind = "none" }
  end
  if obs.key ~= "main" and obs.key ~= "sell" then return { kind = "none" } end
  local action = Core.Decide(st, obs.key == "sell" and "sell" or nil)

  -- Counters that the decision depends on move only when the key is pressed.
  if action.kind == "search" and st.view == "commodity" then
    local L = st.listings[st.item]
    if L then
      local units = Under(L.tiers, Core.EffectiveMax(st, st.item, L.tiers))
      if units == 0 then st.empty_presses = st.empty_presses + 1
      elseif units < K.BAIT_UNITS then st.empty_presses, st.bait_presses = 0, st.bait_presses + 1
      else st.empty_presses = 0 end
    end
  elseif action.kind == "quote" then
    st.empty_presses, st.bait_presses = 0, 0
    st.asked = { item = action.item, qty = action.qty, max = action.max }
  elseif action.kind == "back_to_favorites" then
    st.empty_presses, st.bait_presses, st.visit = 0, 0, nil
  elseif action.kind == "open_item" then
    st.visit = action.why
  elseif action.kind == "cancel_quote" then
    -- The quote came back over max (someone took the cheap units first), or ran out before
    -- a confirm. It counts as a lost try, and the list it was built from is out of date.
    st.quote, st.asked = nil, nil
    local s = Session(st, action.item)
    s.tries = s.tries + 1
    if st.listings[action.item] then st.listings[action.item].t = -1e9 end
  elseif action.kind == "hold" then
    -- A deliberate hold: say so in chat once per AH visit, and keep it listed in the
    -- window, so it isn't mistaken for a forgotten item and sold by hand at a loss.
    st.selling.done[action.item] = "held"
    st.selling.held = st.selling.held or {}
    if not st.selling.held[action.item] then
      st.selling.held[action.item] = { count = action.count, price = action.price, floor = action.floor, why = action.why }
      st.chat_next = { kind = "held", item = action.item, qty = action.count, price = action.price,
        floor = action.floor, cost = action.cost, why = action.why }
    end
  elseif action.kind == "post" and st.selling.item ~= action.item then
    st.selling.item, st.selling.posted = action.item, 0
  end

  if SENDS[action.kind] then
    st.inflight = { kind = action.kind, item = action.item, qty = action.qty, at = st.t }
  end
  return action
end

-- The step -------------------------------------------------------------------------

function Core.new(opts)
  opts = opts or {}
  return {
    names = opts.names, t = opts.t or 0,
    ah_open = false, view = "none", item = nil, tab = "buy",
    queue_busy = false, inflight = nil, quote = nil, asked = nil,
    favorites = {}, listings = {}, bags = {}, gold = nil,
    seen = opts.seen or {},             -- [item] = { m, market, t }: the last look (saved, so a reload doesn't redo the sweep)
    session = {}, session_spent = 0,
    costs = opts.costs or {},           -- [item] = { units, total }: what's held cost (saved between sessions)
    overrides = opts.overrides or {},   -- [item] = the player's own max (saved between sessions)
    selling = { done = {}, posted_slots = {}, item = nil, posted = 0 },
    empty_presses = 0, bait_presses = 0, stay = nil,
  }
end

function Core.step(st, obs)
  st.t = math.max(st.t, obs.t or st.t or 0)
  local disp = {}
  local action = { kind = "none" }
  if obs.kind == "press" then
    action = Press(st, obs)
  elseif obs.kind == "tick" then
    Apply.tick(st, disp)
  elseif Apply[obs.kind] then
    Apply[obs.kind](st, obs, disp)
  end
  -- The display always shows what the NEXT press will do.
  local _, d = Core.Decide(st)
  d.chat = disp.chat or st.chat_next
  st.chat_next = nil
  d.item = st.item and {
    item = st.item, max = (Core.EffectiveMax(st, st.item, st.listings[st.item] and st.listings[st.item].tiers)),
    session = st.session[st.item],
  } or nil
  return action, d
end

ns.Core = Core
return Core
