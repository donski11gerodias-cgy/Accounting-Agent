"""Financial statements built from the general ledger.

All statements are derived from posted journal entries only, so they always tie out:
  * Trial Balance: total debits == total credits
  * Statement of Financial Position: assets == liabilities + equity
  * Cash Flow Statement: opening cash + net change == closing cash
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, timedelta
from decimal import Decimal

from .ledger import GeneralLedger
from .models import ZERO, AccountType, CashFlowClass


@dataclass
class Line:
    label: str
    amount: Decimal
    code: str = ""


@dataclass
class Section:
    title: str
    lines: list[Line] = field(default_factory=list)

    @property
    def total(self) -> Decimal:
        return sum((l.amount for l in self.lines), ZERO)


@dataclass
class Statement:
    title: str
    period: str
    sections: list[Section]
    totals: dict[str, Decimal]
    checks: dict[str, bool] = field(default_factory=dict)

    def to_dict(self) -> dict:
        return {
            "title": self.title, "period": self.period,
            "sections": [{"title": s.title, "total": str(s.total),
                          "lines": [{"code": l.code, "label": l.label, "amount": str(l.amount)} for l in s.lines]}
                         for s in self.sections],
            "totals": {k: str(v) for k, v in self.totals.items()},
            "checks": self.checks,
        }

    def render(self, width: int = 60) -> str:
        fmt = lambda d: f"{d:,.2f}" if d >= 0 else f"({-d:,.2f})"
        out = [self.title, self.period, "=" * width]
        for s in self.sections:
            out.append(s.title)
            for l in s.lines:
                label = f"  {l.code + ' ' if l.code else ''}{l.label}"
                out.append(f"{label:<{width - 16}}{fmt(l.amount):>16}")
            out.append(f"{'  Total ' + s.title:<{width - 16}}{fmt(s.total):>16}")
            out.append("")
        out.append("-" * width)
        for k, v in self.totals.items():
            out.append(f"{k:<{width - 16}}{fmt(v):>16}")
        for k, ok in self.checks.items():
            out.append(f"[{'OK' if ok else 'FAIL'}] {k}")
        return "\n".join(out)


@dataclass
class TrialBalanceRow:
    code: str
    name: str
    debit: Decimal
    credit: Decimal


@dataclass
class TrialBalance:
    as_of: date
    rows: list[TrialBalanceRow]

    @property
    def total_debits(self) -> Decimal:
        return sum((r.debit for r in self.rows), ZERO)

    @property
    def total_credits(self) -> Decimal:
        return sum((r.credit for r in self.rows), ZERO)

    @property
    def balanced(self) -> bool:
        return self.total_debits == self.total_credits

    def to_dict(self) -> dict:
        return {"title": "Trial Balance", "as_of": str(self.as_of),
                "rows": [{"code": r.code, "name": r.name, "debit": str(r.debit), "credit": str(r.credit)}
                         for r in self.rows],
                "total_debits": str(self.total_debits), "total_credits": str(self.total_credits),
                "balanced": self.balanced}

    def render(self) -> str:
        out = ["Trial Balance", f"As of {self.as_of}", "=" * 72,
               f"{'Code':<6}{'Account':<36}{'Debit':>15}{'Credit':>15}"]
        for r in self.rows:
            dr = f"{r.debit:,.2f}" if r.debit else ""
            cr = f"{r.credit:,.2f}" if r.credit else ""
            out.append(f"{r.code:<6}{r.name[:35]:<36}{dr:>15}{cr:>15}")
        out += ["-" * 72, f"{'':<6}{'Totals':<36}{self.total_debits:>15,.2f}{self.total_credits:>15,.2f}",
                f"[{'OK' if self.balanced else 'FAIL'}] debits equal credits"]
        return "\n".join(out)


def trial_balance(ledger: GeneralLedger, as_of: date) -> TrialBalance:
    rows = []
    totals = ledger.debit_credit_totals(end=as_of)
    for acct in ledger.chart:
        dr, cr = totals.get(acct.code, (ZERO, ZERO))
        net = dr - cr
        if net == ZERO:
            continue
        rows.append(TrialBalanceRow(acct.code, acct.name, net if net > 0 else ZERO, -net if net < 0 else ZERO))
    return TrialBalance(as_of, rows)


def _period(start: date, end: date) -> str:
    return f"For the period {start} to {end}"


def net_income(ledger: GeneralLedger, start: date | None, end: date) -> Decimal:
    total = ZERO
    for acct in ledger.chart:
        if acct.type == AccountType.INCOME:
            total += ledger.balance(acct.code, start, end)
        elif acct.type == AccountType.EXPENSE:
            total -= ledger.balance(acct.code, start, end)
    return total


def income_statement(ledger: GeneralLedger, start: date, end: date) -> Statement:
    revenue, other_income = Section("Revenue"), Section("Other Income")
    cogs, opex, other_exp = Section("Cost of Goods Sold"), Section("Operating Expenses"), Section("Other Expenses")
    for acct in ledger.chart:
        bal = ledger.balance(acct.code, start, end)
        if bal == ZERO:
            continue
        line = Line(acct.name, bal, acct.code)
        if acct.type == AccountType.INCOME:
            (other_income if acct.subtype == "Other Income" else revenue).lines.append(line)
        elif acct.type == AccountType.EXPENSE:
            if acct.subtype == "Cost of Goods Sold":
                cogs.lines.append(line)
            elif acct.subtype == "Other Expense":
                other_exp.lines.append(line)
            else:
                opex.lines.append(line)
    gross = revenue.total - cogs.total
    operating = gross - opex.total
    ni = operating + other_income.total - other_exp.total
    return Statement(
        "Income Statement", _period(start, end),
        [s for s in (revenue, cogs, opex, other_income, other_exp) if s.lines],
        {"Gross Profit": gross, "Operating Income": operating, "Net Income": ni},
        {"net income agrees to ledger": ni == net_income(ledger, start, end)},
    )


def balance_sheet(ledger: GeneralLedger, as_of: date, period_start: date | None = None) -> Statement:
    """Statement of Financial Position. Earnings are not closed out, so retained earnings are
    computed: prior-period earnings plus current-period net income."""
    cur_assets, fixed_assets = Section("Current Assets"), Section("Non-current Assets")
    cur_liab, lt_liab = Section("Current Liabilities"), Section("Non-current Liabilities")
    equity = Section("Equity")
    for acct in ledger.chart:
        bal = ledger.balance(acct.code, end=as_of)
        if bal == ZERO or acct.type in (AccountType.INCOME, AccountType.EXPENSE):
            continue
        line = Line(acct.name, bal, acct.code)
        if acct.type == AccountType.ASSET:
            (cur_assets if acct.subtype in ("Current Asset", "") else fixed_assets).lines.append(line)
        elif acct.type == AccountType.LIABILITY:
            (lt_liab if acct.subtype == "Long Term Liability" else cur_liab).lines.append(line)
        else:
            equity.lines.append(line)
    if period_start:
        prior = net_income(ledger, None, period_start - timedelta(days=1))
        if prior:
            equity.lines.append(Line("Retained Earnings (prior periods)", prior))
        equity.lines.append(Line("Net Income (current period)", net_income(ledger, period_start, as_of)))
    else:
        equity.lines.append(Line("Retained Earnings (net income to date)", net_income(ledger, None, as_of)))
    assets = cur_assets.total + fixed_assets.total
    liabilities = cur_liab.total + lt_liab.total
    return Statement(
        "Statement of Financial Position", f"As of {as_of}",
        [s for s in (cur_assets, fixed_assets, cur_liab, lt_liab, equity) if s.lines],
        {"Total Assets": assets, "Total Liabilities": liabilities, "Total Equity": equity.total,
         "Total Liabilities and Equity": liabilities + equity.total},
        {"assets equal liabilities plus equity": assets == liabilities + equity.total},
    )


def cash_flow_statement(ledger: GeneralLedger, start: date, end: date) -> Statement:
    """Direct method. Every entry that touches a cash account is split by its non-cash lines;
    each line's (credit - debit) is the cash it brought in, classed by that account's cash-flow class.
    Transfers between cash accounts net to zero and are left out."""
    cash_codes = {a.code for a in ledger.chart if a.is_cash}
    buckets: dict[CashFlowClass, dict[str, Decimal]] = {
        CashFlowClass.OPERATING: {}, CashFlowClass.INVESTING: {}, CashFlowClass.FINANCING: {}}
    for entry in ledger.entries:
        if not (start <= entry.date <= end):
            continue
        if not any(l.account in cash_codes for l in entry.lines):
            continue
        for l in entry.lines:
            if l.account in cash_codes:
                continue
            acct = ledger.chart.get(l.account)
            b = buckets[acct.cash_flow]
            b[acct.code] = b.get(acct.code, ZERO) + l.credit - l.debit
    sections = []
    titles = {CashFlowClass.OPERATING: "Operating Activities", CashFlowClass.INVESTING: "Investing Activities",
              CashFlowClass.FINANCING: "Financing Activities"}
    for cls, title in titles.items():
        sec = Section(title)
        for code in sorted(buckets[cls]):
            amt = buckets[cls][code]
            if amt == ZERO:
                continue
            acct = ledger.chart.get(code)
            verb = "Received from" if amt > 0 else "Paid for"
            sec.lines.append(Line(f"{verb} {acct.name}", amt, code))
        sections.append(sec)
    net = sum((s.total for s in sections), ZERO)
    opening = sum((ledger.balance(c, end=start - timedelta(days=1)) for c in cash_codes), ZERO)
    closing = sum((ledger.balance(c, end=end) for c in cash_codes), ZERO)
    return Statement(
        "Cash Flow Statement (Direct Method)", _period(start, end), sections,
        {"Net Cash from Operating": sections[0].total, "Net Cash from Investing": sections[1].total,
         "Net Cash from Financing": sections[2].total, "Net Change in Cash": net,
         "Opening Cash": opening, "Closing Cash": closing},
        {"opening cash plus net change equals closing cash": opening + net == closing},
    )
