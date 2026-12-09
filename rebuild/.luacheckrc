-- luacheck config for wb_Trader (run: luacheck wb_Trader)
max_line_length = false
globals = {
  "wb_Trader_Machine", "wb_TraderPlan", "wb_TraderFacts", "wb_TraderNames", "wb_TraderSettings",
  "wb_Trader_State", "wb_Trader_Step", "wb_Trader_ScanBags", "wb_Trader_Press", "wb_Trader_SetMax",
  "wb_Trader_Chat", "wb_Trader_Render", "wb_Trader_ShowWindow", "wb_Trader_Used", "wb_Trader_Probe",
  "SLASH_WBTRADER1", "SlashCmdList", "BINDING_HEADER_WBTRADER", "BINDING_NAME_WBTRADER_MAIN",
  "BINDING_NAME_WBTRADER_SELL", "BINDING_NAME_WBTRADER_STAY", "BINDING_NAME_WBTRADER_COVER",
  "wb_Trader_Cover", "wb_Trader_CoverLedger", "wb_TraderScan", "wb_Trader_Scan",
}
read_globals = {
  "C_AuctionHouse", "C_Item", "C_Container", "GetTime", "time", "GetMoney", "DEFAULT_CHAT_FRAME",
  "AuctionHouseFrame", "AuctionHouseFrameDisplayMode", "Enum", "CreateFrame", "ItemLocation", "PlaySound",
  "SOUNDKIT", "GetInboxNumItems", "GetInboxInvoiceInfo", "GetInboxHeaderInfo", "GetInboxItem",
  "AUCTION_EXPIRED_MAIL_SUBJECT", "UIParent", "print", "C_AddOns", "IsAddOnLoaded", "GetMouseFoci", "GetMouseFocus", "C_Texture",
  "GetCVar", "SetCVar", "UnitName", "GetUnitName", "UnitFullName", "GetRealmName",
  "ButtonFrameTemplate_HidePortrait", "ButtonFrameTemplate_HideButtonBar",
}
