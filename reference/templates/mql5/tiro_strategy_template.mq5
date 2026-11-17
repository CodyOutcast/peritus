/*
Strategy ID: STRAT-template
Variant ID: STRAT-template-V1
Strategy Name: TEMPLATE(Variant)_ASSET_TIMEFRAME
Strategy Family: momentum
Intended Asset: XAUUSD
Intended Timeframe: M15
Rule: Trade completed-candle direction without entry filters, then exit when a completed candle reverses the open-position premise.
*/

#include <Trade/Trade.mqh>

CTrade trade;

const int Magic = 1234;
const string StrategyComment = "TEMPLATE";

input double RiskPercent = 1.0;
input double StopLossPercent = 1.0;

datetime lastBarTime = 0;

enum SignalDirection
  {
   SIGNAL_NONE = 0,
   SIGNAL_BUY = 1,
   SIGNAL_SELL = 2
  };

int OnInit()
  {
   if(RiskPercent <= 0.0 || StopLossPercent <= 0.0)
      return INIT_PARAMETERS_INCORRECT;

   trade.SetExpertMagicNumber(Magic);
   return INIT_SUCCEEDED;
  }

void OnTick()
  {
   if(!IsNewBar())
      return;

   if(ShouldExitOnCompletedBar())
     {
      CloseStrategyPositionsAndOrders();
      return;
     }

   if(HasStrategyExposure())
      return;

   SignalDirection signal = GetBackboneSignal();
   if(signal == SIGNAL_NONE)
      return;

   if(!PassesFilters(signal))
      return;

   if(signal == SIGNAL_BUY)
      ExecuteBuyMarket(RiskPercent, StopLossPercent, StrategyComment);
   else if(signal == SIGNAL_SELL)
      ExecuteSellMarket(RiskPercent, StopLossPercent, StrategyComment);
  }

SignalDirection GetBackboneSignal()
  {
   double lastClose = iClose(_Symbol, PERIOD_CURRENT, 1);
   double previousClose = iClose(_Symbol, PERIOD_CURRENT, 2);

   if(lastClose > previousClose)
      return SIGNAL_BUY;

   if(lastClose < previousClose)
      return SIGNAL_SELL;

   return SIGNAL_NONE;
  }

bool PassesFilters(SignalDirection signal)
  {
   return signal != SIGNAL_NONE;
  }

bool ShouldExitOnCompletedBar()
  {
   SignalDirection exitSignal = GetBackboneSignal();
   if(exitSignal == SIGNAL_NONE)
      return false;

   for(int i = PositionsTotal() - 1; i >= 0; i--)
     {
      ulong ticket = PositionGetTicket(i);
      if(ticket <= 0 || PositionGetString(POSITION_SYMBOL) != _Symbol || PositionGetInteger(POSITION_MAGIC) != Magic || PositionGetString(POSITION_COMMENT) != StrategyComment)
         continue;

      long positionType = PositionGetInteger(POSITION_TYPE);
      if(positionType == POSITION_TYPE_BUY && exitSignal == SIGNAL_SELL)
         return true;
      if(positionType == POSITION_TYPE_SELL && exitSignal == SIGNAL_BUY)
         return true;
     }

   return false;
  }

bool IsNewBar()
  {
   datetime currentBarTime = iTime(_Symbol, PERIOD_CURRENT, 0);
   if(lastBarTime == currentBarTime)
      return false;

   lastBarTime = currentBarTime;
   return true;
  }

bool HasStrategyExposure()
  {
   for(int i = PositionsTotal() - 1; i >= 0; i--)
     {
      ulong ticket = PositionGetTicket(i);
      if(ticket > 0 && PositionGetString(POSITION_SYMBOL) == _Symbol && PositionGetInteger(POSITION_MAGIC) == Magic && PositionGetString(POSITION_COMMENT) == StrategyComment)
         return true;
     }

   for(int i = OrdersTotal() - 1; i >= 0; i--)
     {
      ulong ticket = OrderGetTicket(i);
      if(ticket > 0 && OrderGetString(ORDER_SYMBOL) == _Symbol && OrderGetInteger(ORDER_MAGIC) == Magic && OrderGetString(ORDER_COMMENT) == StrategyComment)
         return true;
     }

   return false;
  }

void CloseStrategyPositionsAndOrders()
  {
   CloseStrategyPositions();
   DeleteStrategyOrders();
  }

void CloseStrategyPositions()
  {
   for(int i = PositionsTotal() - 1; i >= 0; i--)
     {
      ulong ticket = PositionGetTicket(i);
      if(ticket > 0 && PositionGetString(POSITION_SYMBOL) == _Symbol && PositionGetInteger(POSITION_MAGIC) == Magic && PositionGetString(POSITION_COMMENT) == StrategyComment)
         trade.PositionClose(ticket);
     }
  }

void DeleteStrategyOrders()
  {
   for(int i = OrdersTotal() - 1; i >= 0; i--)
     {
      ulong ticket = OrderGetTicket(i);
      if(ticket > 0 && OrderGetString(ORDER_SYMBOL) == _Symbol && OrderGetInteger(ORDER_MAGIC) == Magic && OrderGetString(ORDER_COMMENT) == StrategyComment)
         trade.OrderDelete(ticket);
     }
  }

double MinimumOrderDistance()
  {
   long stopsLevel = SymbolInfoInteger(_Symbol, SYMBOL_TRADE_STOPS_LEVEL);
   double pointSize = SymbolInfoDouble(_Symbol, SYMBOL_POINT);
   if(stopsLevel <= 0 || pointSize <= 0.0)
      return 0.0;

   return (double)stopsLevel * pointSize;
  }

double NormalizePriceDown(double price)
  {
   double tickSize = SymbolInfoDouble(_Symbol, SYMBOL_TRADE_TICK_SIZE);
   if(tickSize <= 0.0)
      return NormalizeDouble(price, _Digits);

   return NormalizeDouble(MathFloor(price / tickSize + 1e-9) * tickSize, _Digits);
  }

double NormalizePriceUp(double price)
  {
   double tickSize = SymbolInfoDouble(_Symbol, SYMBOL_TRADE_TICK_SIZE);
   if(tickSize <= 0.0)
      return NormalizeDouble(price, _Digits);

   return NormalizeDouble(MathCeil(price / tickSize - 1e-9) * tickSize, _Digits);
  }

void ExecuteBuyMarket(double riskPercent, double stopLossPercent, string comment)
  {
   double ask = SymbolInfoDouble(_Symbol, SYMBOL_ASK);
   double bid = SymbolInfoDouble(_Symbol, SYMBOL_BID);
   double minimumDistance = MinimumOrderDistance();
   double stopLossFraction = stopLossPercent / 100.0;
   double riskFraction = riskPercent / 100.0;
   double sl = NormalizePriceDown(ask * (1.0 - stopLossFraction));
   if(bid - sl < minimumDistance)
      return;

   double lots = CalculateLotsByRisk(ask - sl, riskFraction);
   if(lots <= 0.0)
      return;

   trade.Buy(lots, _Symbol, ask, sl, 0.0, comment);
  }

void ExecuteSellMarket(double riskPercent, double stopLossPercent, string comment)
  {
   double bid = SymbolInfoDouble(_Symbol, SYMBOL_BID);
   double ask = SymbolInfoDouble(_Symbol, SYMBOL_ASK);
   double minimumDistance = MinimumOrderDistance();
   double stopLossFraction = stopLossPercent / 100.0;
   double riskFraction = riskPercent / 100.0;
   double sl = NormalizePriceUp(bid * (1.0 + stopLossFraction));
   if(sl - ask < minimumDistance)
      return;

   double lots = CalculateLotsByRisk(sl - bid, riskFraction);
   if(lots <= 0.0)
      return;

   trade.Sell(lots, _Symbol, bid, sl, 0.0, comment);
  }

double CalculateLotsByRisk(double stopLossDistance, double riskFraction)
  {
   if(stopLossDistance <= 0.0 || riskFraction <= 0.0)
      return 0.0;

   double riskAmount = AccountInfoDouble(ACCOUNT_BALANCE) * riskFraction;
   double tickSize = SymbolInfoDouble(_Symbol, SYMBOL_TRADE_TICK_SIZE);
   double tickValue = SymbolInfoDouble(_Symbol, SYMBOL_TRADE_TICK_VALUE);
   double lotStep = SymbolInfoDouble(_Symbol, SYMBOL_VOLUME_STEP);
   double minLot = SymbolInfoDouble(_Symbol, SYMBOL_VOLUME_MIN);
   double maxLot = SymbolInfoDouble(_Symbol, SYMBOL_VOLUME_MAX);

   if(tickSize <= 0.0 || tickValue <= 0.0 || lotStep <= 0.0)
      return 0.0;

   double moneyPerLotStep = stopLossDistance / tickSize * tickValue * lotStep;
   if(moneyPerLotStep <= 0.0)
      return 0.0;

   double lots = MathFloor(riskAmount / moneyPerLotStep) * lotStep;
   lots = MathMin(lots, maxLot);
   lots = MathMax(lots, minLot);
   return lots;
  }
