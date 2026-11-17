# Risk Profiles

Risk profiles keep promotion gates and monitoring alert thresholds editable without changing code.

`RISK-001.json` is the default profile. Profit factor, trade count, and robust factor remain the primary evaluation inputs; the extra fields are guardrails and alert thresholds.

## Promotion Guardrails

- `max_relative_drawdown_pct`: maximum relative drawdown allowed before a candidate is blocked from promotion.

## Compile Repair

- `max_repair_attempts`: maximum number of compile-repair attempts before a broken `.mq5` variant is abandoned.

## Weekly Monitoring Alerts

Weekly monitoring scores use a `0_to_100` scale. They are alert signals only; they do not decide promotion or retirement automatically.

- `edge_decay_score_formula`: compares recent robust factor against the original validation robust factor. A score of `0` means no decay; `100` means recent robust factor has fallen by at least the full original robust factor.
- `drawdown_deterioration_score_formula`: compares recent relative drawdown against original relative drawdown. A score of `0` means drawdown did not worsen; `100` means recent drawdown is at least double the original drawdown.
- `trade_frequency_change_pct_formula`: compares recent trades per month against original trades per month. Negative values mean trade frequency dropped.
- `edge_decay_alert_threshold`: alert when edge-decay score reaches this value.
- `drawdown_deterioration_alert_threshold`: alert when drawdown-deterioration score reaches this value.
- `trade_frequency_drop_alert_pct`: alert when recent trade frequency drops by at least this percentage.

Alert thresholds produce review warnings and sub-in/sub-out recommendations only. The human operator still controls lifecycle changes to `active` or `retired`.
