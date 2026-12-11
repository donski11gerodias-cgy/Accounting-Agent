"""Turn a categorized bank transaction into a balanced journal entry."""
from __future__ import annotations

from .categorizer import Categorization
from .models import BankTransaction, JournalEntry, JournalLine


def entry_for(txn: BankTransaction, cat: Categorization) -> JournalEntry:
    amt = abs(txn.amount)
    if txn.amount > 0:  # money in: Dr Bank, Cr income/liability/equity/etc.
        lines = [JournalLine(txn.bank_account, debit=amt, memo=txn.description),
                 JournalLine(cat.account, credit=amt, memo=txn.description)]
    else:  # money out: Dr expense/asset/liability, Cr Bank
        lines = [JournalLine(cat.account, debit=amt, memo=txn.description),
                 JournalLine(txn.bank_account, credit=amt, memo=txn.description)]
    return JournalEntry(
        id=f"JE-{txn.id}", date=txn.date, memo=txn.description, lines=lines,
        source_id=txn.id, needs_review=cat.needs_review, categorized_by=cat.method,
    )
