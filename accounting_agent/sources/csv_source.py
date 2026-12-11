"""Import bank statement CSV exports.

Handles the two common layouts:
  * a single signed Amount column (negative = money out), or
  * separate Debit/Withdrawal and Credit/Deposit columns.
Column names are matched case-insensitively against common aliases.
"""
from __future__ import annotations

import csv
import hashlib
from datetime import date, datetime
from pathlib import Path

from ..models import ZERO, BankTransaction, money

DATE_ALIASES = ["date", "transaction date", "posted date", "posting date", "value date"]
DESC_ALIASES = ["description", "details", "narrative", "memo", "transaction description"]
AMOUNT_ALIASES = ["amount", "transaction amount"]
OUT_ALIASES = ["debit", "withdrawal", "withdrawals", "money out", "paid out"]
IN_ALIASES = ["credit", "deposit", "deposits", "money in", "paid in"]
PAYEE_ALIASES = ["payee", "name", "merchant", "counterparty"]
REF_ALIASES = ["reference", "ref", "check number", "cheque number", "id", "transaction id"]
DATE_FORMATS = ["%Y-%m-%d", "%m/%d/%Y", "%d/%m/%Y", "%m/%d/%y", "%d-%b-%Y", "%b %d, %Y"]


def _parse_date(text: str, fmt: str | None) -> date:
    text = text.strip()
    for f in ([fmt] if fmt else DATE_FORMATS):
        try:
            return datetime.strptime(text, f).date()
        except ValueError:
            continue
    raise ValueError(f"Unrecognised date {text!r}; pass date_format=")


def _pick(headers: dict[str, str], aliases: list[str]) -> str | None:
    for a in aliases:
        if a in headers:
            return headers[a]
    return None


class CsvBankSource:
    def __init__(self, path: str | Path, bank_account: str = "1000", date_format: str | None = None):
        self.path = Path(path)
        self.bank_account = bank_account
        # ASSUMPTION: without date_format we try ISO and US (m/d/Y) before d/m/Y; set it for non-US banks.
        self.date_format = date_format

    def fetch(self) -> list[BankTransaction]:
        with self.path.open(newline="", encoding="utf-8-sig") as fh:
            reader = csv.DictReader(fh)
            headers = {h.strip().lower(): h for h in (reader.fieldnames or [])}
            date_col = _pick(headers, DATE_ALIASES)
            desc_col = _pick(headers, DESC_ALIASES)
            amt_col = _pick(headers, AMOUNT_ALIASES)
            out_col = _pick(headers, OUT_ALIASES)
            in_col = _pick(headers, IN_ALIASES)
            payee_col = _pick(headers, PAYEE_ALIASES)
            ref_col = _pick(headers, REF_ALIASES)
            if not date_col or not desc_col or not (amt_col or out_col or in_col):
                raise ValueError(f"{self.path}: need date, description and amount (or debit/credit) columns")

            txns = []
            for n, row in enumerate(reader, start=2):
                if not any((v or "").strip() for v in row.values()):
                    continue
                if amt_col:
                    amount = money(row[amt_col])
                else:
                    out_amt = money(row.get(out_col) or 0) if out_col else ZERO
                    in_amt = money(row.get(in_col) or 0) if in_col else ZERO
                    amount = in_amt - abs(out_amt)
                d = _parse_date(row[date_col], self.date_format)
                desc = row[desc_col].strip()
                ref = (row.get(ref_col) or "").strip() if ref_col else ""
                # Stable id so re-importing the same file does not double-post.
                key = f"{self.bank_account}|{d}|{desc}|{amount}|{ref}|{n}"
                txn_id = ref or hashlib.sha1(key.encode()).hexdigest()[:12]
                txns.append(BankTransaction(
                    id=txn_id, date=d, description=desc, amount=amount,
                    bank_account=self.bank_account,
                    payee=(row.get(payee_col) or "").strip() if payee_col else "",
                    reference=ref,
                ))
            return txns
