# Ideas not yet tried (best first)

1. Runecloth is drying up for every arm: profit per try 9.8s (12-04, 47%) to 7.9s (12-07, 50%) to 3.1s (12-08 00-04 UTC, 50%, 320 tries), win 9%, 1.2 units/try. 35% and 66% fell the same way, so it is competition, not the arm. Spread presses to other items (next idea) and judge e1 on same-day pairs only.
2. e1 only tests Runecloth: 1234 of 1252 e1 tries this week are Runecloth, Thick Leather 38 tries all week (107 the week before), Wool 0. Next test should pick items that get tries: Silk 187, Mageweave 127, Thorium Ore 26 (65% win, 19.1s/try at 50%).
3. Quote size per item, not one answer: same-day 12-05 Runecloth 95% made 5.3s/try (72 tries) vs 47.5% 8.3s (213), so 95% loses on Runecloth. Silk 95% 4.5s/try (113) vs 33% 2.0s (71) and Mageweave 95% 13.8s (103) vs 35% 4.0s (21) win. Test Silk and Mageweave at 80% vs 95%.
4. Cut Runecloth fair and max as the wall falls: cheapest 20+ tier 510c (12-01) to 440c (12-08), -14%; plan fair still 488c, realized 470c (12-07). Max 337c, paid 195c a unit, so margin is safe but fair overstates profit per try.
5. Seller fix (be5a6ed) works: Mageweave expired 191 on 12-06 at posts near 600c, then 12-07 posts at 514c sold all 82; Runecloth sell-through 98% (5043 sold, 90 expired). Test sell_markup +3% on Runecloth and Silk (95% sell-through), not Mageweave (77%).
6. "moved" losses keep leading "beaten": 232 vs 154 on 12-08, 267 vs 224 on 12-07, with average list age already 0.33 to 0.43 s. A shorter list age has little room; look at what moves (bait share of appeared units is 65%: 298 of 458 on 12-08).
7. Thick Leather smaller quotes: 25% won 6.4 units/try (12 tries) vs 50% 4.2 (69) and 95% 0.8 (23, 2.2s/try). Few tries this week (38), so it needs more presses on it first.
8. Star Wool Cloth: made 36g 97s in 30 days, 454 held, 0 tries again this week. Solid Stone (10g 25s) and Copper Ore (5g 44s) also flagged worth starring.
9. Cut max or unstar losers: item 273050 -1g 11s over 14 days, Golden Pearl -2g 35s, item 279964 -9s, Strange Dust -15s, item 3820 losing.
10. Undercut harder on slow sellers: Cerulean Dye 33% sell-through (10 sold, 20 expired) though it sells at 139% of fair; Dark Iron Ale Mug 33%.
11. List age is mostly solved: average list age at quote 0.33 to 0.43 s every day this week. A list_age test would move few tries; low priority.
12. Stay longer where cheap units keep reappearing: 30.8 per minute watched at 12:00 vs 4 to 9.6 in other hours.
13. Post before the evening peak: hold posts until 5 to 7pm (units leave 1.5x faster at 8 to 9pm).
14. Halve hold limits while an item's price is falling (Thick Leather, Runecloth wall -14% this week).
15. Give up on bait after 150 presses instead of 400.
