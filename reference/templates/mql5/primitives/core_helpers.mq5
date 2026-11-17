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

void ExecuteBuyStop(double price, double riskPercent, double stopLossPercent, string comment)
  {
   double ask = SymbolInfoDouble(_Symbol, SYMBOL_ASK);
   double minimumDistance = MinimumOrderDistance();
   price = NormalizePriceUp(price);
   if(price <= ask || price - ask < minimumDistance)
      return;

   double stopLossFraction = stopLossPercent / 100.0;
   double riskFraction = riskPercent / 100.0;
   double sl = NormalizePriceDown(price * (1.0 - stopLossFraction));
   if(price - sl < minimumDistance)
      return;

   double lots = CalculateLotsByRisk(price - sl, riskFraction);
   if(lots <= 0.0)
      return;

   trade.BuyStop(lots, price, _Symbol, sl, 0.0, ORDER_TIME_DAY, 0, comment);
  }

void ExecuteSellStop(double price, double riskPercent, double stopLossPercent, string comment)
  {
   double bid = SymbolInfoDouble(_Symbol, SYMBOL_BID);
   double minimumDistance = MinimumOrderDistance();
   price = NormalizePriceDown(price);
   if(price >= bid || bid - price < minimumDistance)
      return;

   double stopLossFraction = stopLossPercent / 100.0;
   double riskFraction = riskPercent / 100.0;
   double sl = NormalizePriceUp(price * (1.0 + stopLossFraction));
   if(sl - price < minimumDistance)
      return;

   double lots = CalculateLotsByRisk(sl - price, riskFraction);
   if(lots <= 0.0)
      return;

   trade.SellStop(lots, price, _Symbol, sl, 0.0, ORDER_TIME_DAY, 0, comment);
  }

void ExecuteBuyLimit(double price, double riskPercent, double stopLossPercent, string comment)
  {
   double ask = SymbolInfoDouble(_Symbol, SYMBOL_ASK);
   double minimumDistance = MinimumOrderDistance();
   price = NormalizePriceDown(price);
   if(price >= ask || ask - price < minimumDistance)
      return;

   double stopLossFraction = stopLossPercent / 100.0;
   double riskFraction = riskPercent / 100.0;
   double sl = NormalizePriceDown(price * (1.0 - stopLossFraction));
   if(price - sl < minimumDistance)
      return;

   double lots = CalculateLotsByRisk(price - sl, riskFraction);
   if(lots <= 0.0)
      return;

   trade.BuyLimit(lots, price, _Symbol, sl, 0.0, ORDER_TIME_DAY, 0, comment);
  }

void ExecuteSellLimit(double price, double riskPercent, double stopLossPercent, string comment)
  {
   double bid = SymbolInfoDouble(_Symbol, SYMBOL_BID);
   double minimumDistance = MinimumOrderDistance();
   price = NormalizePriceUp(price);
   if(price <= bid || price - bid < minimumDistance)
      return;

   double stopLossFraction = stopLossPercent / 100.0;
   double riskFraction = riskPercent / 100.0;
   double sl = NormalizePriceUp(price * (1.0 + stopLossFraction));
   if(sl - price < minimumDistance)
      return;

   double lots = CalculateLotsByRisk(sl - price, riskFraction);
   if(lots <= 0.0)
      return;

   trade.SellLimit(lots, price, _Symbol, sl, 0.0, ORDER_TIME_DAY, 0, comment);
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

int CurrentServerMinutes()
  {
   datetime currentTime = TimeTradeServer();
   MqlDateTime timeStruct;
   TimeToStruct(currentTime, timeStruct);
   return timeStruct.hour * 60 + timeStruct.min;
  }

bool IsServerTimeAtOrAfter(int hour, int minute)
  {
   return CurrentServerMinutes() >= hour * 60 + minute;
  }

bool IsServerTimeInWindow(int startHour, int startMinute, int endHour, int endMinute)
  {
   int currentMinutes = CurrentServerMinutes();
   int startMinutes = startHour * 60 + startMinute;
   int endMinutes = endHour * 60 + endMinute;

   if(startMinutes < endMinutes)
      return currentMinutes >= startMinutes && currentMinutes < endMinutes;

   if(startMinutes > endMinutes)
      return currentMinutes >= startMinutes || currentMinutes < endMinutes;

   return false;
  }

bool IsSafeBrokerEntryTime()
  {
   const int entryBufferSeconds = 20 * 60;
   datetime currentTime = TimeTradeServer();
   MqlDateTime currentParts;
   TimeToStruct(currentTime, currentParts);
   int currentSeconds = currentParts.hour * 3600 + currentParts.min * 60 + currentParts.sec;

   for(int dayOffset = 0; dayOffset <= 1; dayOffset++)
     {
      ENUM_DAY_OF_WEEK sessionDay = (ENUM_DAY_OF_WEEK)((currentParts.day_of_week + 7 - dayOffset) % 7);
      for(uint sessionIndex = 0; sessionIndex < 16; sessionIndex++)
        {
         datetime sessionFrom = 0;
         datetime sessionTo = 0;
         if(!SymbolInfoSessionTrade(_Symbol, sessionDay, sessionIndex, sessionFrom, sessionTo))
            break;

         MqlDateTime fromParts;
         MqlDateTime toParts;
         TimeToStruct(sessionFrom, fromParts);
         TimeToStruct(sessionTo, toParts);
         int startSeconds = fromParts.hour * 3600 + fromParts.min * 60 + fromParts.sec;
         int endSeconds = toParts.hour * 3600 + toParts.min * 60 + toParts.sec;

         if(startSeconds == endSeconds)
           {
            if(dayOffset == 0)
               return true;
            continue;
           }

         int durationSeconds = 0;
         int elapsedSeconds = 0;
         if(startSeconds < endSeconds)
           {
            if(dayOffset != 0 || currentSeconds < startSeconds || currentSeconds >= endSeconds)
               continue;
            durationSeconds = endSeconds - startSeconds;
            elapsedSeconds = currentSeconds - startSeconds;
           }
         else
           {
            durationSeconds = 86400 - startSeconds + endSeconds;
            if(dayOffset == 0 && currentSeconds >= startSeconds)
               elapsedSeconds = currentSeconds - startSeconds;
            else if(dayOffset == 1 && currentSeconds < endSeconds)
               elapsedSeconds = 86400 - startSeconds + currentSeconds;
            else
               continue;
           }

         if(durationSeconds > 2 * entryBufferSeconds &&
            elapsedSeconds >= entryBufferSeconds &&
            elapsedSeconds < durationSeconds - entryBufferSeconds)
            return true;
        }
     }

   return false;
  }

datetime ServerDayStart(datetime value)
  {
   MqlDateTime timeStruct;
   TimeToStruct(value, timeStruct);
   timeStruct.hour = 0;
   timeStruct.min = 0;
   timeStruct.sec = 0;
   return StructToTime(timeStruct);
  }

bool ReadLatestCompletedServerSessionRange(int startHour,
                                           int startMinute,
                                           int endHour,
                                           int endMinute,
                                           int maximumBars,
                                           double &sessionHigh,
                                           double &sessionLow,
                                           datetime &sessionStart,
                                           datetime &sessionEnd)
  {
   if(startHour < 0 || startHour > 23 || endHour < 0 || endHour > 23 ||
      startMinute < 0 || startMinute > 59 || endMinute < 0 || endMinute > 59 ||
      maximumBars <= 0)
      return false;

   datetime now = TimeTradeServer();
   datetime today = ServerDayStart(now);
   int startOffset = startHour * 3600 + startMinute * 60;
   int endInclusiveOffset = endHour * 3600 + endMinute * 60;
   int endExclusiveOffset = endInclusiveOffset + 60;
   bool overnight = startOffset > endInclusiveOffset;

   datetime latestStart;
   datetime latestEnd;
   if(!overnight)
     {
      latestStart = today + startOffset;
      latestEnd = today + endExclusiveOffset;
      if(now < latestEnd)
        {
         latestStart -= 86400;
         latestEnd -= 86400;
        }
     }
   else if(now >= today + endExclusiveOffset)
     {
      latestStart = today - 86400 + startOffset;
      latestEnd = today + endExclusiveOffset;
     }
   else
     {
      latestStart = today - 2 * 86400 + startOffset;
      latestEnd = today - 86400 + endExclusiveOffset;
     }

   for(int calendarOffset = 0; calendarOffset < 8; calendarOffset++)
     {
      datetime candidateStart = latestStart - calendarOffset * 86400;
      datetime candidateEnd = latestEnd - calendarOffset * 86400;
      int newestShift = iBarShift(_Symbol, PERIOD_CURRENT, candidateEnd - 1, false);
      int oldestShift = iBarShift(_Symbol, PERIOD_CURRENT, candidateStart, false);
      if(newestShift < 0 || oldestShift < newestShift)
         continue;

      bool found = false;
      double highValue = 0.0;
      double lowValue = 0.0;
      int inspected = 0;
      int firstCompletedShift = MathMax(1, newestShift);
      for(int shift = firstCompletedShift; shift <= oldestShift && inspected < maximumBars; shift++)
        {
         inspected++;
         datetime barTime = iTime(_Symbol, PERIOD_CURRENT, shift);
         if(barTime < candidateStart || barTime >= candidateEnd)
            continue;
         double barHigh = iHigh(_Symbol, PERIOD_CURRENT, shift);
         double barLow = iLow(_Symbol, PERIOD_CURRENT, shift);
         if(barHigh <= 0.0 || barLow <= 0.0)
            continue;
         if(!found)
           {
            highValue = barHigh;
            lowValue = barLow;
            found = true;
           }
         else
           {
            highValue = MathMax(highValue, barHigh);
            lowValue = MathMin(lowValue, barLow);
           }
        }
      if(found)
        {
         sessionHigh = highValue;
         sessionLow = lowValue;
         sessionStart = candidateStart;
         sessionEnd = candidateEnd;
         return true;
        }
     }

   return false;
  }

bool ShouldRunDailySchedule(int hour, int minute, datetime &lastExecution)
  {
   datetime currentTime = TimeTradeServer();
   datetime targetTime = ServerDayStart(currentTime) + hour * 3600 + minute * 60;
   if(currentTime >= targetTime && lastExecution < targetTime)
     {
      lastExecution = currentTime;
      return true;
     }

   return false;
  }
