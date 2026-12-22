# Accounting-Agent

An autonomous accounting agent that takes bank transactions in and produces a full set of books:

1. **Extract** bank transactions (bank statement CSV export today; the source is pluggable so a QuickBooks or bank-feed source can be added).
2. **Categorize** each transaction: deterministic keyword rules first, then an optional Claude fallback, then a *needs review* suspense account. Nothing is silently guessed.
3. **Journalize** each transaction as a balanced double-entry journal entry.
4. **Post** entries to the **general ledger** (rejects unbalanced entries, unknown accounts and re-imported transactions).
5. **Report**: Trial Balance, Income Statement, Statement of Financial Position and Cash Flow Statement (direct method), each with built-in tie-out checks.

## Quick start

Requires Python 3.10+. No third-party packages are needed for the core.

```bash
python -m accounting_agent run --start 2026-01-01 --end 2026-03-31 \
    --adjustments data/adjusting_entries.json --out output
```

This runs the included sample (a small service business, Q1 2026) and writes to `output/`:

| File | What it is |
|---|---|
| `trial_balance.txt/.json` | Trial balance as of the end date |
| `income_statement.txt/.json` | Revenue, expenses, gross/operating/net income for the period |
| `balance_sheet.txt/.json` | Statement of Financial Position as of the end date |
| `cash_flow.txt/.json` | Cash Flow Statement, direct method, with opening/closing cash reconciliation |
| `journal_entries.csv` | Every journal entry line, with how it was categorized |
| `general_ledger.csv` | Ledger card per account with running balance |
| `review_queue.csv` | Entries parked in suspense or categorized with low confidence |

### Browser test interface

To try the included sample in a browser, start the local interface:

```bash
python -m accounting_agent web
```

It opens `http://127.0.0.1:8765/`. Click **Run included sample**, or upload a bank statement CSV (up to 5 MB) to run your own transactions through the pipeline. The upload form accepts the same CSV columns described below, lets you choose the cash account and date format, and infers the reporting period if dates are left blank. It displays the generated statements and review queue. Uploaded files are processed temporarily and removed after the run. The server listens on this computer only and stops when you press Ctrl+C in the terminal.

To run it in GitHub Codespaces, create a Codespace from the repository branch containing these changes, then run `python -m accounting_agent web` in its terminal. Codespaces forwards port 8765 and opens the test interface preview.

### Your own data

```bash
python -m accounting_agent run --csv checking.csv:1000 savings.csv:1010 \
    --rules my_rules.json --opening my_opening.json --start 2026-01-01 --end 2026-12-31
```

* **CSV layout**: either one signed `Amount` column (negative = money out) or separate `Debit/Withdrawal` and `Credit/Deposit` columns. Date, description, payee and reference columns are matched by common names. Use `--date-format %d/%m/%Y` for day-first dates.
* **Rules** (`data/categorization_rules.json`): keywords (whole-word, case-insensitive), `direction` (`in`/`out`/`any`), optional `min_amount`/`max_amount`, `priority` (lower runs first).
* **Chart of accounts**: a default small-business chart is built in (`accounting_agent/chart_of_accounts.py`); pass `--chart` with a JSON list to use your own.
* **Opening balances**: normal-side balances; any difference is posted to Owner's Capital (3000).
* **Adjusting entries** (depreciation, accruals): a JSON list of balanced entries, `--adjustments`.

### Claude fallback for uncategorized transactions

```bash
pip install anthropic
ant auth login          # or set ANTHROPIC_API_KEY
python -m accounting_agent run ... --llm
```

Transactions no rule matches are sent to Claude (`claude-opus-5-5`, override with `ACCOUNTING_AGENT_MODEL`) with the chart of accounts. The answer is constrained by a JSON schema to a valid account code; anything under 0.8 confidence, refused, or failed goes to the review queue instead.

## Design

```
sources/ (CSV, ...) -> categorizer (rules -> LLM -> suspense) -> journalizer -> GeneralLedger -> reports
```

* Money is `Decimal`, never float.
* Every journal entry must balance; the ledger refuses anything else.
* Bank transactions get stable ids, so importing the same statement twice does not double-post.
* Corrections are made with reclassification entries (`AccountingAgent.reclassify`), never by editing posted entries, so the audit trail is kept.
* Retained earnings are computed from income and expense accounts (no closing entries yet).

## Assumptions in this first version

* A generic service-business chart of accounts; replace it for a real client.
* Cash basis from the bank feed: receipts go straight to revenue and payments to expense, so there is no accounts receivable or payable matching yet.
* Cash flow uses the direct method, classified by each counter-account's cash-flow class (operating, investing, financing).
* Without `--date-format`, ambiguous dates like `03/04/2026` are read month-first.
* State lives in memory for one run; there is no database yet.

## Tests

```bash
pip install pytest
python -m pytest
```
