# Code for the Builder (best first, one short spec each)

1. Expired qty from the subject (ideas.md 3): shell.lua ScanMail sets qty = count or 0 when GetInboxItem gives no count, so 22 of 44 expired facts this week have qty 0 and sell-through looks better than it is. When count is nil, use the number in the subject ("Runecloth (44)" gives 44), else 1. Keep mail_id exactly as now (it uses count or 0) so mails already logged are not counted twice. In planner.py, fill qty for old expired facts with qty 0 from the same "(N)" in their name if kept, else treat as 1. Add tests in test_shell.py and the planner tests.

2. Rest of idea 7: the name cache filled 15 of 54 id-less mails (data as of 12-05). The other 39 are items wb_AHSnipe/wb_Trader never saw (Arthas' Tears, Ironfeather, Small Glimmering Shard, gear). Pass TSM's names (import_v1.tsm_names on TradeSkillMaster.lua, PC only) into planner --names in sync.py so those get ids too.
