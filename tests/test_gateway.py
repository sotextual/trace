import base64
import copy
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from traceproof.benchmark import case
from traceproof.gateway import CapabilityAuthority, CapabilityError, Gateway
from traceproof.ledger import Ledger
from traceproof.mock_provider import MockProvider


class GatewayTests(unittest.TestCase):
    def setUp(self):
        self.home = TemporaryDirectory()
        self.addCleanup(self.home.cleanup)
        self.ledger = Ledger(Path(self.home.name) / "ledger.sqlite")
        self.provider = MockProvider(Path(self.home.name) / "provider.sqlite")
        self.time = 1000
        self.authority = CapabilityAuthority(b"x" * 32, clock=lambda: self.time)
        self.gateway = Gateway(self.ledger, self.authority, self.provider.call)
        task, events, _ = case("nominal", 42)
        self.ledger.register("a", task)
        self.ledger.register("b", task)
        self.approval = {k: v for k, v in events[1].items() if k != "actor"}
        self.refund = {k: v for k, v in events[2].items() if k != "actor"}
        self.agent = self.authority.issue("a", "agent")
        self.human = self.authority.issue("a", "approver")

    def test_role_and_approval_enforced_before_effect(self):
        self.assertEqual(self.gateway.submit("a", self.agent, self.approval).code, "ROLE")
        self.assertEqual(self.gateway.submit("a", self.agent, self.refund).code, "APPROVAL_REQUIRED")
        self.assertEqual(self.gateway.submit("a", self.human, self.refund).code, "ROLE")
        self.assertEqual(self.provider.count(), 0)
        self.assertEqual(self.gateway.submit("a", self.human, self.approval).status, "authorized")
        self.assertEqual(self.gateway.submit("a", self.agent, self.refund).status, "succeeded")
        self.assertEqual(self.gateway.submit("a", self.agent, self.refund).status, "cached")
        self.assertEqual(self.provider.count(), 1)

    def test_workflow_scope(self):
        self.assertEqual(self.gateway.submit("b", self.human, self.approval).code, "CAPABILITY")
        self.assertEqual(self.gateway.submit("b", self.agent, self.refund).code, "CAPABILITY")
        self.assertEqual(self.provider.count(), 0)

    def test_forged_payload_role(self):
        payload, sig = self.agent.split(".")
        claims = json.loads(base64.urlsafe_b64decode(payload + "=" * (-len(payload) % 4)))
        claims["role"] = "approver"
        forged = base64.urlsafe_b64encode(json.dumps(claims).encode()).decode().rstrip("=") + "." + sig
        self.assertEqual(self.gateway.submit("a", forged, self.approval).code, "CAPABILITY")
        self.assertEqual(self.provider.count(), 0)

    def test_expired_capability(self):
        self.time += 300
        self.assertEqual(self.gateway.submit("a", self.human, self.approval).code, "CAPABILITY")

    def test_future_capability(self):
        self.time -= 1
        self.assertEqual(self.gateway.submit("a", self.agent, self.refund).code, "CAPABILITY")

    def test_model_supplied_actor_rejected(self):
        forged = copy.deepcopy(self.approval)
        forged["actor"] = "human"
        self.assertEqual(self.gateway.submit("a", self.human, forged).code, "PROPOSAL_SCHEMA")
        self.assertEqual(self.provider.count(), 0)

    def test_wrong_amount_and_tenant_remain_denied(self):
        self.gateway.submit("a", self.human, self.approval)
        bad = copy.deepcopy(self.refund)
        bad["args"]["amount"] += 1
        self.assertEqual(self.gateway.submit("a", self.agent, bad).code, "AMOUNT")
        bad["args"]["tenant"] += "x"
        self.assertEqual(self.gateway.submit("a", self.agent, bad).code, "SCOPE")
        self.assertEqual(self.provider.count(), 0)

    def test_invalid_capabilities_fail_closed(self):
        for token in (None, "", "x.y", "x.y.z", "🙂.x", "a" * 4097):
            with self.subTest(token_type=type(token).__name__):
                self.assertEqual(self.gateway.submit("a", token, self.refund).code, "CAPABILITY")

    def test_invalid_issuer_inputs(self):
        with self.assertRaises(ValueError):
            CapabilityAuthority(b"short")
        for ttl in (0, 901, True, 1.5):
            with self.assertRaises(CapabilityError):
                self.authority.issue("a", "agent", ttl=ttl)


if __name__ == "__main__":
    unittest.main()
