# Real-Time Trading Playbook

## Purpose

This playbook describes how to test and operate the moving-average pullback idea as a real-time strategy. It is an engineering workflow, not investment advice or a claim that the strategy is profitable. Do not connect the current research scripts to a funded account. They do not place orders or provide live risk controls.

The research hypothesis is simple: buy a deep pullback below a moving average, then exit after price recovers above that average. Treat it as a hypothesis to reject or support with evidence, not as a rule that must be traded.

## Strategy Contract

For a finalized candle at time `t`, let `C_t` be its close and `MA_t` the selected moving average:

- When flat, create a long-entry signal if `C_t <= MA_t * (1 - drop_pct)`.
- When holding, create a strategy-exit signal if `C_t > MA_t`.
- Permit at most one position per symbol unless a separate scale-in rule is specified and tested.
- Calculate the moving average with only candles available at or before `t`.
- Evaluate the signal only after the candle is final. Submit an order after that point; do not assume a fill at `C_t`.

The current implementation uses the close of the signal candle as its fill proxy. A live system cannot know that final close before the candle closes. Use the next available executable price in simulation and trading, and record the difference as execution slippage. A signal based on an unfinished candle is a different strategy and needs its own tests.

The current exit rule has no stop-loss, take-profit, or maximum holding period. It can hold through a large or prolonged decline. Before any funded trial, define and test independent protective exits and portfolio loss limits. Those controls change the strategy's results; include them in every validation run.

## Operating Sequence

### 1. Freeze a Small Research Candidate

Start with one market type, one bar interval, and a small set of liquid symbols. Keep the candidate rules fixed while testing. Do not select each symbol's best parameters from the same history used to report performance.

Record a versioned strategy specification with:

- Moving-average type, period, and drop threshold.
- Candle interval, timezone, candle-finalization rule, and indicator warmup length.
- Entry and exit order policy, timeout, and behavior after a rejected or partial fill.
- Protective stop, maximum holding time, per-trade risk, portfolio exposure, and loss limits.
- Fee schedule, spread and slippage assumptions, minimum order size, and rounding rules.
- Parameter source, data range, code version, and the date the specification was frozen.

The current grid in [config.yaml](../config.yaml) explores EMA/SMMA, periods 20 to 200, and drop thresholds 10% to 30%. Treat that grid as exploratory. A high-ranked per-symbol result is not a deployment setting.

### 2. Make Historical Evaluation Causal

Before interpreting returns, replace the current portfolio event assumptions in [src/portfolio_simulator.py](../src/portfolio_simulator.py):

- Process every candle event in timestamp order. Do not group intraday entries and exits by calendar day.
- Do not sort same-time entries by their eventual trade return. That result is unknown at order time. Use a fixed, predeclared priority rule or a timestamped portfolio allocator.
- Simulate orders after signal availability. Model spread, fees, slippage, partial fills, rejected orders, and exchange filters.
- Keep positions open in the equity curve and mark them to market. Close them explicitly at the test boundary using a declared policy; never omit them.
- Charge costs on both entry and exit, and stress the assumptions with worse costs and delayed fills.
- Reconstruct the eligible symbol universe as it existed at each historical time. Do not apply today's volume-ranked symbols to the full past.

Check candle gaps, duplicates, out-of-order timestamps, stale data, and incomplete final candles. Reject a symbol/time window when required data is missing; do not silently forward-fill a signal input.

### 3. Validate Without Reusing the Test Data

Use chronological partitions. Select parameters only on the training window, use a later validation window for limited choices, then evaluate the frozen specification on an untouched test window. Roll the windows forward and repeat. Keep a final holdout out of all parameter and rule decisions.

Compare the strategy with cash and a relevant passive benchmark over identical dates and with comparable costs. Report portfolio equity returns, drawdown, exposure, turnover, holding time, trade count, and results by symbol and market regime. The project's trade-level pseudo-Sharpe and completed-trade metrics are not sufficient deployment criteria.

Set acceptance thresholds before running the final evaluation. Include a minimum evidence requirement, a maximum drawdown, a maximum exposure, and performance under stressed costs. If results fail, reject or revise the candidate and restart validation with a new untouched test period. Do not keep tuning against a failed holdout.

### 4. Build a Live-Safe Runtime

Keep the signal engine separate from data collection, risk approval, order execution, and account reconciliation. For each symbol, keep explicit states such as `FLAT`, `ENTRY_PENDING`, `OPEN`, `EXIT_PENDING`, and `ERROR`; persist state and order identifiers so a restart cannot submit a duplicate order.

For each completed candle:

1. Validate exchange, symbol, interval, timestamp, candle completeness, and data freshness.
2. Update the moving average from ordered, deduplicated candles and verify its warmup is complete.
3. Generate an idempotent signal keyed by strategy version, symbol, interval, and candle timestamp.
4. Ask the independent risk layer to approve or reject the proposed order.
5. Submit only the approved order. Track acknowledgements, partial fills, cancellations, and final fills.
6. Reconcile local positions, open orders, balances, and fills against the exchange. Pause new entries if they disagree.

Use exchange metadata for amount and price precision, minimum quantity and notional, and available balance. Use the actual fee tier and observed spread. Handle API timeouts, rate limits, reconnects, and duplicate events without duplicating orders. Store API credentials in a secret manager or environment provided by the deployment platform; never store them in this repository or logs.

### 5. Enforce Risk Outside the Signal

The signal says when a setup exists. It does not decide how much capital can be lost. Before sending any order, enforce at least:

- A maximum planned loss per position, based on a defined protective exit and a conservative fill buffer.
- Maximum position notional, total gross exposure, concurrent positions, and concentration in correlated assets.
- A portfolio daily-loss limit and a peak-to-trough drawdown limit that block new entries.
- A maximum holding time and a documented action for a position that cannot exit normally.
- A global pause for stale or inconsistent market data, exchange or account errors, repeated order rejects, or failed reconciliation.

One possible sizing constraint is `quantity <= risk_budget / (entry_price - stop_price)`, then reduce quantity further to satisfy notional, balance, and portfolio exposure limits. This is only a sizing bound; gaps, slippage, and stop failure can cause larger losses. Define the limits with the account owner before testing. Do not infer suitable numeric limits from the research configuration's 10% allocation or 10 position slots.

Risk controls must be able to block an entry regardless of the strategy signal. The operator must be able to stop new orders and cancel open orders without relying on the signal process.

### 6. Paper Trade, Then Consider a Limited Pilot

Run the complete live data and order-state workflow in paper mode first. Compare every signal with its input candles, and every simulated order with the price and liquidity available at the time. Reconcile positions and orders on a schedule and after every restart. Review rejected signals, missing bars, duplicate events, partial fills, and risk blocks.

Promote only after a predeclared paper-trading period and evidence threshold pass, all operational incidents are explained, and the backtest, paper engine, and live signal engine agree on replayed candles. A live pilot requires a separate approval, a hard capital cap, independent monitoring, and an immediate pause procedure. Increase exposure only through a documented review; never auto-scale from recent returns.

## Daily Operator Checklist

- Confirm the strategy version, approved symbols, and active risk limits.
- Confirm market data is current, complete, and aligned to the expected candle boundaries.
- Confirm exchange status, available balance, open orders, and positions match the local ledger.
- Review signals, risk rejections, fills, fees, slippage, and outstanding orders.
- Check exposure, drawdown, daily loss, and protective exits against limits.
- Pause new entries on a data, order, account, or reconciliation fault. Record the fault and recovery action before resuming.

## Go / No-Go Gate

Do not trade funded capital until all items below are true:

- The strategy specification and risk limits are approved and versioned.
- Walk-forward and untouched test results pass thresholds set before evaluation.
- The portfolio replay has causal event order, realistic fills and costs, and complete open-position accounting.
- Historical replay tests show that the live signal engine matches the approved strategy specification.
- Paper trading passes the declared operational and evidence gates.
- Order state is persistent and idempotent, account reconciliation works, and an operator can stop trading.
- Monitoring, incident handling, credential storage, and restart procedures are documented and tested.

If any item is false or unknown, the decision is **no-go**. The project currently does not pass this gate: it is a historical research and reporting tool, not a live execution system.

## How This Relates to the Repository

The entry and exit hypothesis is implemented in [src/strategy.py](../src/strategy.py). Data download and cache handling are in [src/data_loader.py](../src/data_loader.py). The current assumptions and known research limitations are documented in the [README](../README.md) and [CONTEXT.md](../CONTEXT.md). Use those files to understand the research implementation; use this playbook as a checklist for a separate, validated live system.