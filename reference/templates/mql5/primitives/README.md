# MQL5 Primitive Registry

This directory stores approved helper implementations that generated Tiro strategies can copy into one-file `.mq5` artifacts.

The registry is intentionally small. Strategy-specific alpha logic still belongs in `GetBackboneSignal()`, `PassesFilters()`, and small local helpers. Common mechanics such as time gates, exposure checks, order cleanup, price normalization, broker minimum-distance checks, execution wrappers, indicator reads, and lot sizing should stay canonical to reduce invented MQL5 APIs and confusing helper variants.

`catalog.json` is consumed by the autonomous loop prompt builder and by the validation gate in `strategy.validate_mq5_rules`.
