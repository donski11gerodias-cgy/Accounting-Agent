"""Command line: python -m accounting_agent run --csv bank.csv --start 2026-01-01 --end 2026-03-31"""
from __future__ import annotations

import argparse
import json
from datetime import date
from pathlib import Path

from .agent import AccountingAgent
from .categorizer import CompositeCategorizer, LLMCategorizer, RuleCategorizer
from .chart_of_accounts import ChartOfAccounts
from .sources.csv_source import CsvBankSource

DATA = Path(__file__).resolve().parent.parent / "data"


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="accounting_agent")
    sub = p.add_subparsers(dest="command", required=True)
    sub.add_parser("web", help="open a local browser interface for the included sample")
    run = sub.add_parser("run", help="import bank CSVs, post to the ledger and produce statements")
    run.add_argument("--csv", nargs="+", default=[str(DATA / "sample_bank_statement.csv")],
                     help="bank statement CSV file(s); use FILE:ACCOUNT to set the bank account code")
    run.add_argument("--rules", default=str(DATA / "categorization_rules.json"))
    run.add_argument("--chart", help="chart of accounts JSON (default: built-in chart)")
    run.add_argument("--opening", default=str(DATA / "opening_balances.json"),
                     help="opening balances JSON ({'as_of': date, 'balances': {code: amount}})")
    run.add_argument("--adjustments", help="adjusting journal entries JSON")
    run.add_argument("--start", type=date.fromisoformat, required=True)
    run.add_argument("--end", type=date.fromisoformat, required=True)
    run.add_argument("--out", default="output")
    run.add_argument("--date-format", help="strptime format for CSV dates, e.g. %%d/%%m/%%Y")
    run.add_argument("--llm", action="store_true", help="use Claude for transactions no rule matches")
    return p


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if args.command == "web":
        from .web import serve
        return serve()

    chart = ChartOfAccounts.from_json(args.chart) if args.chart else ChartOfAccounts.default()
    rules = RuleCategorizer.from_json(args.rules, chart)
    llm = LLMCategorizer(chart) if args.llm else None
    agent = AccountingAgent(chart, CompositeCategorizer(rules, llm))

    if args.opening and Path(args.opening).exists():
        ob = json.loads(Path(args.opening).read_text())
        agent.post_opening_balances(ob["balances"], date.fromisoformat(ob["as_of"]))

    for spec in args.csv:
        path, _, account = spec.partition(":")
        result = agent.run(CsvBankSource(path, bank_account=account or "1000", date_format=args.date_format))
        print(f"{path}: {result.summary()}")

    if args.adjustments:
        from .io import load_entries
        for e in load_entries(args.adjustments):
            agent.post_manual_entry(e)

    stmts = agent.export(args.out, args.start, args.end)
    for stmt in stmts.values():
        print()
        print(stmt.render())
    print(f"\nReports written to {Path(args.out).resolve()}")
    return 0
