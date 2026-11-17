// MetaMind single-strategy execution validation v1.
// Validate the original request without resizing volume or moving stops.
#include <Trade/Trade.mqh>

bool MetaMindSingleReject(MqlTradeResult &result, uint code, string reason)
  {
   ZeroMemory(result);
   result.retcode = code;
   result.comment = reason;
   // Avoid flooding the tester journal when the same signal stays invalid.
   static uint last_code = 0;
   static string last_reason = "";
   static datetime last_time = 0;
   datetime now = TimeCurrent();
   if(code != last_code || reason != last_reason || now - last_time >= 60)
     {
      PrintFormat("MetaMind trade skipped [%u]: %s", code, reason);
      last_code = code;
      last_reason = reason;
      last_time = now;
     }
   return false;
  }

bool MetaMindSingleReducesPosition(const MqlTradeRequest &request)
  {
   if(request.action != TRADE_ACTION_DEAL) return false;
   // Restore the caller's selected position: validation must not change its
   // account view while looking up a netting position or a closing ticket.
   ulong previous = (ulong)PositionGetInteger(POSITION_TICKET);
   bool selected = false;
   if(request.position > 0) selected = PositionSelectByTicket(request.position);
   else if(AccountInfoInteger(ACCOUNT_MARGIN_MODE) != ACCOUNT_MARGIN_MODE_RETAIL_HEDGING)
      selected = PositionSelect(request.symbol);
   bool reducing = selected && PositionGetString(POSITION_SYMBOL) == request.symbol
      && request.volume > 0.0 && request.volume <= PositionGetDouble(POSITION_VOLUME)
      && ((request.type == ORDER_TYPE_BUY && PositionGetInteger(POSITION_TYPE) == POSITION_TYPE_SELL)
       || (request.type == ORDER_TYPE_SELL && PositionGetInteger(POSITION_TYPE) == POSITION_TYPE_BUY));
   if(previous > 0 && !PositionSelectByTicket(previous)) return reducing;
   return reducing;
  }

bool MetaMindSingleUnchanged(const MqlTradeRequest &request)
  {
   if(request.action == TRADE_ACTION_SLTP)
     {
      ulong previous = (ulong)PositionGetInteger(POSITION_TICKET);
      bool selected = request.position > 0 ? PositionSelectByTicket(request.position) : PositionSelect(request.symbol);
      bool unchanged = selected && request.sl == PositionGetDouble(POSITION_SL) && request.tp == PositionGetDouble(POSITION_TP);
      if(previous > 0 && !PositionSelectByTicket(previous)) return unchanged;
      return unchanged;
     }
   if(request.action == TRADE_ACTION_MODIFY)
     {
      ulong previous = (ulong)OrderGetInteger(ORDER_TICKET);
      bool selected = OrderSelect(request.order);
      bool unchanged = selected && request.price == OrderGetDouble(ORDER_PRICE_OPEN)
         && request.sl == OrderGetDouble(ORDER_SL) && request.tp == OrderGetDouble(ORDER_TP)
         && request.stoplimit == OrderGetDouble(ORDER_PRICE_STOPLIMIT)
         && request.type_time == (ENUM_ORDER_TYPE_TIME)OrderGetInteger(ORDER_TYPE_TIME)
         && request.expiration == (datetime)OrderGetInteger(ORDER_TIME_EXPIRATION);
      if(previous > 0 && !OrderSelect(previous)) return unchanged;
      return unchanged;
     }
   return false;
  }

bool MetaMindSinglePreflight(const MqlTradeRequest &request, MqlTradeResult &result)
  {
   // Keep broker validity checks for exits as well, but never let an entry
   // margin gate prevent reducing exposure or cancelling a pending order.
   bool reducing = request.action == TRADE_ACTION_REMOVE || request.action == TRADE_ACTION_CLOSE_BY
      || MetaMindSingleReducesPosition(request);
   if(MetaMindSingleUnchanged(request)) return MetaMindSingleReject(result, TRADE_RETCODE_NO_CHANGES, "No change to order or position");

   // OrderCheck uses actual account state, including existing positions and
   // pending orders. Unlike an isolated OrderCalcMargin estimate, it also
   // validates broker volume, price, stops, filling mode and exposure limits.
   MqlTradeCheckResult check = {};
   bool checked = OrderCheck(request, check);
   if(reducing && check.retcode == TRADE_RETCODE_NO_MONEY) return true;
   if(!checked || (check.retcode != 0 && check.retcode != TRADE_RETCODE_DONE))
      return MetaMindSingleReject(result, check.retcode == 0 ? TRADE_RETCODE_ERROR : check.retcode,
         check.comment == "" ? "Trade request preflight failed" : check.comment);
   if(!reducing && (request.action == TRADE_ACTION_DEAL || request.action == TRADE_ACTION_PENDING) && check.margin_free < 0.0)
      return MetaMindSingleReject(result, TRADE_RETCODE_NO_MONEY, "Insufficient free margin");
   return true;
  }

bool MetaMindSingleOrderSend(const MqlTradeRequest &request, MqlTradeResult &result)
  {
   if(!MetaMindSinglePreflight(request, result)) return false;
   return ::OrderSend(request, result);
  }

bool MetaMindSingleOrderSendAsync(const MqlTradeRequest &request, MqlTradeResult &result)
  {
   if(!MetaMindSinglePreflight(request, result)) return false;
   return ::OrderSendAsync(request, result);
  }

class MetaMindSingleTrade : public CTrade
  {
protected:
   virtual bool OrderSend(const MqlTradeRequest &request, MqlTradeResult &result)
     {
      if(!MetaMindSinglePreflight(request, result)) return false;
      return CTrade::OrderSend(request, result);
     }
  };
