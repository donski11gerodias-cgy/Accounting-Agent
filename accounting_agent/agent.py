"""The agent loop: extract -> categorize -> journalize -> post -> report."""
from __future__ import annotations

import csv
import json
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import Iterable

from . import reports
from .categorizer import CompositeCategorizer
from .chart_of_accounts import SUSPENSE_ACCOUNT, ChartOfAccounts
from .journalizer import entry_for
from .ledger import GeneralLedger
from .models import ZERO, BankTransaction, JournalEntry, JournalLine, money
from .sources.base import TransactionSource


@dataclass
class RunResult:
    posted: list[JournalEntry] = field(default_factory=list)
    duplicates: list[BankTransaction] = field(default_factory=list)
    skipped: list[BankTransaction] = field(default_factory=list)  # zero-amount lines

    @property
    def needs_review(self) -> list[JournalEntry]:
        return [e for e in self.posted if e.needs_review]

    def summary(self) -> str:
        by_method: dict[str, int] = {}
        for e in self.posted:
            key = e.categorized_by.split(":")[0]
            by_method[key] = by_method.get(key, 0) + 1
        parts = ", ".join(f"{v} by {k}" for k, v in sorted(by_method.items()))
        return (f"Posted {len(self.posted)} entries ({parts or 'none'}); "
                f"{len(self.needs_review)} need review; {len(self.duplicates)} duplicates skipped; "
                f"{len(self.skipped)} zero-amount lines skipped.")


class AccountingAgent:
    def __init__(self, chart: ChartOfAccounts, categorizer: CompositeCategorizer,
                 ledger: GeneralLedger | None = None):
        self.chart = chart
        self.categorizer = categorizer
        self.ledger = ledger or GeneralLedger(chart)

    # --- inputs ---------------------------------------------------------
    def post_opening_balances(self, balances: dict[str, Decimal | str], as_of: date) -> JournalEntry:
        """Post an opening entry from {account_code: normal-side balance}. Any difference goes to
        Owner's Capital (3000) so the entry always balances. ASSUMPTION: 3000 is the plug account."""
        lines = []
        for code, value in balances.items():
            amt = money(value)
            if amt == ZERO:
                continue
            normal_debit = self.chart.get(code).type.normal_debit
            if (amt > 0) == normal_debit:
                lines.append(JournalLine(code, debit=abs(amt), memo="Opening balance"))
            else:
                lines.append(JournalLine(code, credit=abs(amt), memo="Opening balance"))
        diff = sum((l.debit - l.credit for l in lines), ZERO)
        if diff > 0:
            lines.append(JournalLine("3000", credit=diff, memo="Opening balance equity"))
        elif diff < 0:
            lines.append(JournalLine("3000", debit=-diff, memo="Opening balance equity"))
        entry = JournalEntry(id=f"OB-{as_of}", date=as_of, memo="Opening balances", lines=lines,
                             categorized_by="manual")
        self.ledger.post(entry)
        return entry

    def post_manual_entry(self, entry: JournalEntry) -> None:
        """Adjusting entries (depreciation, accruals, ...) go through the same validation."""
        entry.categorized_by = entry.categorized_by or "manual"
        self.ledger.post(entry)

    def run(self, source: TransactionSource | Iterable[BankTransaction]) -> RunResult:
        txns = source.fetch() if hasattr(source, "fetch") else list(source)
        result = RunResult()
        for txn in sorted(txns, key=lambda t: (t.date, t.id)):
            if txn.amount == ZERO:
                result.skipped.append(txn)
                continue
            if self.ledger.has_source(txn.id):
                result.duplicates.append(txn)
                continue
            cat = self.categorizer.categorize(txn)
            entry = entry_for(txn, cat)
            self.ledger.post(entry)
            result.posted.append(entry)
        return result

    def reclassify(self, entry_id: str, new_account: str, on: date | None = None) -> JournalEntry:
        """Move a posted entry's suspense amount to the right account with a reclass entry
        (the original stays untouched, so the audit trail is preserved)."""
        self.chart.get(new_account)
        original = next(e for e in self.ledger.entries if e.id == entry_id)
        lines = []
        for l in original.lines:
            if l.account != SUSPENSE_ACCOUNT:
                continue
            # reverse the suspense line and repost to the new account
            lines.append(JournalLine(SUSPENSE_ACCOUNT, debit=l.credit, credit=l.debit, memo="Reclass"))
            lines.append(JournalLine(new_account, debit=l.debit, credit=l.credit, memo="Reclass"))
        if not lines:
            raise ValueError(f"{entry_id} has no suspense line to reclassify")
        reclass = JournalEntry(id=f"RC-{entry_id}", date=on or original.date,
                               memo=f"Reclass of {entry_id}: {original.memo}", lines=lines,
                               categorized_by="manual")
        self.ledger.post(reclass)
        original.needs_review = False
        return reclass

    # --- outputs --------------------------------------------------------
    def statements(self, start: date, end: date) -> dict:
        return {
            "trial_balance": reports.trial_balance(self.ledger, end),
            "income_statement": reports.income_statement(self.ledger, start, end),
            "balance_sheet": reports.balance_sheet(self.ledger, end, period_start=start),
            "cash_flow": reports.cash_flow_statement(self.ledger, start, end),
        }

    def export(self, out_dir: str | Path, start: date, end: date) -> dict:
        out = Path(out_dir)
        out.mkdir(parents=True, exist_ok=True)
        stmts = self.statements(start, end)
        for name, stmt in stmts.items():
            (out / f"{name}.txt").write_text(stmt.render() + "\n")
            (out / f"{name}.json").write_text(json.dumps(stmt.to_dict(), indent=2))
        with (out / "journal_entries.csv").open("w", newline="") as fh:
            w = csv.writer(fh)
            w.writerow(["entry_id", "date", "memo", "account", "account_name", "debit", "credit",
                        "categorized_by", "needs_review"])
            for e in sorted(self.ledger.entries, key=lambda e: (e.date, e.id)):
                for l in e.lines:
                    w.writerow([e.id, e.date, e.memo, l.account, self.chart.get(l.account).name,
                                l.debit or "", l.credit or "", e.categorized_by, e.needs_review])
        with (out / "general_ledger.csv").open("w", newline="") as fh:
            w = csv.writer(fh)
            w.writerow(["account", "account_name", "date", "entry_id", "memo", "debit", "credit", "balance"])
            for acct in self.chart:
                for p, bal in self.ledger.account_history(acct.code, end=end):
                    w.writerow([acct.code, acct.name, p.date, p.entry_id, p.memo,
                                p.debit or "", p.credit or "", bal])
        with (out / "review_queue.csv").open("w", newline="") as fh:
            w = csv.writer(fh)
            w.writerow(["entry_id", "date", "memo", "amount", "account", "categorized_by"])
            for e in self.ledger.entries:
                if e.needs_review:
                    other = next(l for l in e.lines if not self.chart.get(l.account).is_cash)
                    w.writerow([e.id, e.date, e.memo, e.total_debits, other.account, e.categorized_by])
        return stmts
