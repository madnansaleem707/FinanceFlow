"""Full regression suite against the deterministic sample-data answer key."""
import json
import re
import sys
import unittest
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
KEY = ROOT / "data" / "answer_key"
REQUIRED = [
    "expected_matches.csv",
    "expected_invoice_status.csv",
    "expected_flags.csv",
    "expected_pdf_extraction.json",
    "expected_summary.json",
]
sys.path.insert(0, str(ROOT))
from agents import load_sample_data, run_financeflow


def _norm(value):
    if pd.isna(value):
        return ""
    return re.sub(r"[^a-z0-9]", "", str(value).casefold())


def _invoice_list(value):
    if pd.isna(value) or str(value).strip().casefold() in ("", "nan", "none"):
        return []
    if isinstance(value, (list, tuple)):
        return sorted(_norm(x) for x in value if _norm(x))
    return sorted(_norm(x) for x in re.split(r"[,;|]", str(value)) if _norm(x))


@unittest.skipUnless(all((KEY / name).exists() for name in REQUIRED),
                     "Blocked: data/answer_key/ is missing from the supplied project ZIP.")
class FinanceFlowAnswerKeyTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.result = run_financeflow(load_sample_data())
        cls.matches = pd.read_csv(KEY / "expected_matches.csv")
        cls.invoices = pd.read_csv(KEY / "expected_invoice_status.csv")
        cls.flags = pd.read_csv(KEY / "expected_flags.csv")
        cls.pdf_expected = json.loads((KEY / "expected_pdf_extraction.json").read_text(encoding="utf-8"))
        cls.summary = json.loads((KEY / "expected_summary.json").read_text(encoding="utf-8"))

    def test_every_bank_line_link_and_status(self):
        actual = self.result["reconciliation"]
        merged = self.matches.merge(
            actual, left_on="bank_line_id", right_on="line_id", how="outer",
            suffixes=("_expected", "_actual"), indicator=True
        )
        self.assertEqual(len(merged), len(self.matches))
        self.assertTrue((merged["_merge"] == "both").all(), "Bank line IDs differ from answer key.")
        for _, row in merged.iterrows():
            self.assertEqual(_norm(row["expected_status"]), _norm(row["match_status"]),
                             f"Status mismatch for {row['bank_line_id']}")
            self.assertEqual(_invoice_list(row["invoice_nos_expected"]), _invoice_list(row["invoice_no"]),
                             f"Invoice link mismatch for {row['bank_line_id']}")
            self.assertEqual(_norm(row["expected_rule"]), _norm(row["matching_rule"]),
                             f"Matching rule mismatch for {row['bank_line_id']}")
            self.assertAlmostEqual(float(row["difference_expected"]), float(row["difference_actual"]),
                                   delta=.01, msg=f"Difference mismatch for {row['bank_line_id']}")
            self.assertEqual(_norm(row["post_difference_to_expected"]), _norm(row["post_difference_to_actual"]),
                             f"Posting destination mismatch for {row['bank_line_id']}")

    def test_every_invoice_balance_aging_and_status(self):
        actual = self.result["reports"]["invoice_balances"]
        merged = self.invoices.merge(actual, on="invoice_no", how="outer",
                                     suffixes=("_expected", "_actual"), indicator=True)
        self.assertEqual(len(merged), len(self.invoices))
        self.assertTrue((merged["_merge"] == "both").all(), "Invoice IDs differ from answer key.")
        numeric_pairs = [
            ("paid_to_date", "amount_paid", .01),
            ("balance_due_expected", "balance_due_actual", .01),
            ("days_past_due_expected", "days_past_due_actual", .01),
            ("fx_gain_loss_pkr_expected", "fx_gain_loss_pkr_actual", .01),
        ]
        for expected_col, actual_col, tolerance in numeric_pairs:
            # The suffixes are present only when the source and result share a column name.
            if expected_col not in merged.columns:
                expected_col = expected_col.replace("_expected", "")
            if actual_col not in merged.columns:
                actual_col = actual_col.replace("_actual", "")
            delta = (pd.to_numeric(merged[expected_col], errors="coerce") -
                     pd.to_numeric(merged[actual_col], errors="coerce")).abs()
            self.assertTrue(delta.fillna(0).le(tolerance).all(), f"Invoice values differ: {expected_col}.")
        for expected_col, actual_col in [
            ("aging_bucket_expected", "aging_bucket_actual"),
            ("expected_status", "status"),
        ]:
            if expected_col not in merged.columns:
                expected_col = expected_col.replace("_expected", "")
            if actual_col not in merged.columns:
                actual_col = actual_col.replace("_actual", "")
            for _, row in merged.iterrows():
                self.assertEqual(_norm(row[expected_col]), _norm(row[actual_col]),
                                 f"Invoice {expected_col} mismatch for {row['invoice_no']}")

    def test_all_planted_flags_across_agents(self):
        rec = self.result["reconciliation"].set_index("line_id")
        alerts = self.result["alerts"]
        alert_ids = set(alerts.entity_id.astype(str))
        alert_rules = " ".join(alerts.rules_hit.fillna("").astype(str)).casefold()
        invoice_status = self.result["reports"]["invoice_balances"].set_index("invoice_no")
        postings = self.result["reports"]["ledger_postings"]
        posting_accounts = set(postings.account.astype(str))
        pdfs = self.result["pdf_extractions"].set_index("invoice_no")

        # Each expected_flags row is checked against the responsible agent's output.
        self.assertEqual(len(self.flags), 17)
        self.assertEqual(rec.loc["PKR-032", "rule"], "one_to_many_subset_sum")
        for invoice_no in ["FF-INV-0128", "FF-INV-0129"]:
            self.assertEqual(invoice_status.loc[invoice_no, "status"], "paid")
        self.assertIn("Bank Charges", posting_accounts)
        self.assertEqual(rec.loc["PKR-030", "rule"], "withholding_tax")
        self.assertIn("Withholding Tax Receivable", posting_accounts)
        self.assertIn("Customer Credit", posting_accounts)
        self.assertEqual(invoice_status.loc["FF-INV-0136", "status"], "partially_paid (overdue)")
        self.assertEqual(invoice_status.loc["FF-INV-0137", "status"], "partially_paid (overdue)")
        self.assertAlmostEqual(invoice_status.loc["FF-INV-0137", "balance_due"], 359664, places=2)
        for expected_id in ["B004-2635", "B009-2607", "B009-2614", "B010-2607", "RFC-0091"]:
            self.assertIn(expected_id, alert_ids)
        self.assertIn("outlier_amount", alert_rules)
        self.assertIn("threshold_splitting", alert_rules)
        self.assertIn("round_number_no_tax", alert_rules)
        self.assertIn("unknown_vendor", alert_rules)
        self.assertIn("sunday_payment", alert_rules)
        self.assertIn("overpayment", alert_rules)
        self.assertIn("PKR-043", alert_ids)
        self.assertIn("Rent Expense", posting_accounts)
        self.assertIn("Bank Profit Income", posting_accounts)
        self.assertEqual(pdfs.loc["B008-2650", "status"], "needs_review")
        self.assertIn("tax_rate_mismatch", pdfs.loc["B008-2650", "checks"])
        duplicate = alerts[alerts.entity_id == "SL-1042"].iloc[0]
        self.assertEqual(int(duplicate.risk_score), 80)
        self.assertIn("duplicate_invoice", duplicate.rules_hit)
        self.assertIn("bank_detail_change", duplicate.rules_hit)
        self.assertNotIn("B012-2607", alert_ids)
        self.assertNotIn("B012-2614", alert_ids)

    def test_pdf_extraction_against_key(self):
        actual = self.result["pdf_extractions"].set_index("invoice_no")
        self.assertEqual(len(self.pdf_expected), 5)
        for expected in self.pdf_expected:
            invoice_no = expected["invoice_no"]
            self.assertIn(invoice_no, actual.index)
            row = actual.loc[invoice_no]
            for key, actual_key in [
                ("vendor", "party_name"), ("issue_date", "issue_date"),
                ("due_date", "due_date"), ("currency", "currency"), ("iban", "iban")
            ]:
                self.assertEqual(_norm(expected[key]), _norm(row[actual_key]),
                                 f"PDF field {key} mismatch for {invoice_no}")
            for key, actual_key in [("subtotal", "subtotal"), ("tax_amount", "tax"), ("total", "total")]:
                self.assertAlmostEqual(float(expected[key]), float(row[actual_key]), delta=.01)
            self.assertEqual(len(expected["lines"]), len(row["line_items"]))
            line_total = sum(float(item["amount"]) for item in row["line_items"])
            self.assertAlmostEqual(line_total, float(expected["subtotal"]), delta=.01)

    def test_summary_closing_balances_counts_aging_and_fx(self):
        reports = self.result["reports"]
        summary = self.summary
        self.assertAlmostEqual(reports["cash_balance_pkr"], float(summary["pkr_bank"]["closing"]), places=2)
        self.assertAlmostEqual(reports["cash_balance_usd"], float(summary["usd_bank"]["closing"]), places=2)
        counts = summary["counts"]
        rec = self.result["reconciliation"]
        self.assertEqual(int((rec.match_status == "matched").sum()), counts["matched"])
        self.assertEqual(int((rec.match_status == "partially_matched").sum()), counts["partially_matched"])
        self.assertEqual(int((rec.match_status == "unmatched").sum()), counts["unmatched"])
        aging = self.result["reports"]["aging"]
        for key, expected_value in summary["ar_aging"].items():
            currency, bucket = key.split(" ", 1)
            bucket_alias = {"1-30": "1–30 days", "31-60": "31–60 days",
                            "61-90": "61–90 days", "90+": "90+ days"}.get(bucket, bucket)
            actual = aging[(aging.currency == currency) & (aging.aging_bucket == bucket_alias)].balance.sum()
            self.assertAlmostEqual(float(actual), float(expected_value), delta=.01, msg=key)
        fx_actual = self.result["reports"]["fx_postings"].set_index("invoice_no")
        for case in summary["fx_cases"]:
            self.assertAlmostEqual(
                float(fx_actual.loc[case["invoice_no"], "realised_fx_gain_loss_pkr"]),
                float(case["fx_gain_loss_pkr"]), delta=.51, msg=case["invoice_no"]
            )


if __name__ == "__main__":
    unittest.main()
