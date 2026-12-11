"""Load manual / adjusting journal entries from JSON."""
from __future__ import annotations

import json
from datetime import date
from pathlib import Path

from .models import JournalEntry, JournalLine, money


def load_entries(path: str | Path) -> list[JournalEntry]:
    out = []
    for raw in json.loads(Path(path).read_text()):
        lines = [JournalLine(l["account"], debit=money(l.get("debit", 0)), credit=money(l.get("credit", 0)),
                             memo=l.get("memo", "")) for l in raw["lines"]]
        out.append(JournalEntry(id=raw["id"], date=date.fromisoformat(raw["date"]), memo=raw.get("memo", ""),
                                lines=lines, categorized_by="manual"))
    return out
