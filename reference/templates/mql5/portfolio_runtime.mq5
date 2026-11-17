// Shared ownership boundary for every portfolio component. Native account APIs
// stay here; component calls are redirected here during assembly.
string TiroPortfolioSymbol(string symbol, string comment) { return symbol; }
ENUM_TIMEFRAMES TiroPortfolioPeriod(ENUM_TIMEFRAMES timeframe) { return timeframe; }
int TiroPortfolioDigits(string symbol, string comment) { return (int)SymbolInfoInteger(symbol, SYMBOL_DIGITS); }
double TiroPortfolioPoint(string symbol, string comment) { return SymbolInfoDouble(symbol, SYMBOL_POINT); }

bool TiroPortfolioSelectedPositionOwned(string symbol, string comment)
  {
   return PositionGetInteger(POSITION_TICKET) > 0
      && PositionGetInteger(POSITION_MAGIC) == PortfolioMagic
      && PositionGetString(POSITION_SYMBOL) == symbol
      && PositionGetString(POSITION_COMMENT) == comment;
  }

bool TiroPortfolioSelectedOrderOwned(string symbol, string comment)
  {
   return OrderGetInteger(ORDER_TICKET) > 0
      && OrderGetInteger(ORDER_MAGIC) == PortfolioMagic
      && OrderGetString(ORDER_SYMBOL) == symbol
      && OrderGetString(ORDER_COMMENT) == comment;
  }

bool TiroPortfolioOwnPosition(ulong ticket, string symbol, string comment)
  { return ticket > 0 && PositionSelectByTicket(ticket) && TiroPortfolioSelectedPositionOwned(symbol, comment); }
bool TiroPortfolioOwnOrder(ulong ticket, string symbol, string comment)
  { return ticket > 0 && OrderSelect(ticket) && TiroPortfolioSelectedOrderOwned(symbol, comment); }

bool TiroPortfolioOwnTransaction(const MqlTradeTransaction &trans, string symbol, string comment)
  {
   return trans.type == TRADE_TRANSACTION_DEAL_ADD && trans.order > 0
      && HistoryOrderGetInteger(trans.order, ORDER_MAGIC) == PortfolioMagic
      && HistoryOrderGetString(trans.order, ORDER_SYMBOL) == symbol
      && HistoryOrderGetString(trans.order, ORDER_COMMENT) == comment;
  }

ulong TiroPortfolioPositionGetTicket(string symbol, string comment, int index)
  {
   if(index < 0) return 0;
   int owned = 0;
   for(int i = 0; i < PositionsTotal(); i++)
     {
      ulong ticket = PositionGetTicket(i);
      if(ticket > 0 && TiroPortfolioSelectedPositionOwned(symbol, comment) && owned++ == index) return ticket;
     }
   return 0;
  }

ulong TiroPortfolioOrderGetTicket(string symbol, string comment, int index)
  {
   if(index < 0) return 0;
   int owned = 0;
   for(int i = 0; i < OrdersTotal(); i++)
     {
      ulong ticket = OrderGetTicket(i);
      if(ticket > 0 && TiroPortfolioSelectedOrderOwned(symbol, comment) && owned++ == index) return ticket;
     }
   return 0;
  }

int TiroPortfolioPositionsTotal(string symbol, string comment)
  {
   ulong previous = (ulong)PositionGetInteger(POSITION_TICKET);
   int count = 0;
   for(int i = 0; i < PositionsTotal(); i++)
      if(PositionGetTicket(i) > 0 && TiroPortfolioSelectedPositionOwned(symbol, comment)) count++;
   if(previous > 0 && !PositionSelectByTicket(previous)) return count;
   return count;
  }

int TiroPortfolioOrdersTotal(string symbol, string comment)
  {
   ulong previous = (ulong)OrderGetInteger(ORDER_TICKET);
   int count = 0;
   for(int i = 0; i < OrdersTotal(); i++)
      if(OrderGetTicket(i) > 0 && TiroPortfolioSelectedOrderOwned(symbol, comment)) count++;
   if(previous > 0 && !OrderSelect(previous)) return count;
   return count;
  }

bool TiroPortfolioPositionSelect(string symbol, string comment, string requested)
  { return requested == symbol && TiroPortfolioPositionGetTicket(symbol, comment, 0) > 0; }
bool TiroPortfolioPositionSelectByTicket(string symbol, string comment, ulong ticket)
  { return TiroPortfolioOwnPosition(ticket, symbol, comment); }
bool TiroPortfolioOrderSelect(string symbol, string comment, ulong ticket)
  { return TiroPortfolioOwnOrder(ticket, symbol, comment); }
string TiroPortfolioPositionGetSymbol(string symbol, string comment, int index)
  { return TiroPortfolioPositionGetTicket(symbol, comment, index) > 0 ? symbol : ""; }

// Getter overloads preserve native signatures while rejecting stale selections
// left by another component, including native bool/property-output overloads.
long TiroPortfolioPositionGetInteger(string s, string c, ENUM_POSITION_PROPERTY_INTEGER p)
  { return TiroPortfolioSelectedPositionOwned(s, c) ? PositionGetInteger(p) : 0; }
bool TiroPortfolioPositionGetInteger(string s, string c, ENUM_POSITION_PROPERTY_INTEGER p, long &v)
  { v = 0; return TiroPortfolioSelectedPositionOwned(s, c) && PositionGetInteger(p, v); }
double TiroPortfolioPositionGetDouble(string s, string c, ENUM_POSITION_PROPERTY_DOUBLE p)
  { return TiroPortfolioSelectedPositionOwned(s, c) ? PositionGetDouble(p) : 0.0; }
bool TiroPortfolioPositionGetDouble(string s, string c, ENUM_POSITION_PROPERTY_DOUBLE p, double &v)
  { v = 0.0; return TiroPortfolioSelectedPositionOwned(s, c) && PositionGetDouble(p, v); }
string TiroPortfolioPositionGetString(string s, string c, ENUM_POSITION_PROPERTY_STRING p)
  { return TiroPortfolioSelectedPositionOwned(s, c) ? PositionGetString(p) : ""; }
bool TiroPortfolioPositionGetString(string s, string c, ENUM_POSITION_PROPERTY_STRING p, string &v)
  { v = ""; return TiroPortfolioSelectedPositionOwned(s, c) && PositionGetString(p, v); }
long TiroPortfolioOrderGetInteger(string s, string c, ENUM_ORDER_PROPERTY_INTEGER p)
  { return TiroPortfolioSelectedOrderOwned(s, c) ? OrderGetInteger(p) : 0; }
bool TiroPortfolioOrderGetInteger(string s, string c, ENUM_ORDER_PROPERTY_INTEGER p, long &v)
  { v = 0; return TiroPortfolioSelectedOrderOwned(s, c) && OrderGetInteger(p, v); }
double TiroPortfolioOrderGetDouble(string s, string c, ENUM_ORDER_PROPERTY_DOUBLE p)
  { return TiroPortfolioSelectedOrderOwned(s, c) ? OrderGetDouble(p) : 0.0; }
bool TiroPortfolioOrderGetDouble(string s, string c, ENUM_ORDER_PROPERTY_DOUBLE p, double &v)
  { v = 0.0; return TiroPortfolioSelectedOrderOwned(s, c) && OrderGetDouble(p, v); }
string TiroPortfolioOrderGetString(string s, string c, ENUM_ORDER_PROPERTY_STRING p)
  { return TiroPortfolioSelectedOrderOwned(s, c) ? OrderGetString(p) : ""; }
bool TiroPortfolioOrderGetString(string s, string c, ENUM_ORDER_PROPERTY_STRING p, string &v)
  { v = ""; return TiroPortfolioSelectedOrderOwned(s, c) && OrderGetString(p, v); }

class TiroPortfolioTrade : public CTrade
  {
private:
   string m_owner_symbol;
   string m_owner_comment;
   bool TiroDeny(MqlTradeResult &result)
     {
      ZeroMemory(result);
      result.retcode = TRADE_RETCODE_INVALID_ORDER;
      result.comment = "Tiro component ownership guard rejected request";
      return false;
     }
public:
   void TiroConfigure(string symbol, string comment)
     {
      m_owner_symbol = symbol;
      m_owner_comment = comment;
      SetExpertMagicNumber(PortfolioMagic);
     }
   void SetExpertMagicNumber(const ulong magic)
     { CTrade::SetExpertMagicNumber(PortfolioMagic); }

   // CTrade's omitted symbol defaults to the attach chart. A component's
   // omitted symbol must instead resolve to its configured trading symbol.
   bool Buy(const double volume, const string symbol=NULL, double price=0.0, const double sl=0.0, const double tp=0.0, const string comment="")
     { return CTrade::Buy(volume, symbol == "" ? m_owner_symbol : symbol, price, sl, tp, comment); }
   bool Sell(const double volume, const string symbol=NULL, double price=0.0, const double sl=0.0, const double tp=0.0, const string comment="")
     { return CTrade::Sell(volume, symbol == "" ? m_owner_symbol : symbol, price, sl, tp, comment); }
   bool BuyStop(const double volume, const double price, const string symbol=NULL, const double sl=0.0, const double tp=0.0, const ENUM_ORDER_TYPE_TIME type_time=ORDER_TIME_GTC, const datetime expiration=0, const string comment="")
     { return CTrade::BuyStop(volume, price, symbol == "" ? m_owner_symbol : symbol, sl, tp, type_time, expiration, comment); }
   bool SellStop(const double volume, const double price, const string symbol=NULL, const double sl=0.0, const double tp=0.0, const ENUM_ORDER_TYPE_TIME type_time=ORDER_TIME_GTC, const datetime expiration=0, const string comment="")
     { return CTrade::SellStop(volume, price, symbol == "" ? m_owner_symbol : symbol, sl, tp, type_time, expiration, comment); }
   bool BuyLimit(const double volume, const double price, const string symbol=NULL, const double sl=0.0, const double tp=0.0, const ENUM_ORDER_TYPE_TIME type_time=ORDER_TIME_GTC, const datetime expiration=0, const string comment="")
     { return CTrade::BuyLimit(volume, price, symbol == "" ? m_owner_symbol : symbol, sl, tp, type_time, expiration, comment); }
   bool SellLimit(const double volume, const double price, const string symbol=NULL, const double sl=0.0, const double tp=0.0, const ENUM_ORDER_TYPE_TIME type_time=ORDER_TIME_GTC, const datetime expiration=0, const string comment="")
     { return CTrade::SellLimit(volume, price, symbol == "" ? m_owner_symbol : symbol, sl, tp, type_time, expiration, comment); }

   // CTrade routes all placement and mutation methods through this virtual
   // method. Check tickets here even when source supplies an arbitrary ticket.
   virtual bool OrderSend(const MqlTradeRequest &request, MqlTradeResult &result)
     {
      if(m_owner_symbol == "" || m_owner_comment == "") return TiroDeny(result);
      MqlTradeRequest scoped = request;
      if(request.action == TRADE_ACTION_DEAL || request.action == TRADE_ACTION_PENDING)
        {
         if(request.symbol != m_owner_symbol) return TiroDeny(result);
         if(request.position > 0 && !TiroPortfolioOwnPosition(request.position, m_owner_symbol, m_owner_comment)) return TiroDeny(result);
         scoped.magic = PortfolioMagic;
         scoped.comment = m_owner_comment;
        }
      else if(request.action == TRADE_ACTION_SLTP || request.action == TRADE_ACTION_CLOSE_BY)
        {
         if(!TiroPortfolioOwnPosition(request.position, m_owner_symbol, m_owner_comment)) return TiroDeny(result);
         if(request.action == TRADE_ACTION_CLOSE_BY && !TiroPortfolioOwnPosition(request.position_by, m_owner_symbol, m_owner_comment)) return TiroDeny(result);
        }
      else if(request.action == TRADE_ACTION_MODIFY || request.action == TRADE_ACTION_REMOVE)
        {
         if(!TiroPortfolioOwnOrder(request.order, m_owner_symbol, m_owner_comment)) return TiroDeny(result);
        }
      else return TiroDeny(result);
      return CTrade::OrderSend(scoped, result);
     }

   // Native symbol overloads can select another strategy's first position.
   // Resolve the symbol within this component, then use the ticket overload.
   bool PositionClose(const ulong ticket, const ulong deviation=ULONG_MAX)
     { if(!TiroPortfolioOwnPosition(ticket, m_owner_symbol, m_owner_comment)) return TiroDeny(m_result); return CTrade::PositionClose(ticket, deviation); }
   bool PositionClose(const string symbol, const ulong deviation=ULONG_MAX)
     { if(symbol != m_owner_symbol) return TiroDeny(m_result); return PositionClose(TiroPortfolioPositionGetTicket(m_owner_symbol, m_owner_comment, 0), deviation); }
   bool PositionModify(const ulong ticket, const double sl, const double tp)
     { if(!TiroPortfolioOwnPosition(ticket, m_owner_symbol, m_owner_comment)) return TiroDeny(m_result); return CTrade::PositionModify(ticket, sl, tp); }
   bool PositionModify(const string symbol, const double sl, const double tp)
     { if(symbol != m_owner_symbol) return TiroDeny(m_result); return PositionModify(TiroPortfolioPositionGetTicket(m_owner_symbol, m_owner_comment, 0), sl, tp); }
   bool PositionClosePartial(const ulong ticket, const double volume, const ulong deviation=ULONG_MAX)
     { if(!TiroPortfolioOwnPosition(ticket, m_owner_symbol, m_owner_comment)) return TiroDeny(m_result); return CTrade::PositionClosePartial(ticket, volume, deviation); }
   bool PositionClosePartial(const string symbol, const double volume, const ulong deviation=ULONG_MAX)
     { if(symbol != m_owner_symbol) return TiroDeny(m_result); return PositionClosePartial(TiroPortfolioPositionGetTicket(m_owner_symbol, m_owner_comment, 0), volume, deviation); }
  };
