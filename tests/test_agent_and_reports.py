import json
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

from accounting_agent import reports
from accounting_agent.agent import AccountingAgent
from accounting_agent.categorizer import CompositeCategorizer, RuleCategorizer
from accounting_agent.chart_of_accounts import SUSPENSE_ACCOUNT, ChartOfAccounts
from accounting_agent.cli import main
from accounting_agent.io import load_entries
from accounting_agent.models import BankTransaction
from accounting_agent.sources.csv_source import CsvBankSource

DATA = Path(__file__).resolve().parent.parent / "data"
START, END = date(2026, 1, 1), date(2026, 3, 31)
D = Decimal


@pytest.fixture
def agent():
    chart = ChartOfAccounts.default()
    a = AccountingAgent(chart, CompositeCategorizer(RuleCategorizer.from_json(DATA / "categorization_rules.json", chart)))
    ob = json.loads((DATA / "opening_balances.json").read_text())
    a.post_opening_balances(ob["balances"], date.fromisoformat(ob["as_of"]))
    a.run(CsvBankSource(DATA / "sample_bank_statement.csv"))
    for e in load_entries(DATA / "adjusting_entries.json"):
        a.post_manual_entry(e)
    return a


def test_sample_run_statements_tie_out(agent):
    s = agent.statements(START, END)
    assert s["trial_balance"].balanced
    assert all(s["balance_sheet"].checks.values())
    assert all(s["cash_flow"].checks.values())
    assert all(s["income_statement"].checks.values())


def test_sample_run_known_figures(agent):
    s = agent.statements(START, END)
    assert agent.ledger.balance("4100") == D("22450.00")
    assert s["cash_flow"].totals["Opening Cash"] == D("15000.00")
    # savings transfer moves cash between cash accounts: not a cash flow
    codes = [l.code for sec in s["cash_flow"].sections for l in sec.lines]
    assert "1010" not in codes and "1000" not in codes
    inv = s["cash_flow"].sections[1]
    assert inv.total == D("-1899.00")
    fin = s["cash_flow"].sections[2]
    assert fin.total == D("10000.00") - D("750.00") - D("1500.00")
    assert s["income_statement"].totals["Net Income"] == reports.net_income(agent.ledger, START, END)


def test_rerun_does_not_double_post(agent):
    result = agent.run(CsvBankSource(DATA / "sample_bank_statement.csv"))
    assert result.posted == [] and len(result.duplicates) == 40


def test_review_queue_and_reclassify(agent):
    review = [e for e in agent.ledger.entries if e.needs_review]
    assert [e.source_id for e in review] == ["TX0037"]
    agent.reclassify(review[0].id, "6300")
    assert agent.ledger.balance(SUSPENSE_ACCOUNT) == D("0.00")
    assert not any(e.needs_review for e in agent.ledger.entries)
    assert agent.statements(START, END)["trial_balance"].balanced


def test_opening_balance_plugs_to_capital(agent):
    # 15000 cash + 8000 equipment - 1600 acc dep - 5000 loan = 16400 capital
    assert agent.ledger.balance("3000") == D("16400.00")


def test_cash_flow_handles_multi_line_entries():
    chart = ChartOfAccounts.default()
    a = AccountingAgent(chart, CompositeCategorizer())
    from accounting_agent.models import JournalEntry, JournalLine
    # loan payment split into principal + interest in one entry
    a.post_manual_entry(JournalEntry("L", date(2026, 1, 5), "loan pmt", [
        JournalLine("2500", debit=D("100")), JournalLine("7000", debit=D("20")), JournalLine("1000", credit=D("120"))]))
    cf = reports.cash_flow_statement(a.ledger, START, END)
    assert cf.totals["Net Cash from Financing"] == D("-100.00")
    assert cf.totals["Net Cash from Operating"] == D("-20.00")
    assert all(cf.checks.values())


def test_cli_writes_all_reports(tmp_path, capsys):
    rc = main(["run", "--start", "2026-01-01", "--end", "2026-03-31", "--out", str(tmp_path),
               "--adjustments", str(DATA / "adjusting_entries.json")])
    assert rc == 0
    for name in ["trial_balance", "income_statement", "balance_sheet", "cash_flow"]:
        assert (tmp_path / f"{name}.txt").exists() and (tmp_path / f"{name}.json").exists()
    for name in ["journal_entries.csv", "general_ledger.csv", "review_queue.csv"]:
        assert (tmp_path / name).exists()
    assert "FAIL" not in capsys.readouterr().out
