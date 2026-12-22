"""A small local browser interface for trying the included sample data."""
from __future__ import annotations

import json
import threading
import webbrowser
from datetime import date, timedelta
from decimal import InvalidOperation
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from tempfile import NamedTemporaryFile, TemporaryDirectory
from urllib.parse import parse_qs, urlsplit

from .agent import AccountingAgent
from .categorizer import CompositeCategorizer, RuleCategorizer
from .chart_of_accounts import ChartOfAccounts
from .io import load_entries
from .models import money
from .sources.csv_source import CsvBankSource

DATA = Path(__file__).resolve().parent.parent / "data"
REPORTS = ("trial_balance", "income_statement", "balance_sheet", "cash_flow")
MAX_UPLOAD_BYTES = 5 * 1024 * 1024
MAX_REQUEST_BYTES = 12 * 1024 * 1024

PAGE = """<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>Accounting Agent - Test Interface</title>
  <style>
    body { font: 16px system-ui, sans-serif; max-width: 960px; margin: 2rem auto; padding: 0 1rem; color: #24292f; }
    form { display: flex; flex-wrap: wrap; align-items: end; gap: 1rem; padding: 1rem; background: #f6f8fa; border-radius: 8px; }
    label { display: grid; gap: .35rem; }
    input, button { font: inherit; padding: .5rem; }
    button { cursor: pointer; }
    .panel { margin: 1.5rem 0; }
    .help { color: #57606a; font-size: .9rem; }
    #status { margin: 1rem 0; white-space: pre-wrap; }
    section { margin-top: 1.5rem; }
    pre { overflow-x: auto; padding: 1rem; background: #f6f8fa; border-radius: 8px; }
  </style>
</head>
<body>
  <h1>Accounting Agent</h1>
  <p>Try the sample data or upload a bank statement CSV to run the accounting pipeline and inspect its reports.</p>
  <div class="panel">
    <h2>Try sample data</h2>
    <form id="sample-form">
      <button type="submit">Run included sample</button>
    </form>
  </div>
  <div class="panel">
    <h2>Upload your CSV</h2>
    <p class="help">CSV needs a date, description, and amount column, or separate debit and credit columns. Maximum file size: 5 MB. Leave report dates blank to use the file's date range.</p>
    <form id="upload-form">
      <label>Bank statement CSV <input name="file" type="file" accept=".csv,text/csv" required></label>
      <label>Bank account
        <select name="bank_account">
          <option value="1000">1000 - Checking</option>
          <option value="1010">1010 - Savings</option>
        </select>
      </label>
      <label>Opening cash at period start
        <input name="opening_cash" type="number" step="0.01" value="0.00">
      </label>
      <label>Report start (optional) <input name="start" type="date"></label>
      <label>Report end (optional) <input name="end" type="date"></label>
      <label>Date format
        <select name="date_format">
          <option value="">Auto-detect (ISO/month-first first)</option>
          <option value="%d/%m/%Y">Day/month/year</option>
          <option value="%m/%d/%Y">Month/day/year</option>
          <option value="%d-%b-%Y">Day-MonthName-Year</option>
          <option value="%b %d, %Y">MonthName Day, Year</option>
        </select>
      </label>
      <button type="submit">Upload and run</button>
    </form>
    <p class="help">Uploads are processed by this session's server and removed after the run. Use a redacted statement for testing; the default chart of accounts and categorization rules are used.</p>
  </div>
  <div id="status" role="status" aria-live="polite"></div>
  <div id="reports"></div>
  <script>
    const status = document.querySelector("#status");
    const reports = document.querySelector("#reports");
    async function runRequest(path, body, contentType, message) {
      status.textContent = message;
      reports.replaceChildren();
      try {
        const response = await fetch(path, {
          method: "POST",
          headers: {"Content-Type": contentType},
          body
        });
        const result = await response.json();
        if (!response.ok) throw new Error(result.error || "The run failed.");
        status.textContent = result.summary + "\\nPeriod: " + result.period +
          "\\nTransactions: " + result.transaction_count +
          "\\nNeeds review: " + result.review_count;
        for (const [name, text] of Object.entries(result.reports)) {
          const section = document.createElement("section");
          const heading = document.createElement("h2");
          const output = document.createElement("pre");
          heading.textContent = name.replaceAll("_", " ");
          output.textContent = text;
          section.append(heading, output);
          reports.append(section);
        }
        if (result.review_queue) {
          const section = document.createElement("section");
          const heading = document.createElement("h2");
          const output = document.createElement("pre");
          heading.textContent = "Review queue";
          output.textContent = result.review_queue;
          section.append(heading, output);
          reports.append(section);
        }
      } catch (error) {
        status.textContent = error.message || "The run failed.";
      }
    }

    document.querySelector("#sample-form").addEventListener("submit", (event) => {
      event.preventDefault();
      runRequest("/run", new URLSearchParams({
        start: "2026-01-01", end: "2026-03-31"
      }), "application/x-www-form-urlencoded", "Running included sample...");
    });

    document.querySelector("#upload-form").addEventListener("submit", async (event) => {
      event.preventDefault();
      const form = event.currentTarget;
      const file = form.elements.file.files[0];
      if (!file) {
        status.textContent = "Choose a CSV file first.";
        return;
      }
      if (file.size > 5 * 1024 * 1024) {
        status.textContent = "CSV files must be 5 MB or smaller.";
        return;
      }
      const payload = {
        csv: await file.text(),
        bank_account: form.elements.bank_account.value,
        opening_cash: form.elements.opening_cash.value,
        start: form.elements.start.value,
        end: form.elements.end.value,
        date_format: form.elements.date_format.value
      };
      runRequest("/upload", JSON.stringify(payload), "application/json", "Uploading and processing CSV...");
    });
  </script>
</body>
</html>
"""


def run_sample(start: date, end: date) -> dict[str, object]:
    chart = ChartOfAccounts.default()
    rules = RuleCategorizer.from_json(DATA / "categorization_rules.json", chart)
    agent = AccountingAgent(chart, CompositeCategorizer(rules))

    opening = json.loads((DATA / "opening_balances.json").read_text())
    agent.post_opening_balances(opening["balances"], date.fromisoformat(opening["as_of"]))
    result = agent.run(CsvBankSource(DATA / "sample_bank_statement.csv"))
    for entry in load_entries(DATA / "adjusting_entries.json"):
        agent.post_manual_entry(entry)

    with TemporaryDirectory() as output_dir:
        agent.export(output_dir, start, end)
        reports = {
            name: (Path(output_dir) / f"{name}.txt").read_text()
            for name in REPORTS
        }
        review_queue = (Path(output_dir) / "review_queue.csv").read_text()

    return {
        "summary": result.summary(),
        "period": f"{start} to {end}",
        "transaction_count": len(result.posted) + len(result.duplicates) + len(result.skipped),
        "review_count": len(result.needs_review),
        "reports": reports,
        "review_queue": review_queue,
    }


def run_uploaded_csv(
    csv_bytes: bytes,
    bank_account: str,
    opening_cash: str,
    start: date | None,
    end: date | None,
    date_format: str | None,
) -> dict[str, object]:
    if not csv_bytes:
        raise ValueError("The uploaded CSV is empty.")
    if len(csv_bytes) > MAX_UPLOAD_BYTES:
        raise ValueError("CSV files must be 5 MB or smaller.")
    if date_format and date_format not in {
        "%d/%m/%Y", "%m/%d/%Y", "%d-%b-%Y", "%b %d, %Y"
    }:
        raise ValueError("Choose a supported date format.")

    chart = ChartOfAccounts.default()
    try:
        account = chart.get(bank_account)
    except KeyError as exc:
        raise ValueError(str(exc)) from exc
    if not account.is_cash:
        raise ValueError("Choose a cash account, such as 1000 or 1010.")
    try:
        opening_amount = money(opening_cash)
    except (InvalidOperation, ValueError) as exc:
        raise ValueError("Opening cash must be a valid amount.") from exc

    with NamedTemporaryFile(suffix=".csv") as uploaded:
        uploaded.write(csv_bytes)
        uploaded.flush()
        transactions = CsvBankSource(
            uploaded.name, bank_account=bank_account, date_format=date_format or None
        ).fetch()
        if not transactions:
            raise ValueError("No transactions were found in the CSV.")
        start = start or min(txn.date for txn in transactions)
        end = end or max(txn.date for txn in transactions)
        if start > end:
            raise ValueError("Report start must be on or before report end.")

        rules = RuleCategorizer.from_json(DATA / "categorization_rules.json", chart)
        agent = AccountingAgent(chart, CompositeCategorizer(rules))
        if opening_amount:
            agent.post_opening_balances({bank_account: opening_amount}, start - timedelta(days=1))
        result = agent.run(transactions)
        with TemporaryDirectory() as output_dir:
            agent.export(output_dir, start, end)
            reports = {
                name: (Path(output_dir) / f"{name}.txt").read_text()
                for name in REPORTS
            }
            review_queue = (Path(output_dir) / "review_queue.csv").read_text()

    return {
        "summary": result.summary(),
        "period": f"{start} to {end}",
        "transaction_count": len(transactions),
        "review_count": len(result.needs_review),
        "reports": reports,
        "review_queue": review_queue,
    }


class RequestHandler(BaseHTTPRequestHandler):
    def _send(self, status: int, content_type: str, body: bytes) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        self.wfile.write(body)

    def _send_json(self, status: int, payload: dict[str, object]) -> None:
        body = json.dumps(payload).encode("utf-8")
        self._send(status, "application/json; charset=utf-8", body)

    def do_GET(self) -> None:
        if urlsplit(self.path).path != "/":
            self._send(404, "text/plain; charset=utf-8", b"Not found")
            return
        self._send(200, "text/html; charset=utf-8", PAGE.encode("utf-8"))

    def do_POST(self) -> None:
        path = urlsplit(self.path).path
        if path not in {"/run", "/upload"}:
            self._send_json(404, {"error": "Not found"})
            return
        origin = self.headers.get("Origin")
        host = self.headers.get("Host", "")
        if origin and origin not in {f"http://{host}", f"https://{host}"}:
            self._send_json(403, {"error": "Cross-origin requests are not allowed."})
            return
        try:
            length = int(self.headers.get("Content-Length", "0"))
        except ValueError:
            self._send_json(400, {"error": "Invalid request length."})
            return
        limit = 4096 if path == "/run" else MAX_REQUEST_BYTES
        if length > limit:
            self._send_json(413, {"error": "Request is too large."})
            return
        if length < 0:
            self._send_json(400, {"error": "Invalid request length."})
            return
        content_type = self.headers.get("Content-Type", "").split(";", 1)[0].strip().lower()
        expected_type = "application/x-www-form-urlencoded" if path == "/run" else "application/json"
        if content_type != expected_type:
            self._send_json(415, {"error": f"Expected {expected_type} request data."})
            return
        body = self.rfile.read(length)
        if path == "/upload":
            self._post_upload(body)
            return
        try:
            form = parse_qs(body.decode("utf-8"), strict_parsing=True)
            start = date.fromisoformat(form["start"][0])
            end = date.fromisoformat(form["end"][0])
        except (UnicodeDecodeError, ValueError, KeyError, IndexError):
            self._send_json(400, {"error": "Enter valid start and end dates."})
            return
        if start > end:
            self._send_json(400, {"error": "Period start must be on or before period end."})
            return
        self._send_json(200, run_sample(start, end))

    def _post_upload(self, body: bytes) -> None:
        try:
            payload = json.loads(body.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            self._send_json(400, {"error": "Invalid upload request."})
            return
        if not isinstance(payload, dict) or not isinstance(payload.get("csv"), str):
            self._send_json(400, {"error": "Choose a CSV file to upload."})
            return
        csv_bytes = payload["csv"].encode("utf-8")
        try:
            start_text = payload.get("start", "")
            end_text = payload.get("end", "")
            bank_account = payload.get("bank_account", "")
            opening_cash = payload.get("opening_cash", "0")
            date_format = payload.get("date_format", "")
            if not all(isinstance(value, str) for value in (
                start_text, end_text, bank_account, opening_cash, date_format
            )):
                self._send_json(400, {"error": "Check the upload settings."})
                return
            start = date.fromisoformat(start_text) if start_text else None
            end = date.fromisoformat(end_text) if end_text else None
            result = run_uploaded_csv(
                csv_bytes, bank_account, opening_cash, start, end, date_format
            )
        except (ValueError, KeyError, InvalidOperation, OSError, UnicodeDecodeError) as exc:
            self._send_json(400, {"error": str(exc) or "Check the CSV and run settings."})
            return
        self._send_json(200, result)

    def log_message(self, format: str, *args: object) -> None:
        print(f"Accounting Agent UI: {format % args}")


def serve(port: int = 8765) -> int:
    address = ("127.0.0.1", port)
    with ThreadingHTTPServer(address, RequestHandler) as server:
        url = f"http://{address[0]}:{server.server_address[1]}/"
        print(f"Accounting Agent test interface: {url}")
        threading.Timer(0.5, webbrowser.open, args=(url,)).start()
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            print("\nStopping Accounting Agent test interface.")
    return 0
