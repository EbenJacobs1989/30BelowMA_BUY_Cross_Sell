# SimpleTest Project Context

## Purpose and Scope

SimpleTest tests a long-only moving-average pullback on Coinbase Exchange USD
spot markets. It has no authenticated trading client, futures, or live orders.

## Domain Definitions

| Term | Definition |
| --- | --- |
| Eligible asset | A ranked, non-stablecoin asset with an active USD spot product. The asset must have an unambiguous product identity. |
| Exit-only product | A product outside the current eligible list that still has an open paper position. |
| Drop threshold | The percentage below the moving average that permits entry. |

## Domain Rules and Relationships

* Select the first 50 eligible assets in market-cap rank order. Continue below global rank 50 as necessary. Use CoinGecko stablecoin classification and a local exclusion list. The USD quote is fiat, not a stablecoin.
* Refresh the paper universe periodically. Keep the last complete snapshot when a refresh fails. An expired snapshot blocks entries. Keep an exit-only product under observation until its position closes.
* Calculate the SMA, EMA, or SMMA from completed candles. Seed the EMA and SMMA with the first full-window SMA. Do not fill missing candles.
* An entry signal occurs when the close is at or below the completed candle's MA minus the configured percentage. The reference price before slippage must not exceed the signal MA. Do not add to a position.
* Exit when the price is strictly above the last completed candle's MA. Equality does not trigger an exit. The exit does not require a profit.
* Use one cash balance and fixed-dollar stakes. Apply configured fees and slippage to the simulated fills.

## Architecture

[The market adapter](market.py) reads only public market data. It matches CoinGecko asset
IDs to Coinbase product codes and excludes ambiguous matches.
[The simulator](simulation.py) applies the strategy to historical candles or paper prices.
[The runner](run_strategy.py) saves paper state and events in one SQLite transaction per poll.
[The report generator](report.py) exports HTML, JSON, and CSV.

## Operating Constraints

The backtest freezes today's universe. It fills qualifying entries at the next candle
open. It tests a held position first at the open and then at the candle high. An
intrabar exit uses the MA as the reference price and records the candle end as
the estimated exit time. The exact price and time are unknown. An intrabar exit
cannot fund an earlier entry. Positions still open at the end remain in the report.

Paper mode checks a fresh last-trade price and can miss brief intrabar moves.
It does not replay entry signals at startup or after a data gap. It requires the
latest completed candle and a valid MA before it checks for exits. If data is
unavailable, held positions keep their last valid mark until data returns.

## References

* [Run instructions and report files](README.md)
* [Parent project context](../CONTEXT.md)
