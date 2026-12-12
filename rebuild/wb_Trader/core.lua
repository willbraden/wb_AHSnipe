-- wb_Trader core: one pure step function.
--
--   Core.new(plan, opts)                    -> state
--   Core.step(state, observation)           -> action, display, facts
--
-- No game calls. The game shell turns events into observations, carries out
-- the action, and draws the display. Tests and replays call step() directly.
-- See rebuild/CONTRACTS.md for every observation, action and fact.
--
-- The display is computed by the same decide() that picks the action, so the
-- status line and the key can never disagree.

local _, ns = ...
ns = type(ns) == "table" and ns or {}

local Core = {}

-- Tunables that are rules, not plan values (CONTRACTS.md section 6).
local K = {
  WALL_UNITS = 20,         -- a tier this big is a real wall
  LIVE_CAP = 0.80,         -- never pay more than this share of the wall above the cheap units
  GAP_FULL = 10,           -- this many tiers with no 20% gap anywhere: a crowded market, buy nothing
  LEAVE = 1,               -- cheap units always left behind (bait)
  EMPTY_BACK = 3,          -- refreshes with nothing under max before going back to favorites
  EMPTY_BACK_FAST = 2,     -- ... when nothing was under max since landing
  BAIT_GIVEUP = 400,       -- presses parked on bait before buying it anyway
  STALE_LIST = 10,         -- seconds a list may be quoted from (the quote is the real price check; a buy
                           -- result or a rejected quote marks the list out of date at once, as wb_AHSnipe did)
  QUOTE_FRESH = 2,         -- ...but a quote needs a list this fresh: older ones mostly lost to "price moved"
                           -- (Deck, 2026-11-29: 26% won under 2 s old, 13% at 2 s or more), so refresh first
  QUOTE_TTL = 10,          -- seconds a quote may be confirmed (shorter if the server says so)
  QUOTE_MARGIN = 0.3,      -- a quote with less than this left is treated as run out (the confirm needs time to land)
  GOLD_EVERY = 300,        -- at most one gold fact per character per 5 minutes
  WAIT = 2.5,              -- seconds before a search or quote in flight is given up (answers take ~0.7 s)
  CONFIRM_WAIT = 10,       -- seconds before a confirm in flight counts as no answer
  STALE_SHRINK = 0.90,     -- an old plan's maxes are cut to this share
  BACKOFF_TRIES = 8,       -- session attempts before the win-rate back-off can apply
  BACKOFF_WIN = 0.15,      -- below this win rate, halve the Buy %
  SEEN_EVERY = 60,         -- seconds between "seen" facts for an item
  LISTED_EVERY = 120,      -- seconds between "listed" facts (every favorite's lowest price and units)
  ARM_BUY_MIN = 0.10,      -- experiments: Buy % arms are held to this range, whatever the plan says
  ARM_BUY_MAX = 0.95,
  ARM_MARKUP_MAX = 0.10,   -- experiments: a post can go at most 10% over the usual price
  ARM_AGE_MIN = 1,         -- experiments and plan: a list may be quoted from when 1 to 5 s old
  ARM_AGE_MAX = 5,
  LEFT_CAP_SECS = 60,      -- after leaving a page, its live cap (from the wall seen there) keeps
                           -- the favorites list from jumping back in for this long
  PRESS_FOLD = 10,         -- repeats of the same press outcome within this many seconds fold into one fact
  AH_CUT = 0.05,
  BAIT_UNITS = 20,         -- selling: the cheapest units of others that don't set the price
  SELL_TTL = 10,           -- selling: seconds a searched list is trusted for the first post
  FOLLOW_TTL = 30,         -- selling: seconds later stacks of the same item reuse that price
  SNIPED_BELOW = 0.85,     -- selling: tiers under this share of fair get sniped soon, so they don't set the price
  SELL_HOURS = 1,          -- selling: hours of sales allowed ahead of you (auctions last 2 hours)
  FLOOR_MARGIN = 0.05,     -- selling: default least profit, if the plan gives none
  AUCTION_HOURS = 12,
}
Core.K = K

local function now(st, obs) return obs.t or st.t or 0 end

-- Facts ------------------------------------------------------------------------

local function Fact(st, out, kind, fields)
  st.counter = st.counter + 1
  local f = { id = st.machine .. ":" .. st.counter, t = st.t, kind = kind }
  for k, v in pairs(fields or {}) do f[k] = v end
  out[#out + 1] = f
  return f
end

-- Cost basis -------------------------------------------------------------------
-- One rule for what's held and what it cost, used live, at login (replaying the
-- fact log) and by the planner (over every machine's facts), so all three agree.
-- A buy adds units at what was paid; a sale takes units out at the average cost.
-- A sale is counted once per mail_id, even if two machines saw the same mail.
-- Returns true if the fact changed anything.
-- Recent sniped buys per item, oldest first, for the stock list's average.
local LOTS_MAX = 30
function Core.AddLot(lots, item, qty, total)
  if not (item and qty and qty > 0) then return end
  local l = lots[item] or {}
  l[#l + 1] = { qty = qty, total = total or 0 }
  if #l > LOTS_MAX then table.remove(l, 1) end
  lots[item] = l
end

-- Average paid for the newest `qty` units bought (what you hold, since the oldest sell first).
-- nil when there are no buys on record for it.
function Core.RecentAvg(lots, item, qty)
  local l = lots and lots[item]
  if not l or #l == 0 or not qty or qty <= 0 then return nil end
  local need, units, total = qty, 0, 0
  for i = #l, 1, -1 do
    local take = math.min(need, l[i].qty)
    units, total = units + take, total + take * (l[i].total / l[i].qty)
    need = need - take
    if need <= 0 then break end
  end
  return total / units
end

function Core.Account(costs, mail_seen, f)
  if f.kind == "bought" then
    local c = costs[f.item] or { units = 0, total = 0 }
    c.units, c.total = c.units + (f.qty or 0), c.total + (f.total or 0)
    costs[f.item] = c
    return true
  elseif f.kind == "sold" or f.kind == "expired" then
    if not f.mail_id or mail_seen[f.mail_id] then return false end
    mail_seen[f.mail_id] = f.t or true
    if f.kind == "sold" then
      local c = costs[f.item]
      if c and c.units > 0 then
        local each = c.total / c.units
        local q = math.min(f.qty or 0, c.units)
        c.units, c.total = c.units - q, c.total - q * each
      end
    end
    return true
  end
  return false
end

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

-- Prices and limits ------------------------------------------------------------

-- The plan's entry for an item, with the player's own max applied if they set one.
-- A hand max can lower or raise the plan's max, but never above the plan's ceiling
-- (the model's max and the TSM cap), and it turns a disabled item back on.
local function PlanItem(st, item)
  if not item then return nil end
  local pi = st.plan.items[item]
  local o = st.overrides and st.overrides[item]
  if not o then return pi end
  local copy = {}
  for k, v in pairs(pi or {}) do copy[k] = v end
  copy.max = (pi and pi.ceiling) and math.min(o, pi.ceiling) or o
  copy.enabled = true
  return copy
end

function Core.PlanStale(st)
  local p = st.plan
  return p.built and p.stale_after_hours and (st.t - p.built) > p.stale_after_hours * 3600 or false
end

-- The most to pay per unit for this item, from this list:
-- the plan's max (cut when the plan is old), never above LIVE_CAP of the
-- first real wall priced above the plan's max, and never above LIVE_CAP of the
-- first tier that leaves a 20% gap above the ones before it (the 20% rule: what's
-- bought can be relisted under what's left). Returns max, live cap.
function Core.EffectiveMax(st, item, tiers)
  local pi = PlanItem(st, item)
  if not (pi and pi.enabled ~= false and pi.max) then return nil end
  local m = pi.max
  if Core.PlanStale(st) then m = math.floor(m * K.STALE_SHRINK) end
  local live
  for _, tr in ipairs(tiers or {}) do
    if tr.price > pi.max and tr.qty >= K.WALL_UNITS then
      live = math.floor(tr.price * K.LIVE_CAP)
      break
    end
  end
  -- The 20% gap: the first tier at least 25% over the one below it. A crowded list with no
  -- such gap anywhere leaves nothing to buy; a short one with none leaves the plan max.
  if tiers and #tiers > 0 then
    local gap
    for k = 2, #tiers do
      if tiers[k - 1].price <= tiers[k].price * K.LIVE_CAP then
        gap = math.floor(tiers[k].price * K.LIVE_CAP)
        break
      end
    end
    if not gap and #tiers >= K.GAP_FULL then gap = tiers[1].price - 1 end
    if gap and (not live or gap < live) then live = gap end
  end
  if live and live < m then m = live end
  return m, live
end

local function Holding(st, item) return (st.bags[item] and st.bags[item].count) or 0 end

-- Experiments ------------------------------------------------------------------
-- The plan may carry one running experiment (plan.loop.exp): a setting, its items and
-- 2+ arms with weights. Each buy try (or post) on an item in it uses one arm, picked from a
-- hash of the machine, the experiment, the plan and a counter that only moves when a try or
-- post is sent. So the window and the key always agree on the arm. Arms can only change
-- the Buy %, how fresh a list must be to quote on, or raise a post price, inside the K
-- limits above; never the max.
-- list_age arms count as buy tries (the same counter), so a try is one quote either way.
local SETTING_KIND = { buy_pct = "buy", sell_markup = "sell", list_age = "buy" }

local function Hash(s, n)
  local h = 2166136261
  for i = 1, #s do h = (h * 31 + s:byte(i)) % 4294967296 end
  h = (h + n * 2654435761) % 4294967296
  h = (h * 40503 + 12345) % 4294967296
  h = (h * 40503 + 54321) % 4294967296
  return h / 4294967296
end

local function TestOn(st, item)
  local pi = PlanItem(st, item)
  return pi and pi.test_buy_pct and pi.test_until and (st.t or 0) < pi.test_until
end

function Core.Arm(st, item, kind)
  local e = st.plan.loop and st.plan.loop.exp
  if not (item and e and e.id and e.arms and #e.arms >= 2 and SETTING_KIND[e.setting] == kind) then return nil end
  local inExp = e.all
  for _, i in ipairs(e.items or {}) do if i == item then inExp = true end end
  if not inExp or TestOn(st, item) then return nil end
  local total = 0
  for _, a in ipairs(e.arms) do total = total + math.max(0, tonumber(a.weight) or 1) end
  if total <= 0 then return nil end
  local u = Hash(st.machine .. ":" .. e.id .. ":" .. tostring(st.plan.plan_id), st.exp_n[kind] or 0) * total
  for _, a in ipairs(e.arms) do
    u = u - math.max(0, tonumber(a.weight) or 1)
    if u < 0 then return a end
  end
  return e.arms[#e.arms]
end

function Core.ArmValue(a, kind)
  local v = tonumber(a and a.value) or 0
  if kind == "age" then return math.max(K.ARM_AGE_MIN, math.min(K.ARM_AGE_MAX, v)) end
  if kind == "buy" then return math.max(K.ARM_BUY_MIN, math.min(K.ARM_BUY_MAX, v)) end
  return math.max(0, math.min(K.ARM_MARKUP_MAX, v))
end

-- Returns the Buy % and, when an experiment set it, the arm.
local function BuyPct(st, item)
  local pi = PlanItem(st, item)
  -- A time-limited test from the plan: its % until then, with no back-off.
  if TestOn(st, item) then
    return math.min(pi.test_buy_pct, 0.95)
  end
  local arm = Core.Arm(st, item, "buy")
  if arm and st.plan.loop.exp.setting == "buy_pct" then return Core.ArmValue(arm, "buy"), arm end
  local pct = (pi and pi.buy_pct) or st.plan.default_buy_pct or 0.5
  local s = st.session[item]
  if s and s.tries >= K.BACKOFF_TRIES and s.wins / s.tries < K.BACKOFF_WIN then pct = pct / 2 end
  return math.min(pct, 0.95)
end
Core.BuyPct = BuyPct

-- How old (seconds) a commodity list may be when the core quotes on it, and the arm when an
-- experiment set it. Plan value or arm, held to ARM_AGE_MIN..ARM_AGE_MAX; else QUOTE_FRESH.
local function QuoteFresh(st, item)
  local arm = Core.Arm(st, item, "buy")
  if arm and st.plan.loop.exp.setting == "list_age" then return Core.ArmValue(arm, "age"), arm end
  local pi = PlanItem(st, item)
  if pi and tonumber(pi.list_age) then return Core.ArmValue({ value = pi.list_age }, "age") end
  return K.QUOTE_FRESH
end
Core.QuoteFresh = QuoteFresh

local function Busy(st)
  if st.queue_busy then return "the AH is busy" end
  local f = st.inflight
  if f then
    local limit = f.kind == "confirm" and K.CONFIRM_WAIT or K.WAIT
    if st.t - f.at < limit then return "waiting for the AH" end
  end
end

-- Coins for display text: 41729 -> "4g 17s 29c" (zero parts left out).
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

-- Deciding ---------------------------------------------------------------------
-- decide(st) -> action, display. Pure: reads state, changes nothing.

local function D(next, tone, why) return { next = next, tone = tone, why = why } end

-- The favorite furthest under its max that's worth jumping to, and how far under.
local function BestFavorite(st)
  local best, bestUnder
  for _, r in ipairs(st.favorites or {}) do
    local pi = PlanItem(st, r.item)
    -- An item just left isn't jumped back into until the favorites list is fresh:
    -- the old list may still show its cheap units, already gone or only bait.
    local left = st.left[r.item]
    local skip = left and (st.favorites_t or 0) <= left
    if pi and pi.enabled ~= false and pi.max and r.min_price and not skip then
      local m = Core.EffectiveMax(st, r.item, nil)
      -- The favorites list shows no walls, so a cheap tier the page's live cap rules out
      -- would look like a deal again: use the cap seen there for a while.
      local lc = st.left_cap[r.item]
      if m and lc and st.t - lc.t < K.LEFT_CAP_SECS and lc.m < m then m = lc.m end
      local room = (pi.hold_limit or math.huge) - Holding(st, r.item)
      if m and r.min_price <= m and room > 0 then
        local under = (m - r.min_price) / m
        if not best or under > bestUnder then best, bestUnder = r, under end
      end
    end
  end
  return best, bestUnder
end

local function DecideFavorites(st)
  local best = BestFavorite(st)
  if best then
    return { kind = "open_item", item = best.item },
      D("Jump to " .. Name(st, best.item) .. " at " .. C(best.min_price), "go")
  end
  return { kind = "refresh_favorites" }, D("Refresh favorites", "idle", "Nothing under max")
end

local function DecideCommodity(st)
  local item = st.item
  local pi = PlanItem(st, item)
  if not (pi and pi.enabled ~= false) then
    if st.stay == item then return { kind = "none" }, D("Staying on " .. Name(st, item), "stop", "Not in the plan") end
    return { kind = "back_to_favorites" }, D("Back to favorites", "idle", "Not in the plan")
  end

  -- A quote is back: confirm only at or under max, else cancel.
  local q = st.quote
  if q and q.item == item and q.expires and st.t >= q.expires - K.QUOTE_MARGIN then
    -- The server's hold on this price is over (or nearly): let it go and look again.
    return { kind = "cancel_quote", item = item, reason = "expired" },
      D("Cancel: the quote ran out", "stop", "Quotes last " .. q.left .. " s here")
  end
  if q and q.item == item and st.t - q.t < K.QUOTE_TTL then
    local L = st.listings[item]
    local m = Core.EffectiveMax(st, item, L and L.tiers)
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
  local units, cost = 0, 0
  for _, tr in ipairs(L.tiers) do
    if tr.price <= m then units, cost = units + tr.qty, cost + tr.qty * tr.price else break end
  end

  -- Nothing under max: keep refreshing this item a while, since most wins are new cheap
  -- listings caught on a page you're already watching. Back to favorites after
  -- EMPTY_BACK refreshes (EMPTY_BACK_FAST if nothing was ever under max here), unless Stay.
  if units == 0 then
    -- The plan can keep you longer on pages that earn well per minute (pi.stay).
    local limit = pi.stay or (st.saw_under and K.EMPTY_BACK or K.EMPTY_BACK_FAST)
    if st.stay ~= item and st.empty_presses + 1 >= limit then
      return { kind = "back_to_favorites" }, D("Back to favorites", "idle", "Nothing under " .. C(m))
    end
    return { kind = "search", item = item }, D("Refresh " .. Name(st, item), "idle", "Nothing under " .. C(m))
  end

  local minQty = pi.min_qty or 1
  local giveUp = st.bait_presses + 1 >= K.BAIT_GIVEUP
  if units < minQty and not giveUp then
    return { kind = "search", item = item },
      D("Refresh " .. Name(st, item), "idle", "Only " .. units .. " cheap (bait); buying it in " .. (K.BAIT_GIVEUP - st.bait_presses - 1))
  end

  local room = (pi.hold_limit or math.huge) - Holding(st, item)
  if room <= 0 then
    return { kind = "back_to_favorites" }, D("Back to favorites", "stop", "Holding enough " .. Name(st, item))
  end
  local avgPrice = cost / units
  local afford = st.gold and math.floor(st.gold / avgPrice) or math.huge
  local want
  if units < minQty then
    want = units -- the bait give-up: the one time every cheap unit is bought
  else
    want = math.max(1, math.floor(units * BuyPct(st, item)))
    want = math.min(want, units - K.LEAVE)
  end
  want = math.min(want, room, afford)
  if want < 1 then
    return { kind = "search", item = item }, D("Refresh " .. Name(st, item), "stop", afford < 1 and "Can't afford it" or "Too few to buy")
  end
  if st.t - L.t > QuoteFresh(st, item) then
    return { kind = "search", item = item, fresh_check = true },
      D("Refresh " .. Name(st, item), "idle", units .. " under max; checking they're still there")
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

-- The floor: never sell under cost plus the plan's margin, plus the deposit, after the cut.
function Core.Floor(st, item)
  local cost = CostEach(st, item)
  if not cost then return end
  local pi = PlanItem(st, item) or {}
  local b = st.bags[item]
  local dep = (b and b.deposit_each) or 0
  return math.ceil((cost * (1 + (pi.floor_margin or K.FLOOR_MARGIN)) + dep) / (1 - K.AH_CUT))
end

-- The price to post at, from a fresh list of other sellers' tiers:
-- skip tiers cheap enough to be sniped soon (under SNIPED_BELOW of fair) and the
-- first BAIT_UNITS units, then go 1c under the highest tier that
-- still has at most sell_hours of this realm's sales ahead of it.
function Core.SellPrice(st, item, tiers)
  local pi = PlanItem(st, item) or {}
  if #tiers == 0 then return pi.fair and math.floor(pi.fair), "no one else is selling" end
  -- This realm's sales, not the region's: TSM's sold per day is region-wide, which let
  -- posts sit behind hundreds of units on a 2-hour auction and expire.
  local rate = pi.sell_rate or (pi.market_per_day and pi.market_per_day * 0.01)
  local room = rate and rate * (pi.sell_hours or K.SELL_HOURS) / 24 or 0
  local ahead, pick = 0, nil
  local cheap = pi.fair and pi.fair * K.SNIPED_BELOW
  for k, tr in ipairs(tiers) do
    -- A tier cheap enough to be sniped soon won't block us: skip it and don't count it.
    if not (cheap and tr.price < cheap and k < #tiers) then
      if ahead + tr.qty >= K.BAIT_UNITS or k == #tiers then
        if not pick then pick = k
        elseif rate and ahead <= room then pick = k
        else break end
      end
      ahead = ahead + tr.qty
    end
  end
  local price = tiers[pick].price - 1
  local arm = Core.Arm(st, item, "sell")
  if arm then
    local up = Core.ArmValue(arm, "sell")
    if up > 0 then return math.floor(price * (1 + up)), "test: +" .. math.floor(up * 100 + 0.5) .. "%", arm end
    return price, nil, arm
  end
  -- A markup the loop proved and made the item's normal (plan field), held to the same limit.
  local up = Core.ArmValue({ value = pi.sell_markup }, "sell")
  if up > 0 then return math.floor(price * (1 + up)), nil end
  return price
end

-- Sniped items in the bags (ones with a cost), in the order the player sees them.
local function SellList(st)
  local out = {}
  for item, b in pairs(st.bags) do
    if b.count > 0 and CostEach(st, item) then out[#out + 1] = item end
  end
  -- Most valuable stack first; item id breaks ties so the order is stable.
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
  if not item then return { kind = "none" }, D("Nothing to sell", "idle", "Only sniped items are offered") end
  local s = st.selling
  local L = st.listings[item]
  local ttl = (s.item == item and s.posted > 0) and K.FOLLOW_TTL or K.SELL_TTL
  if not L or st.t - L.t > ttl then
    return { kind = "search", item = item }, D("Search " .. Name(st, item), "idle", st.bags[item].count .. " in your bags")
  end
  local price, why, arm = Core.SellPrice(st, item, L.tiers)
  local floor = Core.Floor(st, item)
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
  return { kind = "post", item = item, slot = sk.slot, qty = qty, price = price, hours = K.AUCTION_HOURS, arm = arm and arm.name },
    D("Post " .. qty .. " " .. Name(st, item) .. " at " .. C(price), "go", why)
end

-- For the window: does what's on screen qualify? Read-only, from the same rules as the
-- decisions above. Commodity page: state "deal" (enough under max to buy), "bait" (some
-- under max, fewer than min qty), "none", "off" (not in the plan) or "unknown" (no list
-- yet), with max, cheapest, units under max and min qty. Favorites: the best deal, if any.
function Core.Deal(st)
  if st.view == "favorites" then
    local best, under = BestFavorite(st)
    if not best then return { view = "favorites", state = "none" } end
    return { view = "favorites", state = "deal", item = best.item, price = best.min_price,
      under = math.floor(under * 100 + 0.5) }
  end
  if st.view ~= "commodity" or not st.item then return nil end
  local item = st.item
  local pi = PlanItem(st, item)
  if not (pi and pi.enabled ~= false and pi.max) then return { view = "commodity", item = item, state = "off" } end
  local L = st.listings[item]
  local tiers = L and L.tiers
  local m = Core.EffectiveMax(st, item, tiers)
  local d = { view = "commodity", item = item, max = m, min_qty = pi.min_qty or 1, units = 0 }
  if not tiers then d.state = "unknown" return d end
  d.cheapest = tiers[1] and tiers[1].price
  for _, tr in ipairs(tiers) do
    if tr.price <= m then d.units = d.units + tr.qty else break end
  end
  d.state = d.units == 0 and "none" or (d.units < d.min_qty and "bait" or "deal")
  -- A list older than QuoteFresh (or marked stale after a buy result) gets re-checked
  -- before any quote, so it isn't a buy yet.
  if d.state == "deal" and st.t - (L.t or 0) > QuoteFresh(st, item) then d.state = "checking" end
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
  st.session[item] = st.session[item] or { tries = 0, wins = 0, units = 0, profit = 0 }
  return st.session[item]
end

local Apply = {}
local GoldFact -- defined with Apply.gold

function Apply.queue(st, obs)
  st.queue_busy = (obs.state == "queued" or obs.state == "busy")
end

function Apply.ah_open(st, obs, out)
  st.ah_open, st.tab = true, obs.tab or "buy"
  st.selling = { done = {}, posted_slots = {}, item = nil, posted = 0 }
  Fact(st, out, "session", { event = "start", machine = st.machine, plan_id = st.plan.plan_id })
end

-- Your units still listed on the AH, by item (OWNED_AUCTIONS_UPDATED, once per visit).
function Apply.owned(st, obs)
  st.owned = obs.items or {}
end

function Apply.ah_close(st, _, out)
  st.ah_open, st.inflight, st.quote, st.queue_busy = false, nil, nil, false
  GoldFact(st, out, true)
  Fact(st, out, "session", { event = "end", machine = st.machine })
end

-- While a page is open, note each time cheap units newly show up on it ("appeared"):
-- how many refreshes and seconds since the last time (or since the first list after
-- landing). The planner uses the gaps, by item and hour, to set how long to stay.
local function Watch(st, item, tiers, out)
  local w = st.watch
  if not (w and w.item == item and st.view == "commodity" and st.item == item) then return end
  local m = Core.EffectiveMax(st, item, tiers)
  local units = 0
  for _, tr in ipairs(tiers) do if m and tr.price <= m then units = units + tr.qty else break end end
  local under = units > 0
  if w.under == nil then
    w.under, w.t, w.n = under, st.t, 0
    return
  end
  w.n = w.n + 1
  if under and not w.under then
    local pi = PlanItem(st, item)
    Fact(st, out, "appeared", { item = item, units = units, bait = units < ((pi and pi.min_qty) or 1),
      refreshes = w.n, secs = math.floor((st.t - w.t) * 10 + 0.5) / 10 })
    w.t, w.n = st.t, 0
  end
  w.under = under
end

function Apply.screen(st, obs)
  local landed = obs.view == "commodity" and obs.item ~= st.item
  st.view, st.item = obs.view, obs.item
  if obs.view == "favorites" then ClearInflight(st, "open_item") end
  if landed then
    st.empty_presses, st.bait_presses, st.saw_under = 0, 0, false
    st.watch = { item = obs.item }
    ClearInflight(st, "open_item")
  end
end

function Apply.favorites(st, obs, out)
  st.favorites, st.favorites_t = obs.rows or {}, st.t
  ClearInflight(st, "refresh_favorites")
  -- Record which items are starred when the set changes, so the planner can suggest stars.
  local ids = {}
  for _, r in ipairs(st.favorites) do ids[#ids + 1] = r.item end
  table.sort(ids)
  local key = table.concat(ids, ",")
  if key ~= st.fav_key then
    st.fav_key = key
    Fact(st, out, "favorites", { items = ids })
  end
  -- Each favorite's lowest price and total units listed, every LISTED_EVERY, so units
  -- listed and units leaving can be followed by hour and by day.
  if #st.favorites > 0 and not (st.listed_at and st.t - st.listed_at < K.LISTED_EVERY) then
    st.listed_at = st.t
    local rows = {}
    for _, r in ipairs(st.favorites) do
      if r.item and r.qty then rows[#rows + 1] = { item = r.item, price = r.min_price, qty = r.qty } end
    end
    if #rows > 0 then Fact(st, out, "listed", { rows = rows }) end
  end
end

-- The player set (or cleared, value = nil) their own max for an item.
function Apply.setting(st, obs, out)
  if obs.name == "max" and obs.item then
    st.overrides[obs.item] = obs.value
    Fact(st, out, "setting", { name = "max", item = obs.item, value = obs.value })
  end
end

function Apply.listings(st, obs, out)
  local tiers = Others(obs.tiers)
  st.listings[obs.item] = { tiers = tiers, t = st.t }
  ClearInflight(st, "search", obs.item)
  ClearInflight(st, "open_item", obs.item)
  local last = st.seen_at[obs.item]
  -- At most one "seen" per item per SEEN_EVERY: the planner samples the market every
  -- 10 minutes, and a fact on every refresh would bloat the saved data.
  if not (last and st.t - last < K.SEEN_EVERY) then
    st.seen_at[obs.item] = st.t
    local keep = {}
    for i = 1, math.min(#tiers, 20) do keep[i] = { price = tiers[i].price, qty = tiers[i].qty } end
    Fact(st, out, "seen", { item = obs.item, tiers = keep, total = obs.total })
  end
  Watch(st, obs.item, tiers, out)
  -- The answer to a 2-second check: if the qualifying units left before a quote could go
  -- out, that's a missed chance that never reached a try, so record it ("gone").
  local fc = st.fresh_check
  if fc and fc.item == obs.item then
    st.fresh_check = nil
    local m = Core.EffectiveMax(st, obs.item, tiers)
    local units = 0
    for _, tr in ipairs(tiers) do if m and tr.price <= m then units = units + tr.qty else break end end
    local pi = PlanItem(st, obs.item)
    if units < ((pi and pi.min_qty) or 1) then
      Fact(st, out, "gone", { item = obs.item, units_before = fc.units, units_now = units })
    end
  end
end

function Apply.quote(st, obs)
  -- left: seconds the server will hold this price (GetQuoteDurationRemaining), when it says.
  local left = type(obs.left) == "number" and obs.left > 0 and obs.left or nil
  st.quote = { item = obs.item, qty = obs.qty, total = obs.total, t = st.t, left = left,
    expires = left and st.t + left or nil }
  ClearInflight(st, "quote", obs.item)
end

function Apply.buy_result(st, obs, out, disp)
  ClearInflight(st, "confirm", obs.item)
  ClearInflight(st, "quote", obs.item) -- a quote the server couldn't give (sold out) ends here too
  -- Whatever the result, the list the buy came from is out of date: refresh before quoting again.
  if obs.item and st.listings[obs.item] then st.listings[obs.item].t = -1e9 end
  local quote_s = st.quote and st.quote.left
  st.quote = nil
  local s = Session(st, obs.item)
  s.tries = s.tries + 1
  local a = st.attempt
  local ref = a and a.id
  st.attempt = nil
  if obs.ok then
    s.wins, s.units = s.wins + 1, s.units + obs.qty
    local pi = PlanItem(st, obs.item)
    local profit = pi and pi.fair and math.floor(obs.qty * pi.fair * (1 - K.AH_CUT) - obs.total + 0.5) or nil
    if profit then s.profit = s.profit + profit; st.session_profit = st.session_profit + profit end
    local b = st.bags[obs.item] or { count = 0, stacks = {} }
    b.count = b.count + obs.qty
    st.bags[obs.item] = b
    Core.Account(st.costs, st.mail_seen,
      Fact(st, out, "bought", { attempt = ref, item = obs.item, qty = obs.qty, total = obs.total, quote_s = quote_s,
        asked = obs.asked }))
    st.flips[obs.item] = true
    Core.AddLot(st.lots, obs.item, obs.qty, obs.total)
    disp.chat = { kind = "bought", item = obs.item, qty = obs.qty, total = obs.total, profit = profit,
      session_total = st.session_profit }
  else
    Fact(st, out, "lost", { attempt = ref, item = obs.item, qty = obs.qty, reason = obs.reason, quote_s = quote_s })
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
function Apply.post_result(st, obs, out, disp)
  ClearInflight(st, "post", obs.item)
  local s = st.selling
  if not obs.ok then
    s.done[obs.item] = "held"
    disp.chat = { kind = "failed", item = obs.item, reason = obs.reason or "post_failed" }
    return
  end
  local pa = st.post_arm
  st.post_arm = nil
  pa = pa and pa.item == obs.item and pa or nil
  Fact(st, out, "posted", { item = obs.item, qty = obs.qty, price = obs.price, deposit = obs.deposit or 0,
    exp = pa and pa.exp, arm = pa and pa.arm })
  local b = st.bags[obs.item]
  if b then
    b.count = math.max(0, b.count - obs.qty)
    if obs.slot then s.posted_slots[obs.slot] = true end
  end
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

-- Mail: sales and expired auctions, each counted once by its mail_id.
-- A sale takes its units out of the cost basis at the average cost.
-- An item id from a mail's item name (without a "(44)" stack count), when exactly one
-- item in the name cache has that name.
function Core.ItemByName(st, name)
  if type(name) ~= "string" then return nil end
  name = name:gsub(" %(%d+%)$", "")
  local found
  for id, n in pairs(st.names or {}) do
    if n == name then
      if found and found ~= id then return nil end
      found = id
    end
  end
  return found
end

function Apply.mail(st, obs, out)
  for _, r in ipairs(obs.rows or {}) do
    if r.mail_id and not st.mail_seen[r.mail_id] then
      local f
      local item = r.item or Core.ItemByName(st, r.name)
      if r.type == "sold" then
        f = { kind = "sold", mail_id = r.mail_id, item = item, qty = r.qty, gross = r.gross, cut = r.cut,
          deposit_back = r.deposit }
      elseif r.type == "expired" then
        f = { kind = "expired", mail_id = r.mail_id, item = item, qty = r.qty }
      end
      -- Still no id: keep the name, so the planner can match it later.
      if f and not item and r.name then f.name = r.name end
      if f then
        f.t = st.t
        Core.Account(st.costs, st.mail_seen, f)
        local kind = f.kind; f.kind = nil; f.t = nil
        Fact(st, out, kind, f)
      end
    end
  end
end

-- Gold on hand, per character, for the gold-over-time chart. A "gold" fact when a
-- character's gold changes, at most one per GOLD_EVERY, plus the last value when the AH
-- closes, so the saved data stays small.
GoldFact = function(st, out, force)
  local g = st.gold_log
  if not (g and g.char and st.gold) or g.copper == st.gold then return end
  if not force and g.t and st.t - g.t < K.GOLD_EVERY then return end
  g.copper, g.t = st.gold, st.t
  Fact(st, out, "gold", { char = g.char, copper = st.gold })
end

function Apply.gold(st, obs, out)
  st.gold = obs.copper
  if obs.char then
    if not (st.gold_log and st.gold_log.char == obs.char) then st.gold_log = { char = obs.char } end
    GoldFact(st, out, st.gold_log.t == nil)
  end
end

-- The shell held an action back at its own edge check (the AH turned busy before the
-- core heard). Nothing was sent, so stop waiting for an answer to it.
function Apply.held_back(st, obs)
  ClearInflight(st, obs.action, obs.item)
  st.fresh_check = nil -- that check never went out
end

function Apply.tick(st, out, disp)
  -- A confirm with no answer counts as lost; other waits simply expire.
  local f = st.inflight
  if f and f.kind == "confirm" and st.t - f.at >= K.CONFIRM_WAIT then
    Apply.buy_result(st, { item = f.item, qty = f.qty, ok = false, reason = "no_answer" }, out, disp)
  elseif f and f.kind ~= "confirm" and st.t - f.at >= K.WAIT then
    st.inflight = nil
  end
end

-- What the key does --------------------------------------------------------------

local function Press(st, obs, out)
  if obs.key == "stay" then
    st.stay = (st.stay == st.item) and nil or st.item
    Fact(st, out, "setting", { name = "stay", value = st.stay })
    return { kind = "none" }
  end
  if obs.key ~= "main" and obs.key ~= "sell" then return { kind = "none" } end
  local action, d = Core.Decide(st, obs.key == "sell" and "sell" or nil)

  -- Counters that the decision depends on move only when the key is pressed.
  if action.kind == "search" and st.view == "commodity" then
    local L = st.listings[st.item]
    local m = L and Core.EffectiveMax(st, st.item, L.tiers)
    local units = 0
    for _, tr in ipairs((L and L.tiers) or {}) do if m and tr.price <= m then units = units + tr.qty end end
    if L and units == 0 then st.empty_presses = st.empty_presses + 1
    elseif L and units > 0 then
      st.saw_under, st.empty_presses = true, 0
      if not action.fresh_check then st.bait_presses = st.bait_presses + 1 end
    end
    if action.fresh_check then st.fresh_check = { item = st.item, units = units } end
  elseif action.kind == "quote" then
    st.saw_under, st.empty_presses, st.bait_presses = true, 0, 0
    local pi = PlanItem(st, action.item)
    local _, live = Core.EffectiveMax(st, action.item, st.listings[action.item].tiers)
    local pct, arm = BuyPct(st, action.item)
    arm = arm or select(2, QuoteFresh(st, action.item))
    st.attempt = Fact(st, out, "attempt", { item = action.item, qty_asked = action.qty, buy_pct = pct,
      max = action.max, plan_max = pi and pi.max, live_cap = live,
      list_age = math.floor((st.t - st.listings[action.item].t) * 100 + 0.5) / 100,
      exp = arm and st.plan.loop.exp.id, arm = arm and arm.name })
    if arm then st.exp_n.buy = (st.exp_n.buy or 0) + 1 end
  elseif action.kind == "back_to_favorites" then
    if st.item then
      st.left[st.item] = st.t
      local L = st.listings[st.item]
      local m, live = Core.EffectiveMax(st, st.item, L and L.tiers)
      st.left_cap[st.item] = live and m and { m = m, t = st.t } or nil
    end
    st.empty_presses, st.bait_presses = 0, 0
  elseif action.kind == "cancel_quote" then
    -- The quote came back over max (someone took the cheap units first), or ran out before
    -- a confirm. It counts as a lost try, and the list it was built from is out of date,
    -- so the next press refreshes.
    local q = st.quote
    st.quote = nil
    local s = Session(st, action.item)
    s.tries = s.tries + 1
    Fact(st, out, "lost", { attempt = st.attempt and st.attempt.id, item = action.item, qty = q and q.qty,
      total = q and q.total, reason = action.reason or "moved", quote_s = q and q.left })
    st.attempt = nil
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
  if action.kind == "post" then
    st.post_arm = action.arm and { item = action.item, exp = st.plan.loop.exp.id, arm = action.arm } or nil
    if action.arm then st.exp_n.sell = (st.exp_n.sell or 0) + 1 end
  end

  if SENDS[action.kind] then
    st.inflight = { kind = action.kind, item = action.item, qty = action.qty, at = st.t }
  end

  -- Fold repeats of the same outcome into one press fact.
  local pf = st.press_fact
  if pf and pf.action_kind == action.kind and st.t - pf.t < K.PRESS_FOLD then
    pf.rep = (pf.rep or 1) + 1
  else
    st.press_fact = Fact(st, out, "press", { key = obs.key, action_kind = action.kind, tone = d.tone })
  end
  return action
end

-- The step -------------------------------------------------------------------------

function Core.new(plan, opts)
  opts = opts or {}
  return {
    plan = plan or { items = {} }, machine = opts.machine or "dev", counter = opts.counter or 0,
    names = opts.names, t = opts.t or 0,
    ah_open = false, view = "none", item = nil, tab = "buy",
    queue_busy = false, inflight = nil, quote = nil, attempt = nil,
    favorites = {}, listings = {}, seen_at = {}, bags = {}, gold = nil,
    session = {}, session_profit = 0,
    costs = opts.costs or {},           -- [item] = { units, total }: cost basis of what's held (from the fact log at login)
    mail_seen = opts.mail_seen or {},   -- mail_ids already counted
    flips = opts.flips or {},           -- [item] = true: bought by sniping at some point (not by hand)
    lots = opts.lots or {},             -- [item] = recent sniped buys { qty, total }, oldest first
    overrides = opts.overrides or {},   -- [item] = the player's own max (from setting facts)
    selling = { done = {}, posted_slots = {}, item = nil, posted = 0 },
    empty_presses = 0, bait_presses = 0, saw_under = false, stay = nil,
    left = {},                          -- [item] = when we went back from it (no jump back until favorites refresh)
    left_cap = {},                      -- [item] = { m, t }: the live-capped max seen when we left it
    exp_n = {},                         -- experiment tries and posts sent this session, by "buy" / "sell"
  }
end

function Core.step(st, obs)
  st.t = math.max(st.t, now(st, obs))
  local out, disp = {}, {}
  local action = { kind = "none" }
  if obs.kind == "press" then
    action = Press(st, obs, out)
  elseif obs.kind == "tick" then
    Apply.tick(st, out, disp)
  elseif Apply[obs.kind] then
    Apply[obs.kind](st, obs, out, disp)
  end
  -- The display always shows what the NEXT press will do.
  local _, d = Core.Decide(st)
  d.chat = disp.chat or st.chat_next
  st.chat_next = nil
  d.item = st.item and {
    item = st.item, max = (Core.EffectiveMax(st, st.item, st.listings[st.item] and st.listings[st.item].tiers)),
    session = st.session[st.item],
  } or nil
  d.stale_plan = Core.PlanStale(st)
  return action, d, out
end

ns.Core = Core
return Core
