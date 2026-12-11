"""Chart of accounts: lookup plus a default small-business chart."""
from __future__ import annotations

import json
from pathlib import Path

from .models import Account, AccountType, CashFlowClass

A, L, E, I, X = (AccountType.ASSET, AccountType.LIABILITY, AccountType.EQUITY,
                 AccountType.INCOME, AccountType.EXPENSE)
OP, INV, FIN, CASH = (CashFlowClass.OPERATING, CashFlowClass.INVESTING,
                      CashFlowClass.FINANCING, CashFlowClass.CASH)

# ASSUMPTION: a generic service-business chart. Replace via a JSON file for a real client.
DEFAULT_ACCOUNTS = [
    Account("1000", "Cash - Checking", A, "Current Asset", CASH),
    Account("1010", "Cash - Savings", A, "Current Asset", CASH),
    Account("1100", "Accounts Receivable", A, "Current Asset", OP),
    Account("1200", "Prepaid Expenses", A, "Current Asset", OP),
    Account("1500", "Equipment", A, "Fixed Asset", INV),
    Account("1510", "Accumulated Depreciation", A, "Fixed Asset", INV),
    Account("2000", "Accounts Payable", L, "Current Liability", OP),
    Account("2100", "Credit Card Payable", L, "Current Liability", OP),
    Account("2200", "Sales Tax Payable", L, "Current Liability", OP),
    Account("2500", "Loan Payable", L, "Long Term Liability", FIN),
    Account("3000", "Owner's Capital", E, "Equity", FIN),
    Account("3100", "Owner's Drawings", E, "Equity", FIN),
    Account("3900", "Retained Earnings", E, "Equity", FIN),
    Account("4000", "Sales Revenue", I, "Income", OP),
    Account("4100", "Service Revenue", I, "Income", OP),
    Account("4900", "Interest Income", I, "Other Income", OP),
    Account("5000", "Cost of Goods Sold", X, "Cost of Goods Sold", OP),
    Account("6000", "Rent Expense", X, "Expense", OP),
    Account("6100", "Utilities Expense", X, "Expense", OP),
    Account("6200", "Salaries and Wages", X, "Expense", OP),
    Account("6300", "Office Supplies", X, "Expense", OP),
    Account("6400", "Software and Subscriptions", X, "Expense", OP),
    Account("6500", "Advertising and Marketing", X, "Expense", OP),
    Account("6600", "Travel and Meals", X, "Expense", OP),
    Account("6700", "Bank Fees", X, "Expense", OP),
    Account("6800", "Professional Fees", X, "Expense", OP),
    Account("6900", "Insurance Expense", X, "Expense", OP),
    Account("7000", "Interest Expense", X, "Other Expense", OP),
    Account("7100", "Depreciation Expense", X, "Expense", OP),
    # Suspense: where the agent parks anything it cannot categorize confidently.
    Account("9999", "Uncategorized - Needs Review", A, "Current Asset", OP),
]

SUSPENSE_ACCOUNT = "9999"


class ChartOfAccounts:
    def __init__(self, accounts: list[Account]):
        self._by_code: dict[str, Account] = {}
        for acct in accounts:
            if acct.code in self._by_code:
                raise ValueError(f"Duplicate account code {acct.code}")
            self._by_code[acct.code] = acct

    @classmethod
    def default(cls) -> "ChartOfAccounts":
        return cls(DEFAULT_ACCOUNTS)

    @classmethod
    def from_json(cls, path: str | Path) -> "ChartOfAccounts":
        rows = json.loads(Path(path).read_text())
        return cls([
            Account(r["code"], r["name"], AccountType(r["type"]), r.get("subtype", ""),
                    CashFlowClass(r.get("cash_flow", "Operating")))
            for r in rows
        ])

    def get(self, code: str) -> Account:
        try:
            return self._by_code[code]
        except KeyError:
            raise KeyError(f"Unknown account code {code}") from None

    def find_by_name(self, name: str) -> Account | None:
        lname = name.strip().lower()
        for acct in self._by_code.values():
            if acct.name.lower() == lname:
                return acct
        return None

    def __contains__(self, code: str) -> bool:
        return code in self._by_code

    def __iter__(self):
        return iter(sorted(self._by_code.values(), key=lambda a: a.code))
