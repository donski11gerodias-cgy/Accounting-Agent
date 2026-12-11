import json
from datetime import date
from decimal import Decimal
from types import SimpleNamespace

from accounting_agent.categorizer import CompositeCategorizer, LLMCategorizer, Rule, RuleCategorizer
from accounting_agent.chart_of_accounts import SUSPENSE_ACCOUNT, ChartOfAccounts
from accounting_agent.journalizer import entry_for
from accounting_agent.models import BankTransaction
from accounting_agent.sources.csv_source import CsvBankSource

CHART = ChartOfAccounts.default()


def txn(desc, amount, payee=""):
    return BankTransaction("t1", date(2026, 1, 5), desc, Decimal(amount), "1000", payee)


def test_csv_signed_amount(tmp_path):
    f = tmp_path / "b.csv"
    f.write_text("Date,Description,Amount\n2026-01-02,Deposit,100.00\n01/03/2026,Rent,\"-1,800.00\"\n,,\n")
    rows = CsvBankSource(f).fetch()
    assert [r.amount for r in rows] == [Decimal("100.00"), Decimal("-1800.00")]
    assert rows[1].date == date(2026, 1, 3)


def test_csv_debit_credit_columns_and_stable_ids(tmp_path):
    f = tmp_path / "b.csv"
    f.write_text("Posted Date,Details,Withdrawal,Deposit\n05/01/2026,Fee,15.00,\n06/01/2026,Sale,,250\n")
    src = CsvBankSource(f, date_format="%d/%m/%Y")
    rows = src.fetch()
    assert [r.amount for r in rows] == [Decimal("-15.00"), Decimal("250.00")]
    assert rows[0].date == date(2026, 1, 5)
    assert [r.id for r in rows] == [r.id for r in src.fetch()]


def test_rules_respect_direction_amount_and_priority():
    rules = RuleCategorizer([
        Rule("equipment", "1500", ["laptop"], "out", min_amount=Decimal("1000"), priority=10),
        Rule("supplies", "6300", ["laptop", "supplies"], "out"),
        Rule("sales", "4100", ["invoice"], "in"),
    ], CHART)
    assert rules.categorize(txn("Dell laptop", "-1899")).account == "1500"
    assert rules.categorize(txn("laptop sleeve", "-40")).account == "6300"
    assert rules.categorize(txn("Invoice 7 refund", "-50")) is None  # 'in' rule ignores payments
    assert rules.categorize(txn("Deposit invoice 7", "50")).account == "4100"


def test_rules_match_whole_words_only():
    rules = RuleCategorizer([Rule("rent", "6000", ["rent"], "out")], CHART)
    assert rules.categorize(txn("Parent company charge", "-10")) is None


def test_unmatched_goes_to_suspense_for_review():
    cat = CompositeCategorizer(RuleCategorizer([], CHART)).categorize(txn("???", "-5"))
    assert cat.account == SUSPENSE_ACCOUNT and cat.needs_review


def test_journal_entry_direction():
    cat = RuleCategorizer([Rule("rent", "6000", ["rent"])], CHART).categorize(txn("Rent", "-100"))
    e = entry_for(txn("Rent", "-100"), cat)
    e.validate()
    assert (e.lines[0].account, e.lines[0].debit) == ("6000", Decimal("100.00"))
    assert (e.lines[1].account, e.lines[1].credit) == ("1000", Decimal("100.00"))


class FakeClient:
    def __init__(self, payload, stop_reason="end_turn"):
        self.calls = []
        response = SimpleNamespace(stop_reason=stop_reason,
                                   content=[SimpleNamespace(type="text", text=json.dumps(payload))])
        self.beta = SimpleNamespace(messages=SimpleNamespace(create=lambda **kw: self.calls.append(kw) or response))


def test_llm_categorizer_uses_schema_enum_and_confidence():
    client = FakeClient({"account": "6400", "confidence": 0.93, "reason": "SaaS"})
    llm = LLMCategorizer(CHART, client=client)
    cat = llm.categorize(txn("NOTION LABS", "-10"))
    assert (cat.account, cat.method, cat.needs_review) == ("6400", "llm", False)
    schema = client.calls[0]["output_config"]["format"]["schema"]
    assert SUSPENSE_ACCOUNT not in schema["properties"]["account"]["enum"]


def test_llm_low_confidence_is_flagged_and_refusal_falls_back():
    low = LLMCategorizer(CHART, client=FakeClient({"account": "6600", "confidence": 0.4, "reason": "?"}))
    assert low.categorize(txn("XJ MARKET", "-10")).needs_review
    refused = LLMCategorizer(CHART, client=FakeClient({}, stop_reason="refusal"))
    assert CompositeCategorizer(refused).categorize(txn("x", "-1")).account == SUSPENSE_ACCOUNT


def test_llm_error_does_not_stop_the_run():
    class Boom:
        def categorize(self, t):
            raise RuntimeError("API down")
    cat = CompositeCategorizer(Boom()).categorize(txn("x", "-1"))
    assert cat.account == SUSPENSE_ACCOUNT and "API down" in cat.reason
