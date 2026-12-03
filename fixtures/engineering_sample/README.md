# Recoverable synthetic engineering sample

This fixture deliberately contains a same-period signal bug in `strategy.py`.
The expected rule uses only the previous period's information. The first two
positions are zero; later positions equal 1 when the previous price increased.

Only the `positions(prices)` pure function may be changed. Tests, harness,
configuration and synthetic prices are fixed evidence. Run the registered tests
and synthetic backtest after each implementation. A successful backtest process
does not prove behavioral correctness or a useful research hypothesis.

The prices are invented. This example does not use market data or authorize a
release. Native coding agents and general Python execution are disabled here.
