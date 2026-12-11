"""General ledger: posts balanced journal entries and answers balance queries."""
from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from .chart_of_accounts import ChartOfAccounts
from .models import ZERO, JournalEntry


@dataclass(frozen=True)
class LedgerPosting:
    entry_id: str
    date: date
    memo: str
    account: str
    debit: Decimal
    credit: Decimal


class GeneralLedger:
    def __init__(self, chart: ChartOfAccounts):
        self.chart = chart
        self.entries: list[JournalEntry] = []
        self._entry_ids: set[str] = set()
        self._source_ids: set[str] = set()

    def post(self, entry: JournalEntry) -> None:
        """Validate and post an entry. Rejects unbalanced entries, unknown accounts and duplicates."""
        entry.validate()
        for line in entry.lines:
            self.chart.get(line.account)  # raises on unknown account
        if entry.id in self._entry_ids:
            raise ValueError(f"Journal entry {entry.id} already posted")
        if entry.source_id and entry.source_id in self._source_ids:
            raise ValueError(f"Bank transaction {entry.source_id} already posted")
        self.entries.append(entry)
        self._entry_ids.add(entry.id)
        if entry.source_id:
            self._source_ids.add(entry.source_id)

    def has_source(self, source_id: str) -> bool:
        return source_id in self._source_ids

    def postings(self, start: date | None = None, end: date | None = None) -> list[LedgerPosting]:
        out = []
        for e in sorted(self.entries, key=lambda e: (e.date, e.id)):
            if (start and e.date < start) or (end and e.date > end):
                continue
            for l in e.lines:
                out.append(LedgerPosting(e.id, e.date, e.memo, l.account, l.debit, l.credit))
        return out

    def debit_credit_totals(self, start: date | None = None, end: date | None = None) -> dict[str, tuple[Decimal, Decimal]]:
        totals: dict[str, list[Decimal]] = defaultdict(lambda: [ZERO, ZERO])
        for p in self.postings(start, end):
            totals[p.account][0] += p.debit
            totals[p.account][1] += p.credit
        return {k: (v[0], v[1]) for k, v in totals.items()}

    def balance(self, code: str, start: date | None = None, end: date | None = None) -> Decimal:
        """Balance in the account's normal direction (positive = normal balance)."""
        acct = self.chart.get(code)
        dr, cr = self.debit_credit_totals(start, end).get(code, (ZERO, ZERO))
        return dr - cr if acct.type.normal_debit else cr - dr

    def account_history(self, code: str, end: date | None = None) -> list[tuple[LedgerPosting, Decimal]]:
        """Postings to one account with a running balance (the classic ledger card)."""
        acct = self.chart.get(code)
        running = ZERO
        rows = []
        for p in self.postings(end=end):
            if p.account != code:
                continue
            delta = p.debit - p.credit if acct.type.normal_debit else p.credit - p.debit
            running += delta
            rows.append((p, running))
        return rows
