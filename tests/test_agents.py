import sys
import unittest
from decimal import Decimal
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from agents import AS_OF_DATE, load_sample_data, run_financeflow


class FinanceFlowAgentTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.data = load_sample_data()
        cls.result = run_financeflow(cls.data)

    def test_sample_data_loaded(self):
        self.assertEqual(len(self.data["vendors"]), 12)
        self.assertEqual(len(self.data["customers"]), 15)
        self.assertEqual(len(self.data["bank_usd"]), 11)

    def test_audit_is_per_decision(self):
        audit = self.result["audit"]
        self.assertGreaterEqual(len(audit), len(self.data["bank_pkr"]) + len(self.data["bank_usd"]))
        self.assertTrue({"Invoice Agent", "Reconciliation Agent", "Fraud Detection Agent", "Reporting Agent"}.issubset(
            set(row["agent"] for row in audit)
        ))
        self.assertTrue(all("entity_id" in row and "confidence" in row for row in audit))

    def test_pdf_duplicate_and_iban_change_detected(self):
        alerts = self.result["alerts"]
        row = alerts[alerts.entity_id == "SL-1042"]
        self.assertEqual(len(row), 1)
        self.assertEqual(int(row.iloc[0].risk_score), 80)
        self.assertIn("bank_detail_change", row.iloc[0].rules_hit)

    def test_reconciliation_handles_required_cases(self):
        rec = self.result["reconciliation"].set_index("line_id")
        self.assertEqual(len(rec), len(self.data["bank_pkr"]) + len(self.data["bank_usd"]))
        self.assertEqual(rec.loc["PKR-032", "rule"], "one_to_many_subset_sum")
        self.assertEqual(rec.loc["PKR-030", "rule"], "withholding_tax")
        self.assertEqual(rec.loc["PKR-035", "rule"], "overpayment")
        self.assertEqual(rec.loc["PKR-049", "rule"], "partial_payment")
        self.assertEqual(rec.loc["PKR-049", "invoice_no"], "FF-INV-0136")
        self.assertEqual(rec.loc["PKR-019", "rule"], "bank_charges_deducted")
        self.assertEqual(rec.loc["PKR-042", "rule"], "bank_charges_deducted")

    def test_reconciliation_counts_and_closing_balances(self):
        rec = self.result["reconciliation"]
        self.assertEqual(int((rec.match_status == "matched").sum()), 58)
        self.assertEqual(int((rec.match_status == "partially_matched").sum()), 1)
        self.assertEqual(int((rec.match_status == "unmatched").sum()), 8)
        reports = self.result["reports"]
        self.assertAlmostEqual(reports["cash_balance_pkr"], 11882825, places=2)
        self.assertAlmostEqual(reports["cash_balance_usd"], 32565, places=2)

    def test_financial_amounts_use_decimal(self):
        reports = self.result["reports"]
        self.assertIsInstance(reports["cash_balance_pkr"], Decimal)
        self.assertIsInstance(reports["cash_balance_usd"], Decimal)
        self.assertIsInstance(reports["invoice_balances"].iloc[0]["balance_due"], Decimal)
        self.assertIsInstance(self.result["reconciliation"].iloc[0]["signed_amount"], Decimal)

    def test_actual_cash_flow_and_ap_aging(self):
        actuals = self.result["reports"]["cash_flow_actuals"]
        self.assertTrue(actuals.reconciles.all())
        pkr = actuals[actuals.currency == "PKR"].iloc[0]
        usd = actuals[actuals.currency == "USD"].iloc[0]
        self.assertEqual(pkr.opening_balance, Decimal("5000000.00"))
        self.assertEqual(pkr.bank_closing_balance, Decimal("11882825.00"))
        self.assertEqual(usd.opening_balance, Decimal("12000.00"))
        self.assertEqual(usd.bank_closing_balance, Decimal("32565.00"))
        self.assertEqual(set(self.result["reports"]["ap_aging"].currency), {"PKR", "USD"})

    def test_reporting_aging_and_currency_separation(self):
        reports = self.result["reports"]
        self.assertEqual(reports["as_of_date"], AS_OF_DATE.isoformat())
        aging = reports["aging"]
        pkr = aging[aging.currency == "PKR"].set_index("aging_bucket").balance.to_dict()
        self.assertAlmostEqual(pkr["Current"], 1918090, places=2)
        self.assertAlmostEqual(pkr["1–30 days"], 1227790, places=2)
        self.assertAlmostEqual(pkr["31–60 days"], 410050, places=2)
        self.assertAlmostEqual(pkr["61–90 days"], 788594, places=2)
        self.assertAlmostEqual(pkr["90+ days"], 134520, places=2)
        self.assertEqual(set(reports["forecast"].currency), {"PKR", "USD"})
        self.assertEqual(reports["forecast"].groupby("currency").size().to_dict(), {"PKR": 13, "USD": 13})

    def test_fraud_cases_and_recurring_b012_not_flagged(self):
        alerts = self.result["alerts"]
        ids = set(alerts.entity_id.astype(str))
        for expected in ["B004-2635", "RFC-0091", "B009-2607", "B009-2614", "B010-2607", "PKR-043", "PKR-035", "B008-2650", "SL-1042"]:
            self.assertIn(expected, ids)
        self.assertNotIn("B012-2607", ids)
        self.assertNotIn("B012-2614", ids)
        by_id = alerts.set_index("entity_id")
        self.assertEqual(int(by_id.loc["B004-2635", "risk_score"]), 25)
        self.assertEqual(int(by_id.loc["RFC-0091", "risk_score"]), 30)
        self.assertEqual(by_id.loc["B009-2607", "level"], "medium")
        self.assertEqual(by_id.loc["PKR-043", "level"], "low")
        self.assertEqual(int(by_id.loc["PKR-035", "risk_score"]), 20)

    def test_pdf_03_tax_mismatch(self):
        pdfs = self.result["pdf_extractions"]
        row = pdfs[pdfs.invoice_no == "B008-2650"].iloc[0]
        self.assertIn("tax_rate_mismatch", row.checks)
        self.assertEqual(row.status, "needs_review")


if __name__ == "__main__":
    unittest.main()
