from datetime import date

import pytest

from accounting_agent.web import run_sample, run_uploaded_csv


def test_browser_sample_run_returns_reports_and_review_queue():
    result = run_sample(date(2026, 1, 1), date(2026, 3, 31))

    assert "Posted 40 entries" in result["summary"]
    assert result["review_count"] == 1
    assert set(result["reports"]) == {
        "trial_balance", "income_statement", "balance_sheet", "cash_flow"
    }
    assert "[OK] debits equal credits" in result["reports"]["trial_balance"]
    assert "TX0037" in result["review_queue"]


def test_uploaded_csv_infers_date_range_and_returns_reports():
    csv = b"Date,Description,Amount,Reference\n2026-03-01,Customer invoice,1000,INV1\n2026-03-02,Rent,-500,RNT1\n"

    result = run_uploaded_csv(csv, "1000", "2000", None, None, None)

    assert result["transaction_count"] == 2
    assert result["period"] == "2026-03-01 to 2026-03-02"
    assert result["review_count"] == 0
    assert "Opening Cash" in result["reports"]["cash_flow"]
    assert "2,000.00" in result["reports"]["cash_flow"]
    assert "assets equal liabilities plus equity" in result["reports"]["balance_sheet"]


def test_upload_requires_cash_account():
    with pytest.raises(ValueError, match="Choose a cash account"):
        run_uploaded_csv(b"Date,Description,Amount\n", "6000", "0", None, None, None)
