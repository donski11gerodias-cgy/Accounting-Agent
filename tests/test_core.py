from datetime import date
from decimal import Decimal

import pytest

from accounting_agent.chart_of_accounts import ChartOfAccounts
from accounting_agent.ledger import GeneralLedger
from accounting_agent.models import JournalEntry, JournalLine, UnbalancedEntryError, money

D = Decimal


def je(id_, lines, d=date(2026, 1, 1), source=""):
    return JournalEntry(id_, d, "test", [JournalLine(a, debit=D(dr), credit=D(cr)) for a, dr, cr in lines],
                        source_id=source)


@pytest.mark.parametrize("raw,expected", [
    ("1,234.50", D("1234.50")), ("$-12", D("-12.00")), ("(45.10)", D("-45.10")), (" 7 ", D("7.00")), ("", D("0.00")),
])
def test_money_parsing(raw, expected):
    assert money(raw) == expected


def test_unbalanced_entry_rejected():
    with pytest.raises(UnbalancedEntryError):
        je("x", [("1000", "100", "0"), ("4100", "0", "99")]).validate()


def test_line_cannot_be_debit_and_credit():
    with pytest.raises(ValueError):
        JournalLine("1000", debit=D("1"), credit=D("1"))


def test_ledger_rejects_unknown_account_and_duplicates():
    ledger = GeneralLedger(ChartOfAccounts.default())
    with pytest.raises(KeyError):
        ledger.post(je("a", [("1000", "10", "0"), ("0000", "0", "10")]))
    ledger.post(je("b", [("1000", "10", "0"), ("4100", "0", "10")], source="T1"))
    with pytest.raises(ValueError):
        ledger.post(je("c", [("1000", "10", "0"), ("4100", "0", "10")], source="T1"))
    with pytest.raises(ValueError):
        ledger.post(je("b", [("1000", "10", "0"), ("4100", "0", "10")]))


def test_balances_follow_normal_side():
    ledger = GeneralLedger(ChartOfAccounts.default())
    ledger.post(je("1", [("1000", "500", "0"), ("4100", "0", "500")]))
    ledger.post(je("2", [("6000", "200", "0"), ("1000", "0", "200")]))
    assert ledger.balance("1000") == D("300.00")
    assert ledger.balance("4100") == D("500.00")
    assert ledger.balance("6000") == D("200.00")
    history = ledger.account_history("1000")
    assert [bal for _, bal in history] == [D("500.00"), D("300.00")]
