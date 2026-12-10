"""Checks that the reconciliation balances and that each matching rule does its job."""
from pathlib import Path

import pytest

from reconcile import run

ROOT = Path(__file__).resolve().parent.parent


@pytest.fixture(scope="module")
def result(tmp_path_factory):
    return run(ROOT / "data", tmp_path_factory.mktemp("out"))


def test_reconciliation_balances(result):
    assert result["difference"] == 0


def test_batch_payments_match_one_bank_line_to_many_ledger_lines(result):
    batches = [m for m in result["matches"] if m["rule"].startswith("2")]
    assert len(batches) == 2
    assert all(len(m["bank_ids"]) == 1 and len(m["gl_ids"]) > 1 for m in batches)


def test_missing_references_matched_on_amount_and_date(result):
    assert sum(m["rule"].startswith("3") for m in result["matches"]) == 3


def test_mistyped_amount_is_flagged_not_cleared(result):
    errors = result["errors"]
    assert len(errors) == 1 and errors.iloc[0]["difference"] == 90.0


def test_duplicate_posting_is_detected(result):
    cats = result["open_ledger"]["category"].tolist()
    assert cats.count("Duplicate posting: reverse") == 1


def test_timing_differences(result):
    cats = result["open_ledger"]["category"].tolist()
    assert cats.count("Deposit in transit") == 1 and cats.count("Outstanding payment") == 2


def test_bank_only_items_get_journals(result):
    cats = set(result["open_bank"]["category"])
    assert cats == {"Bank charges not yet booked", "Bank interest not yet booked",
                    "Direct debit not yet booked", "Unidentified receipt"}
    assert len(result["journals"]) == 6
