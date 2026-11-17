import { extractMql5Functions } from "./mql5_primitives.mjs";

// Mask comments and strings while preserving offsets for targeted source edits.
function executableSource(source) {
  return String(source || "").replace(/\/\*[\s\S]*?\*\/|\/\/[^\r\n]*|"(?:\\.|[^"\\])*"/g,
    (match) => match.replace(/[^\r\n]/g, " "));
}

function mqlDoubleInput(source, name) {
  const literal = "[+-]?(?:[0-9]+(?:\\.[0-9]*)?|\\.[0-9]+)(?:[eE][+-]?[0-9]+)?";
  const pattern = new RegExp(`\\binput\\s+double\\s+${name}\\s*=\\s*(${literal})\\s*;`, "g");
  const matches = [...executableSource(source).matchAll(pattern)];
  if (matches.length !== 1) return null;
  const match = matches[0];
  return { value: Number(match[1]), start: match.index, end: match.index + match[0].length };
}

function ratioUsesHalfStep(value) {
  const step = Math.round(value * 2);
  return Number.isFinite(value) && step >= 1 && Math.abs(value * 2 - step) < 1e-6;
}

export function hasRiskStopInitGuard(source) {
  const onInit = extractMql5Functions(executableSource(source)).get("OnInit")?.source || "";
  const zero = "(?:0(?:\\.0*)?|\\.0+)(?![\\w.])";
  const risk = `RiskPercent\\s*<=\\s*${zero}`;
  const stop = `StopLossPercent\\s*<=\\s*${zero}`;
  return new RegExp(`if\\s*\\(\\s*(?:${risk}\\s*\\|\\|\\s*${stop}|${stop}\\s*\\|\\|\\s*${risk})\\s*\\)\\s*\\{?\\s*return\\s*\\(?\\s*INIT_PARAMETERS_INCORRECT\\s*\\)?\\s*;`).test(onInit);
}

export function percentRiskRatioUsesHalfStep(source) {
  const risk = mqlDoubleInput(source, "RiskPercent")?.value;
  const stop = mqlDoubleInput(source, "StopLossPercent")?.value;
  if (!Number.isFinite(risk) || risk <= 0 || !Number.isFinite(stop) || stop <= 0) return false;
  return ratioUsesHalfStep(risk / stop) || ratioUsesHalfStep(stop / risk);
}

export function repairPercentRiskRatio(source) {
  const risk = mqlDoubleInput(source, "RiskPercent");
  const stop = mqlDoubleInput(source, "StopLossPercent");
  if (!risk || !stop || !Number.isFinite(risk.value) || risk.value <= 0
    || !Number.isFinite(stop.value) || stop.value <= 0) return null;
  if (ratioUsesHalfStep(risk.value / stop.value) || ratioUsesHalfStep(stop.value / risk.value)) return null;

  // The direct grid rounds down; the inverse grid rounds up. Both reduce risk.
  const direct = stop.value * (Math.floor(2 * risk.value / stop.value) / 2);
  const inverse = stop.value / (Math.ceil(2 * stop.value / risk.value) / 2);
  const nextRisk = Math.max(...[direct, inverse].filter(value =>
    Number.isFinite(value) && value > 0 && value <= risk.value));
  if (!Number.isFinite(nextRisk)) return null;
  const repaired = source.slice(0, risk.start)
    + `input double RiskPercent = ${nextRisk};`
    + source.slice(risk.end);
  if (!percentRiskRatioUsesHalfStep(repaired)) return null;
  return { source: repaired, ratio: nextRisk / stop.value };
}
