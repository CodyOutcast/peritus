# MT5 Tools Service

Responsibilities:

- Temporary `.mq5` compilation through MetaEditor.
- MT5 `.ini` generation.
- Single backtest execution.
- Batch backtest execution.
- Temporary optimization execution.
- Terminal timeout handling.

Long-term storage rule:

- Store `.mq5` long term.
- Generate XML reports.
- Do not generate or store HTML reports.
- Treat `.ex5`, `.ini`, `.set`, logs, and non-slot raw reports as temporary testing artifacts.
- Weekly refresh writes the latest XML report into one replaceable `weekly_performance_xml` slot per strategy.
