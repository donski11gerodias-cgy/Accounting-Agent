from __future__ import annotations

from typing import Iterable, Protocol

from ..models import BankTransaction


class TransactionSource(Protocol):
    """Anything that can produce bank transactions: a CSV export, a bank feed, QuickBooks, ..."""

    def fetch(self) -> Iterable[BankTransaction]: ...
