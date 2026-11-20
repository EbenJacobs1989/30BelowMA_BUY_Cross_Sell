import argparse
import json
import sqlite3
import sys
import time
from contextlib import closing
from dataclasses import asdict
from datetime import datetime, timezone
from pathlib import Path

from market import FeedError, Market, utc
from report import export_report
from simulation import Settings, backtest, paper_cycle

ROOT = Path(__file__).resolve().parent
INTERVALS = {"1m": 60, "5m": 300, "15m": 900, "1h": 3600, "6h": 21600, "1d": 86400}


def date_arg(value):
    try:
        return int(datetime.strptime(value, "%Y-%m-%d").replace(tzinfo=timezone.utc).timestamp())
    except ValueError as exc:
        raise argparse.ArgumentTypeError("Use YYYY-MM-DD (UTC)") from exc


def history(market, cfg, universe, first, end):
    histories, issues = {}, []
    for row in universe["assets"]:
        product = row["product"]
        expected = (end - first) // cfg.step
        try:
            bars = market.bars(product, first - cfg.warmup * cfg.step, end, cfg.step)
        except FeedError as exc:
            issues.append(dict(product=product, reason=str(exc), bars=0, missing=expected))
            print(f"{product}: {exc}", file=sys.stderr, flush=True)
            continue
        observed = [bar.start for bar in bars if bar.start >= first]
        if observed:
            histories[product] = bars
        issues.append(dict(product=product, reason="history_coverage", bars=len(observed),
                           missing=expected - len(observed), warmup_bars=len(bars) - len(observed),
                           first_bar=utc(observed[0]) if observed else None,
                           last_bar=utc(observed[-1]) if observed else None))
        print(f"{product}: {len(observed)}/{expected} bars", flush=True)
    return histories, issues


def load_state(db):
    db.execute("CREATE TABLE IF NOT EXISTS state (id INTEGER PRIMARY KEY, payload TEXT NOT NULL)")
    db.execute("CREATE TABLE IF NOT EXISTS events (id INTEGER PRIMARY KEY, payload TEXT NOT NULL)")
    row = db.execute("SELECT payload FROM state WHERE id = 1").fetchone()
    return json.loads(row[0]) if row else {}


def persist(db, state, events):
    db.execute("INSERT OR REPLACE INTO state(id, payload) VALUES(1, ?)",
               (json.dumps(state, allow_nan=False),))
    db.executemany("INSERT INTO events(payload) VALUES (?)",
                   ((json.dumps(event, allow_nan=False),) for event in events))


def export_paper(db, out, cfg, state):
    events = (json.loads(row[0]) for row in db.execute("SELECT payload FROM events ORDER BY id"))
    export_report(out, cfg, state["account"], events,
                  {"mode": "paper", "settings": asdict(cfg), "simulated_fills": True},
                  state.get("universe") or {}, state.get("exit_only", []))


def run_paper(args, cfg, market):
    args.db.parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(args.db, timeout=1)) as db:
        next_report = 0.0
        while True:
            with db:
                # Lock before reading, so the state and execution ledger commit together.
                db.execute("BEGIN IMMEDIATE")
                state = load_state(db)
                if state.setdefault("settings", asdict(cfg)) != asdict(cfg):
                    raise ValueError("This paper database uses different strategy settings. Use a new --db.")
                book = paper_cycle(market, cfg, state, args.refresh_minutes * 60, args.fresh_seconds)
                persist(db, state, book.events)
            if args.once or time.monotonic() >= next_report:
                with db:
                    db.execute("BEGIN")
                    export_paper(db, args.out, cfg, load_state(db))
                next_report = time.monotonic() + 300
            print(f'{utc(time.time())} | {len(state.get("universe", {}).get("assets", []))} active'
                  f' | {len(book.positions)} open | {len(state["exit_only"])} exit-only', flush=True)
            errors = [event for event in book.events if event["kind"] in {"feed_error", "data_gap"}]
            if errors:
                print(f'{len(errors)} feed/coverage events; first: {errors[0]["reason"]}',
                      file=sys.stderr, flush=True)
            if args.once:
                snapshot = state.get("universe")
                return 0 if snapshot and time.time() - snapshot["as_of"] < args.refresh_minutes * 60 else 1
            time.sleep(args.poll_seconds)


def parser():
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--interval", choices=INTERVALS, default="1h")
    common.add_argument("--ma", choices=("SMA", "EMA", "SMMA"), default="EMA")
    common.add_argument("--period", type=int, default=50)
    common.add_argument("--drop-pct", type=float, default=20)
    common.add_argument("--cash", type=float, default=10000)
    common.add_argument("--stake", type=float, default=500)
    common.add_argument("--max-positions", type=int, default=10)
    common.add_argument("--fee-bps", type=float, default=60)
    common.add_argument("--slippage-bps", type=float, default=10)
    common.add_argument("--out", type=Path)
    cli = argparse.ArgumentParser(description="Coinbase USD spot backtest and paper strategy.")
    modes = cli.add_subparsers(dest="mode", required=True)
    historical = modes.add_parser("backtest", parents=[common])
    historical.add_argument("--start", type=date_arg, required=True)
    historical.add_argument("--end", type=date_arg, required=True, help="Exclusive UTC date")
    paper = modes.add_parser("paper", parents=[common])
    paper.add_argument("--db", type=Path, default=ROOT / "state" / "paper.sqlite3")
    paper.add_argument("--refresh-minutes", type=int, default=60)
    paper.add_argument("--poll-seconds", type=int, default=15)
    paper.add_argument("--fresh-seconds", type=int, default=45)
    paper.add_argument("--once", action="store_true", help="Run one poll and export the report")
    return cli


def main(argv=None, market=None):
    args = parser().parse_args(argv)
    args.out = args.out or ROOT / "results" / args.mode
    try:
        cfg = Settings(INTERVALS[args.interval], args.ma, args.period, args.drop_pct,
                       args.cash, args.stake, args.max_positions, args.fee_bps, args.slippage_bps)
        if market is None:
            try:
                import truststore
            except ImportError:
                pass  # The standard library still verifies TLS with its default trust store.
            else:
                truststore.inject_into_ssl()
            market = Market()
        if args.mode == "paper":
            if min(args.refresh_minutes, args.poll_seconds, args.fresh_seconds) <= 0:
                raise ValueError("Refresh, polling, and freshness intervals must be positive")
            return run_paper(args, cfg, market)
        if not args.start < args.end <= int(time.time()):
            raise ValueError("Require start < end, and end must not be in the future")
        universe = market.universe()
        histories, issues = history(market, cfg, universe, args.start, args.end)
        result = backtest(cfg, universe, histories, args.start, args.end, issues)
        metadata = {
            "mode": "backtest", "settings": asdict(cfg), "start_utc": utc(args.start),
            "end_utc_exclusive": utc(args.end), "ranking_as_of_utc": utc(universe["as_of"]),
            "universe_bias": "Current eligible assets applied to past prices (survivorship bias).",
            "symbols_with_history": len(histories), "symbols_without_history": len(issues) - len(histories),
            "simulated_fills": True,
        }
        export_report(args.out, cfg, result.account, result.events, metadata, universe)
        print(f"Report: {args.out / 'index.html'}")
        if not histories:
            print("No historical candles available; report contains only coverage diagnostics.",
                  file=sys.stderr)
            return 1
        return 0
    except (FeedError, ValueError, OSError, sqlite3.Error) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        print("Stopped. The last completed paper cycle remains saved.", file=sys.stderr)
        return 130


if __name__ == "__main__":
    raise SystemExit(main())
