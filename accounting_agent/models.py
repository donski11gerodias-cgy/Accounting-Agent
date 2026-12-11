"""Core double-entry data model."""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
from enum import Enum

ZERO = Decimal("0.00")
CENT = Decimal("0.01")


def money(value) -> Decimal:
    """Parse a number/string into a 2-decimal Decimal (handles '$1,234.50' and '(12.00)')."""
    if isinstance(value, Decimal):
        return value.quantize(CENT)
    text = str(value).strip().replace("$", "").replace(",", "")
    negative = text.startswith("(") and text.endswith(")")
    if negative:
        text = text[1:-1]
    amount = Decimal(text or "0").quantize(CENT)
    return -amount if negative else amount


class AccountType(str, Enum):
    ASSET = "Asset"
    LIABILITY = "Liability"
    EQUITY = "Equity"
    INCOME = "Income"
    EXPENSE = "Expense"

    @property
    def normal_debit(self) -> bool:
        """Assets and expenses carry debit balances; the rest carry credit balances."""
        return self in (AccountType.ASSET, AccountType.EXPENSE)


class CashFlowClass(str, Enum):
    OPERATING = "Operating"
    INVESTING = "Investing"
    FINANCING = "Financing"
    CASH = "Cash"  # the account is itself cash / cash equivalent


@dataclass(frozen=True)
class Account:
    code: str
    name: str
    type: AccountType
    subtype: str = ""  # e.g. "Current Asset", "Fixed Asset", "Long Term Liability"
    cash_flow: CashFlowClass = CashFlowClass.OPERATING

    @property
    def is_cash(self) -> bool:
        return self.cash_flow == CashFlowClass.CASH


@dataclass(frozen=True)
class BankTransaction:
    """One line from a bank feed. amount > 0 is money in, amount < 0 is money out."""

    id: str
    date: date
    description: str
    amount: Decimal
    bank_account: str  # account code of the bank/cash account
    payee: str = ""
    reference: str = ""


@dataclass(frozen=True)
class JournalLine:
    account: str  # account code
    debit: Decimal = ZERO
    credit: Decimal = ZERO
    memo: str = ""

    def __post_init__(self):
        if self.debit < 0 or self.credit < 0:
            raise ValueError("Debit and credit amounts must be non-negative")
        if self.debit and self.credit:
            raise ValueError("A journal line is either a debit or a credit, not both")


class UnbalancedEntryError(ValueError):
    pass


@dataclass
class JournalEntry:
    id: str
    date: date
    memo: str
    lines: list[JournalLine] = field(default_factory=list)
    source_id: str = ""  # bank transaction id this entry came from, if any
    needs_review: bool = False
    categorized_by: str = ""  # "rule:<name>", "llm", "manual", "fallback"

    @property
    def total_debits(self) -> Decimal:
        return sum((l.debit for l in self.lines), ZERO)

    @property
    def total_credits(self) -> Decimal:
        return sum((l.credit for l in self.lines), ZERO)

    def validate(self) -> None:
        if len(self.lines) < 2:
            raise UnbalancedEntryError(f"Entry {self.id} needs at least two lines")
        if self.total_debits != self.total_credits:
            raise UnbalancedEntryError(
                f"Entry {self.id} is unbalanced: debits {self.total_debits} != credits {self.total_credits}"
            )
        if self.total_debits == ZERO:
            raise UnbalancedEntryError(f"Entry {self.id} has zero value")
