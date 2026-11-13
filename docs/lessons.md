# Engineering Lessons

Confirmed engineering lessons. Entries are advisory. Governing guidance remains authoritative.

## L0001: Preserve No-Trade Outputs

- Status: Active
- Applicability: Per-symbol CSV comparison charts and shared-capital portfolio dashboards.
- Promotion: Not promoted
- Supersedes: None
- Superseded by: None

### Evidence

A two-timeframe runtime check of [the symbol CLI](../run_per_symbol_optimization.py)
failed with `pandas.errors.EmptyDataError` when the comparison read a zero-trade CSV.
The same check passed after the comparison skipped empty CSVs.
The early no-trade return in [the portfolio simulator](../src/portfolio_simulator.py)
omitted chart metrics and the equity timeline. A constant-price, 30-bar runtime check
passed after this return was removed. It produced 30 cash-only equity records and zero trades.
The timeframe dashboard check also rendered two zero-trade portfolios successfully.

### Learning

No completed trades is a valid simulation outcome. It must not remove the data structure
that downstream report generation needs.

### Recommended Action

Include a no-trade case when checking changes to optimization reports.
Preserve the equity timeline and complete metrics for a cash-only portfolio.

## L0002: Do Not Require The Longest Lookback For Every Dataset

- Status: Active
- Applicability: The per-symbol CLI when a grid contains multiple MA periods.
- Promotion: Not promoted
- Supersedes: None
- Superseded by: None

### Evidence

The first full run of [the symbol CLI](../run_per_symbol_optimization.py) generated
194 timeframe charts from 199 cached datasets. Five datasets had 46 to 159 bars.
The maximum-period filter excluded them before the grid search.
A real-data check generated all five missing charts after the filter used the minimum
configured period. The full rerun included these datasets.

### Learning

A dataset can support short MA periods without supporting the longest period in the grid.
[Trade extraction](../src/strategy.py) already checks history length for each candidate period.

### Recommended Action

Check dataset eligibility against the shortest candidate period. Retain the per-candidate
history checks and compare generated symbol/timeframe coverage with cached inputs.

## L0003: Close SQLite Connections Explicitly

- Status: Active
- Applicability: SQLite-backed persistence and tests that remove temporary database files on Windows.
- Promotion: Not promoted
- Supersedes: None
- Superseded by: None

### Evidence

The first run of [the Trader unit tests](../Trader/tests/test_components.py) passed the
paper-flow assertions but failed during temporary-directory cleanup with `PermissionError`.
The SQLite connection remained open because its context manager commits or rolls back but does
not close the connection. [The storage layer](../Trader/src/trader/storage.py) now closes each
connection after its transaction. The same test command passed all six tests after this change.

### Learning

Close SQLite connections explicitly after each transaction. This is important on Windows, where
an open connection can prevent a test or process from removing the database file.

### Recommended Action

Use a closing context around SQLite transactions and verify that tests can clean up temporary
database files on Windows.

## L0004: Enable System Trust In Network Entry Points

- Status: Active
- Applicability: Python network CLIs on networks with certificates trusted by the operating system.
- Promotion: Not promoted
- Supersedes: None
- Superseded by: None

### Evidence

The user's run of [the download CLI](../run_download.py) failed during Binance market
loading with `CERTIFICATE_VERIFY_FAILED: self-signed certificate in certificate chain`.
A runtime request reproduced the certificate failure with default Requests TLS.
The same request completed TLS verification after `truststore.inject_into_ssl()`.
The CLI now enables system trust before it creates Binance clients, as verified by
a mocked four-timeframe run. A verified request to Binance market information then
returned HTTP 503 with an `Access Denied` page. Network access remains blocked.

### Learning

An installed `truststore` dependency does not enable system trust by itself.
A successful TLS handshake does not establish that the network permits API access.

### Recommended Action

Enable system trust in the application entry point before network client creation.
Keep certificate verification enabled. Check TLS failures separately from HTTP access errors.