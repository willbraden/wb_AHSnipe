# Code for the Builder (best first, one short spec each)

1. Item ids on sale and expired mails (idea 7). 35 sold and 19 expired mails have no item id. When the invoice has no id, match the item name to the item cache (names seen in facts), else to the oldest unmatched post with that name. Write the id into the sale/expired fact; add a test with a name-only mail. Needed so per-item profit and sell-through (used to judge sell_markup) don't undercount.
