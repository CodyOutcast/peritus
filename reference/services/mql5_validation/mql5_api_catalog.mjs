export const MQL5_API_CATALOG = {
  ArraySort: {
    url: "https://www.mql5.com/en/docs/array/arraysort",
    returns: "bool",
    parameters: [parameter("array", "void&[]", ["array"])],
    notes: "MQL5 ArraySort accepts only the numeric array and sorts the entire array ascending. For a subset, copy the required elements to a separate array first; preserve descending intent explicitly instead of silently dropping arguments."
  },
  iBands: {
    url: "https://www.mql5.com/en/docs/indicators/ibands",
    returns: "int",
    buffers: { 0: "BASE_LINE", 1: "UPPER_BAND", 2: "LOWER_BAND" },
    parameters: [
      parameter("symbol", "string", ["symbol"]),
      parameter("period", "ENUM_TIMEFRAMES", ["period", "timeframe"]),
      parameter("bands_period", "int", ["period", "bandsperiod", "bbperiod"]),
      parameter("bands_shift", "int", ["shift", "bandsshift", "bbshift"]),
      parameter("deviation", "double", ["deviation", "deviations", "stddev", "standarddeviation"]),
      parameter("applied_price", "ENUM_APPLIED_PRICE", ["price", "appliedprice"])
    ]
  },
  iMA: {
    url: "https://www.mql5.com/en/docs/indicators/ima",
    returns: "int",
    buffers: { 0: "MAIN_LINE" },
    parameters: [
      parameter("symbol", "string", ["symbol"]),
      parameter("period", "ENUM_TIMEFRAMES", ["period", "timeframe"]),
      parameter("ma_period", "int", ["maperiod", "period", "length"]),
      parameter("ma_shift", "int", ["mashift", "shift"]),
      parameter("ma_method", "ENUM_MA_METHOD", ["method", "mamethod"]),
      parameter("applied_price", "ENUM_APPLIED_PRICE", ["price", "appliedprice"])
    ]
  },
  iATR: indicatorPeriodSignature("https://www.mql5.com/en/docs/indicators/iatr", "ma_period", ["atrperiod", "period", "length"]),
  iADX: indicatorPeriodSignature("https://www.mql5.com/en/docs/indicators/iadx", "adx_period", ["adxperiod", "period", "length"], {
    0: "MAIN_LINE",
    1: "PLUSDI_LINE",
    2: "MINUSDI_LINE"
  }),
  iRSI: {
    url: "https://www.mql5.com/en/docs/indicators/irsi",
    returns: "int",
    buffers: { 0: "MAIN_LINE" },
    parameters: [
      parameter("symbol", "string", ["symbol"]),
      parameter("period", "ENUM_TIMEFRAMES", ["period", "timeframe"]),
      parameter("ma_period", "int", ["rsiperiod", "period", "length"]),
      parameter("applied_price", "ENUM_APPLIED_PRICE", ["price", "appliedprice"])
    ]
  },
  iCCI: appliedPriceIndicatorSignature("https://www.mql5.com/en/docs/indicators/icci", "ma_period", ["cciperiod", "period", "length"]),
  iMomentum: appliedPriceIndicatorSignature("https://www.mql5.com/en/docs/indicators/imomentum", "mom_period", ["momentumperiod", "period", "length"]),
  iWPR: indicatorPeriodSignature("https://www.mql5.com/en/docs/indicators/iwpr", "calc_period", ["wprperiod", "period", "length"]),
  iStdDev: {
    url: "https://www.mql5.com/en/docs/indicators/istddev",
    returns: "int",
    buffers: { 0: "MAIN_LINE" },
    parameters: [
      parameter("symbol", "string", ["symbol"]),
      parameter("period", "ENUM_TIMEFRAMES", ["period", "timeframe"]),
      parameter("ma_period", "int", ["stddevperiod", "period", "length"]),
      parameter("ma_shift", "int", ["shift", "mashift"]),
      parameter("ma_method", "ENUM_MA_METHOD", ["method", "mamethod"]),
      parameter("applied_price", "ENUM_APPLIED_PRICE", ["price", "appliedprice"])
    ]
  },
  iMACD: {
    url: "https://www.mql5.com/en/docs/indicators/imacd",
    returns: "int",
    buffers: { 0: "MAIN_LINE", 1: "SIGNAL_LINE" },
    parameters: [
      parameter("symbol", "string", ["symbol"]),
      parameter("period", "ENUM_TIMEFRAMES", ["period", "timeframe"]),
      parameter("fast_ema_period", "int", ["fast", "fastperiod", "fastema"]),
      parameter("slow_ema_period", "int", ["slow", "slowperiod", "slowema"]),
      parameter("signal_period", "int", ["signal", "signalperiod"]),
      parameter("applied_price", "ENUM_APPLIED_PRICE", ["price", "appliedprice"])
    ]
  },
  iStochastic: {
    url: "https://www.mql5.com/en/docs/indicators/istochastic",
    returns: "int",
    buffers: { 0: "MAIN_LINE", 1: "SIGNAL_LINE" },
    parameters: [
      parameter("symbol", "string", ["symbol"]),
      parameter("period", "ENUM_TIMEFRAMES", ["period", "timeframe"]),
      parameter("Kperiod", "int", ["kperiod", "k"]),
      parameter("Dperiod", "int", ["dperiod", "d"]),
      parameter("slowing", "int", ["slowing", "slow"]),
      parameter("ma_method", "ENUM_MA_METHOD", ["method", "mamethod"]),
      parameter("price_field", "ENUM_STO_PRICE", ["pricefield", "price"])
    ]
  },
  iSAR: {
    url: "https://www.mql5.com/en/docs/indicators/isar",
    returns: "int",
    buffers: { 0: "MAIN_LINE" },
    parameters: [
      parameter("symbol", "string", ["symbol"]),
      parameter("period", "ENUM_TIMEFRAMES", ["period", "timeframe"]),
      parameter("step", "double", ["step"]),
      parameter("maximum", "double", ["maximum", "max"])
    ]
  },
  iIchimoku: {
    url: "https://www.mql5.com/en/docs/indicators/iichimoku",
    returns: "int",
    buffers: { 0: "TENKANSEN_LINE", 1: "KIJUNSEN_LINE", 2: "SENKOUSPANA_LINE", 3: "SENKOUSPANB_LINE", 4: "CHIKOUSPAN_LINE" },
    parameters: [
      parameter("symbol", "string", ["symbol"]),
      parameter("period", "ENUM_TIMEFRAMES", ["period", "timeframe"]),
      parameter("tenkan_sen", "int", ["tenkan", "tenkansen"]),
      parameter("kijun_sen", "int", ["kijun", "kijunsen"]),
      parameter("senkou_span_b", "int", ["senkou", "spanb", "senkouspanb"])
    ]
  },
  CopyBuffer: {
    url: "https://www.mql5.com/en/docs/series/copybuffer",
    returns: "int",
    overloads: true,
    parameters: [
      parameter("indicator_handle", "int", ["handle", "indicator"]),
      parameter("buffer_num", "int", ["buffer", "index"]),
      parameter("start_pos_or_time", "int|datetime", ["start", "position", "time"]),
      parameter("count_or_stop_time", "int|datetime", ["count", "stop", "time"]),
      parameter("buffer", "double[]", ["buffer", "array"])
    ]
  },
  OrdersTotal: simpleSignature("https://www.mql5.com/en/docs/trading/orderstotal", "int", []),
  PositionsTotal: simpleSignature("https://www.mql5.com/en/docs/trading/positionstotal", "int", []),
  OrderGetTicket: simpleSignature(
    "https://www.mql5.com/en/docs/trading/ordergetticket",
    "ulong",
    [parameter("index", "int", ["index", "position"])],
    "Returns the current-order ticket by index and automatically selects that order for subsequent OrderGet* property calls."
  ),
  PositionGetTicket: simpleSignature(
    "https://www.mql5.com/en/docs/trading/positiongetticket",
    "ulong",
    [parameter("index", "int", ["index", "position"])],
    "Returns the open-position ticket by index and automatically selects that position for subsequent PositionGet* property calls."
  ),
  OrderSelect: simpleSignature("https://www.mql5.com/en/docs/trading/orderselect", "bool", [
    parameter("ticket", "ulong", ["ticket", "order"])
  ]),
  PositionSelect: simpleSignature("https://www.mql5.com/en/docs/trading/positionselect", "bool", [
    parameter("symbol", "string", ["symbol"])
  ]),
  PositionSelectByTicket: simpleSignature("https://www.mql5.com/en/docs/trading/positionselectbyticket", "bool", [
    parameter("ticket", "ulong", ["ticket", "position"])
  ]),
  OrderGetString: simpleSignature("https://www.mql5.com/en/docs/trading/ordergetstring", "string", [
    parameter("property_id", "ENUM_ORDER_PROPERTY_STRING", ["property", "id"])
  ], "The order must be pre-selected; OrderGetTicket(index) performs that selection automatically."),
  OrderGetInteger: simpleSignature("https://www.mql5.com/en/docs/trading/ordergetinteger", "long", [
    parameter("property_id", "ENUM_ORDER_PROPERTY_INTEGER", ["property", "id"])
  ], "The order must be pre-selected; OrderGetTicket(index) performs that selection automatically."),
  PositionGetString: simpleSignature("https://www.mql5.com/en/docs/trading/positiongetstring", "string", [
    parameter("property_id", "ENUM_POSITION_PROPERTY_STRING", ["property", "id"])
  ], "The position must be pre-selected; PositionGetTicket(index) performs that selection automatically."),
  PositionGetInteger: simpleSignature("https://www.mql5.com/en/docs/trading/positiongetinteger", "long", [
    parameter("property_id", "ENUM_POSITION_PROPERTY_INTEGER", ["property", "id"])
  ], "The position must be pre-selected; PositionGetTicket(index) performs that selection automatically."),
  HistoryDealGetInteger: {
    ...simpleSignature("https://www.mql5.com/en/docs/trading/historydealgetinteger", "long", [
      parameter("ticket", "ulong", ["ticket", "deal"]),
      parameter("property_id", "ENUM_DEAL_PROPERTY_INTEGER", ["property", "id"])
    ]),
    overloads: true
  },
  HistoryDealGetString: {
    ...simpleSignature("https://www.mql5.com/en/docs/trading/historydealgetstring", "string", [
      parameter("ticket", "ulong", ["ticket", "deal"]),
      parameter("property_id", "ENUM_DEAL_PROPERTY_STRING", ["property", "id"])
    ]),
    overloads: true
  },
  HistoryOrderGetInteger: {
    ...simpleSignature("https://www.mql5.com/en/docs/trading/historyordergetinteger", "long", [
      parameter("ticket", "ulong", ["ticket", "order"]),
      parameter("property_id", "ENUM_ORDER_PROPERTY_INTEGER", ["property", "id"])
    ]),
    overloads: true
  },
  HistoryOrderGetString: {
    ...simpleSignature("https://www.mql5.com/en/docs/trading/historyordergetstring", "string", [
      parameter("ticket", "ulong", ["ticket", "order"]),
      parameter("property_id", "ENUM_ORDER_PROPERTY_STRING", ["property", "id"])
    ]),
    overloads: true
  }
};

function parameter(name, type, aliases) {
  return { name, type, aliases };
}

function indicatorPeriodSignature(url, periodName, aliases, buffers = { 0: "MAIN_LINE" }) {
  return {
    url,
    returns: "int",
    buffers,
    parameters: [
      parameter("symbol", "string", ["symbol"]),
      parameter("period", "ENUM_TIMEFRAMES", ["period", "timeframe"]),
      parameter(periodName, "int", aliases)
    ]
  };
}

function appliedPriceIndicatorSignature(url, periodName, aliases) {
  const signature = indicatorPeriodSignature(url, periodName, aliases);
  signature.parameters.push(parameter("applied_price", "ENUM_APPLIED_PRICE", ["price", "appliedprice"]));
  return signature;
}

function simpleSignature(url, returns, parameters, notes = "") {
  return { url, returns, parameters, ...(notes ? { notes } : {}) };
}
