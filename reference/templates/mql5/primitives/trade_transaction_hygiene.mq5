void OnTradeTransaction(const MqlTradeTransaction& trans, const MqlTradeRequest& request, const MqlTradeResult& result)
  {
   if(trans.type != TRADE_TRANSACTION_DEAL_ADD)
      return;
   if(trans.order == 0)
      return;
   if(HistoryOrderGetInteger(trans.order, ORDER_MAGIC) != Magic)
      return;
   if(HistoryOrderGetString(trans.order, ORDER_COMMENT) != StrategyComment)
      return;

   DeleteStrategyOrders();
  }
