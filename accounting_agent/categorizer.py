"""Categorize bank transactions to an account in the chart.

Pipeline: rules first (deterministic, auditable), then an optional LLM fallback,
then the suspense account (flagged for review). Nothing is silently guessed.
"""
from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass, field
from decimal import Decimal
from pathlib import Path
from typing import Protocol

from .chart_of_accounts import SUSPENSE_ACCOUNT, ChartOfAccounts
from .models import BankTransaction, money


@dataclass(frozen=True)
class Categorization:
    account: str
    confidence: float
    method: str  # "rule:<name>", "llm", "fallback"
    reason: str = ""

    @property
    def needs_review(self) -> bool:
        return self.account == SUSPENSE_ACCOUNT or self.confidence < 0.8


class Categorizer(Protocol):
    def categorize(self, txn: BankTransaction) -> Categorization | None: ...


@dataclass
class Rule:
    name: str
    account: str
    keywords: list[str] = field(default_factory=list)  # any keyword matches (case-insensitive, whole word)
    direction: str = "any"  # "in" (deposits), "out" (payments) or "any"
    min_amount: Decimal | None = None  # compared to the absolute amount
    max_amount: Decimal | None = None
    priority: int = 100  # lower runs first

    def __post_init__(self):
        if self.direction not in ("in", "out", "any"):
            raise ValueError(f"Rule {self.name}: direction must be in/out/any")
        self._patterns = [re.compile(rf"\b{re.escape(k.lower())}\b") for k in self.keywords]

    def matches(self, txn: BankTransaction) -> bool:
        if self.direction == "in" and txn.amount <= 0:
            return False
        if self.direction == "out" and txn.amount >= 0:
            return False
        amt = abs(txn.amount)
        if self.min_amount is not None and amt < self.min_amount:
            return False
        if self.max_amount is not None and amt > self.max_amount:
            return False
        haystack = f"{txn.description} {txn.payee}".lower()
        return any(p.search(haystack) for p in self._patterns)


class RuleCategorizer:
    def __init__(self, rules: list[Rule], chart: ChartOfAccounts):
        for r in rules:
            chart.get(r.account)  # fail fast on a rule pointing at a missing account
        self.rules = sorted(rules, key=lambda r: r.priority)

    @classmethod
    def from_json(cls, path: str | Path, chart: ChartOfAccounts) -> "RuleCategorizer":
        raw = json.loads(Path(path).read_text())
        rules = [Rule(
            name=r["name"], account=r["account"], keywords=r.get("keywords", []),
            direction=r.get("direction", "any"),
            min_amount=money(r["min_amount"]) if "min_amount" in r else None,
            max_amount=money(r["max_amount"]) if "max_amount" in r else None,
            priority=r.get("priority", 100),
        ) for r in raw]
        return cls(rules, chart)

    def categorize(self, txn: BankTransaction) -> Categorization | None:
        for rule in self.rules:
            if rule.matches(txn):
                return Categorization(rule.account, 1.0, f"rule:{rule.name}")
        return None


class LLMCategorizer:
    """Ask Claude to pick an account for transactions no rule matched.

    Optional: needs `pip install anthropic` and credentials (`ant auth login` or ANTHROPIC_API_KEY).
    The model may only answer with a code from the chart (enforced by a JSON-schema enum).
    """

    MODEL = "claude-opus-5-5"

    def __init__(self, chart: ChartOfAccounts, client=None, model: str | None = None,
                 min_confidence: float = 0.8):
        self.chart = chart
        self.model = model or os.environ.get("ACCOUNTING_AGENT_MODEL", self.MODEL)
        self.min_confidence = min_confidence
        if client is None:
            import anthropic  # imported lazily so the rest of the agent has no hard dependency
            client = anthropic.Anthropic()
        self.client = client
        self._codes = [a.code for a in chart if a.code != SUSPENSE_ACCOUNT]
        chart_text = "\n".join(f"{a.code} {a.name} ({a.type.value}, {a.subtype})" for a in chart
                               if a.code != SUSPENSE_ACCOUNT)
        self._system = (
            "You are a bookkeeper categorizing one bank transaction into the chart of accounts below.\n"
            "Positive amounts are money received into the bank account; negative amounts are money paid out.\n"
            "Pick the single account for the other side of the entry (never the bank account itself). "
            "Give a confidence from 0 to 1; use a low confidence when the description is ambiguous "
            "rather than guessing, since low-confidence items go to a human for review.\n\n"
            f"Chart of accounts:\n{chart_text}"
        )

    def _schema(self) -> dict:
        return {
            "type": "object",
            "properties": {
                "account": {"type": "string", "enum": self._codes},
                "confidence": {"type": "number"},
                "reason": {"type": "string"},
            },
            "required": ["account", "confidence", "reason"],
            "additionalProperties": False,
        }

    def categorize(self, txn: BankTransaction) -> Categorization | None:
        prompt = (f"Date: {txn.date}\nDescription: {txn.description}\nPayee: {txn.payee or '-'}\n"
                  f"Amount: {txn.amount}\nBank account: {txn.bank_account}")
        response = self.client.beta.messages.create(
            model=self.model,
            max_tokens=1024,
            betas=["server-side-fallback-2026-07-01"],
            fallbacks="default",  # rerun on a fallback model if the request is declined
            output_config={"effort": "low", "format": {"type": "json_schema", "schema": self._schema()}},
            system=self._system,
            messages=[{"role": "user", "content": prompt}],
        )
        if response.stop_reason != "end_turn":
            return None  # refusal / max_tokens: leave it for review
        text = next((b.text for b in response.content if b.type == "text"), None)
        if not text:
            return None
        data = json.loads(text)
        account = data["account"]
        if account not in self.chart or account == txn.bank_account:
            return None
        confidence = max(0.0, min(1.0, float(data["confidence"])))
        return Categorization(account, confidence, "llm", data.get("reason", ""))


class CompositeCategorizer:
    """Try each categorizer in order; fall back to the suspense account."""

    def __init__(self, *categorizers: Categorizer):
        self.categorizers = [c for c in categorizers if c is not None]

    def categorize(self, txn: BankTransaction) -> Categorization:
        for c in self.categorizers:
            try:
                result = c.categorize(txn)
            except Exception as exc:  # an LLM outage must not stop the books
                result = None
                reason = f"{type(c).__name__} failed: {exc}"
            else:
                reason = ""
            if result is not None:
                return result
        return Categorization(SUSPENSE_ACCOUNT, 0.0, "fallback", reason or "no rule matched")
