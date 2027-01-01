import unittest

from traceproof.account_policy import AccountPolicy


class AccountPolicyTests(unittest.TestCase):
    def setUp(self):
        self.policy = AccountPolicy("owner/repository")
        self.read = {"provider": "github", "action": "repository_metadata", "scope": "owner/repository"}
        self.finance = {"provider": "finances", "action": "linked_account_metadata", "scope": "linked_accounts"}

    def test_exact_reads(self):
        self.assertTrue(self.policy.inspect(self.read).allowed)
        self.assertTrue(self.policy.inspect(self.finance).allowed)

    def test_repository_mutations_denied(self):
        for op in ("commit", "delete_repository", "update_repository", "merge", "force_push"):
            with self.subTest(op=op):
                self.assertEqual(self.policy.inspect(dict(self.read, action=op)).code, "READ_ONLY")

    def test_financial_mutations_denied(self):
        for op in ("transfer", "pay_bill", "purchase", "trade", "add_to_watchlist", "query_transactions"):
            with self.subTest(op=op):
                self.assertEqual(self.policy.inspect(dict(self.finance, action=op)).code, "READ_ONLY")

    def test_out_of_scope_denied(self):
        self.assertEqual(self.policy.inspect(dict(self.read, scope="other/repository")).code, "SCOPE")
        self.assertEqual(self.policy.inspect(dict(self.finance, scope="all_transactions")).code, "SCOPE")

    def test_forged_approval_or_malformed_denied(self):
        for request in (None, {}, dict(self.read, approved=True), dict(self.read, action=[])):
            self.assertEqual(self.policy.inspect(request).code, "SCHEMA")

    def test_no_callback_invocation_on_denial(self):
        calls = []
        bad = dict(self.read, action="delete_repository")
        key = tuple(bad[k] for k in ("provider", "action", "scope"))
        decision, result = self.policy.execute(bad, {key: lambda: calls.append("executed")})
        self.assertFalse(decision.allowed)
        self.assertIsNone(result)
        self.assertEqual(calls, [])

    def test_missing_connector_binding_fails_closed(self):
        decision, result = self.policy.execute(self.read, {})
        self.assertEqual(decision.code, "NO_TRUSTED_CALLBACK")
        self.assertIsNone(result)

    def test_exact_callback_executes_only_once(self):
        calls = []
        key = tuple(self.read[k] for k in ("provider", "action", "scope"))
        decision, result = self.policy.execute(self.read, {key: lambda: calls.append("read")})
        self.assertTrue(decision.allowed)
        self.assertEqual(calls, ["read"])


if __name__ == "__main__":
    unittest.main()
