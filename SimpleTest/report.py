import csv
import json
from collections import Counter, defaultdict
from html import escape
from statistics import median

from market import utc


def json_file(path, data):
    path.write_text(json.dumps(data, indent=2, allow_nan=False) + "\n", encoding="utf-8")


def csv_file(path, rows, columns):
    fields = list(dict.fromkeys([*columns, *sorted({key for row in rows for key in row})]))
    with path.open("w", newline="", encoding="utf-8") as output:
        writer = csv.DictWriter(output, fieldnames=fields)
        writer.writeheader()
        for row in rows:
            writer.writerow({
                key: (utc(value) if key in {"timestamp", "entry_time", "ticker_time", "mark_time"}
                      and value is not None else json.dumps(value) if isinstance(value, dict) else value)
                for key, value in row.items()
            })


def trade_stats(trades):
    gains = [row["pnl"] for row in trades if row["pnl"] > 0]
    losses = [-row["pnl"] for row in trades if row["pnl"] < 0]
    return {
        "closed_trades": len(trades), "wins": len(gains), "losses": len(losses),
        "breakeven": len(trades) - len(gains) - len(losses),
        "win_rate_pct": 100 * len(gains) / len(trades) if trades else None,
        "realized_pnl_usd": sum(gains) - sum(losses),
        "profit_factor": sum(gains) / sum(losses) if losses else None,
        "median_holding_hours": median(t["holding_seconds"] for t in trades) / 3600 if trades else None,
    }


def chart(rows, field, title):
    if not rows:
        return ""
    stride = max(1, len(rows) // 1000)
    sample = rows[::stride] + [rows[-1]]
    lo, hi = min(row[field] for row in rows), max(row[field] for row in rows)
    first, last = rows[0]["timestamp"], rows[-1]["timestamp"]
    points = " ".join(
        f'{10 + 780 * (row["timestamp"] - first) / max(1, last - first):.1f},'
        f'{185 - 170 * (row[field] - lo) / (hi - lo or 1):.1f}' for row in sample
    )
    return (
        f'<h2>{title}</h2><p>Range: {lo:,.2f} to {hi:,.2f}</p>'
        f'<svg role="img" aria-label="{title}" viewBox="0 0 800 200">'
        f'<polyline points="{points}" stroke="#1485ad" stroke-width="2" fill="none"/></svg>'
        f'<p>{utc(first)} to {utc(last)}</p>'
    )


def export_report(out, cfg, account, events, metadata, universe, exit_only=()):
    out.mkdir(parents=True, exist_ok=True)
    peak = cfg.initial_cash
    equity, trades, coverage, audit = [], [], [], []
    events_by_symbol = defaultdict(Counter)
    trades_by_symbol = defaultdict(list)
    months = {}
    fees = slippage = 0.0
    last_equity = cfg.initial_cash
    for event in events:
        kind = event["kind"]
        product = event["product"]
        if product:
            events_by_symbol[product][kind] += 1
        if kind == "equity":
            peak = max(peak, event["equity"])
            exposure = event["market_value"] / event["equity"]
            equity.append(dict(event, drawdown_pct=100 * (event["equity"] / peak - 1),
                               exposure_pct=100 * exposure))
            month = utc(event["timestamp"] - (1 if metadata["mode"] == "backtest" else 0))[:7]
            row = months.setdefault(month, dict(month=month, start_equity=last_equity))
            last_equity = row["end_equity"] = event["equity"]
            row["return_pct"] = 100 * (last_equity / row["start_equity"] - 1)
        else:
            audit.append(event)
        if kind == "entry":
            fees += event["entry_fee"]
            slippage += event["entry_slippage"]
        elif kind == "exit":
            trades.append(event)
            trades_by_symbol[product].append(event)
            fees += event["exit_fee"]
            slippage += event["exit_slippage"]
        elif kind in {"coverage", "data_gap", "feed_error", "stale_ticker"}:
            coverage.append(event)
    positions = []
    for product, pos in sorted(account["positions"].items()):
        mark_time, price = account["marks"][product]
        value = price * pos["quantity"]
        positions.append(dict(pos, product=product, mark_time=mark_time, mark_price=price,
                              market_value=value, unrealized_pnl_usd=value - pos["cost"],
                              exit_only=product in exit_only))
    products = {asset["product"] for asset in universe.get("assets", [])} | events_by_symbol.keys()
    per_symbol = [
        dict(product=product, **trade_stats(trades_by_symbol[product]),
             entry_signals=events_by_symbol[product]["entry_signal"],
             skipped_entries=events_by_symbol[product]["entry_skipped"],
             data_errors=sum(events_by_symbol[product][key] for key in
                             ("data_gap", "feed_error", "stale_ticker")))
        for product in sorted(products)
    ]
    final = equity[-1]["equity"] if equity else cfg.initial_cash
    summary = dict(metadata, **trade_stats(trades), ending_equity_usd=final,
                   return_pct=100 * (final / cfg.initial_cash - 1),
                   max_drawdown_pct=-min((row["drawdown_pct"] for row in equity), default=0),
                   max_exposure_pct=max((row["exposure_pct"] for row in equity), default=0),
                   fees_usd=fees, estimated_slippage_usd=slippage, open_positions=len(positions),
                   unrealized_pnl_usd=sum(position["unrealized_pnl_usd"] for position in positions),
                   universe_size=len(universe.get("assets", [])),
                   coverage_records=len(coverage), event_counts=dict(Counter(e["kind"] for e in audit)))
    json_file(out / "summary.json", summary)
    json_file(out / "universe.json", dict(universe, exit_only=list(exit_only)))
    tables = [
        ("equity", equity, ("timestamp", "equity", "cash", "market_value", "positions",
                            "drawdown_pct", "exposure_pct")),
        ("trades", trades, ("product", "entry_time", "timestamp", "entry_price", "exit_price", "pnl")),
        ("open_positions", positions, ("product", "entry_time", "mark_time", "mark_price",
                                       "unrealized_pnl_usd", "exit_only")),
        ("per_symbol", per_symbol, ("product", "closed_trades", "realized_pnl_usd", "win_rate_pct")),
        ("monthly", list(months.values()), ("month", "start_equity", "end_equity", "return_pct")),
        ("coverage", coverage, ("timestamp", "product", "kind", "reason")),
        ("events", audit, ("timestamp", "product", "kind", "reason")),
    ]
    links = []
    for name, rows, columns in tables:
        csv_file(out / f"{name}.csv", rows, columns)
        links.append(f'<a href="{name}.csv">{name}</a>')
    html = (
        '<!doctype html><meta charset="utf-8"><title>Spot strategy report</title>'
        '<style>body{font:16px system-ui;max-width:920px;margin:2em auto;padding:0 1em}'
        'svg{width:100%;background:#eef6fa}pre{white-space:pre-wrap}</style>'
        '<h1>Spot strategy report</h1><p>' + " | ".join(links) + '</p>'
        + chart(equity, "equity", "Portfolio equity (USD)")
        + chart(equity, "drawdown_pct", "Drawdown (%)")
        + "<h2>Run summary</h2><pre>" + escape(json.dumps(summary, indent=2)) + "</pre>"
    )
    (out / "index.html").write_text(html, encoding="utf-8")
