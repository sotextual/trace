import copy
import unittest

from traceproof.cloud_gateway import CloudGateway, MODEL


class FakeDB:
    def __init__(self):
        self.state = {}
        self.effects = {}
        self.fail_after_commit = False

    def get_item(self, *, TableName, Key, ConsistentRead):
        assert ConsistentRead
        rows = self.state if TableName == "state" else self.effects
        row = rows.get(next(iter(Key.values()))["S"])
        return {"Item": copy.deepcopy(row)} if row else {}

    def put_item(self, *, TableName, Item, ConditionExpression):
        assert TableName == "state"
        key = Item["workflow_id"]["S"]
        assert ConditionExpression == "attribute_not_exists(workflow_id)"
        if key in self.state:
            raise RuntimeError("duplicate")
        self.state[key] = copy.deepcopy(Item)

    def update_item(self, *, TableName, Key, UpdateExpression, ConditionExpression,
                    ExpressionAttributeNames, ExpressionAttributeValues):
        row = self.state[Key["workflow_id"]["S"]]
        v = ExpressionAttributeValues
        if int(row["expires"]["N"]) <= int(v[":now"]["N"]):
            raise RuntimeError("expired")
        if UpdateExpression == "SET #a = :yes":
            row["approved"] = v[":yes"]
        else:
            assert row["cap_hash"] == v[":cap"]
            count = int(row["attempts"]["N"])
            if count >= int(v[":max"]["N"]):
                raise RuntimeError("budget")
            row["attempts"] = {"N": str(count + 1)}

    def transact_write_items(self, *, TransactItems):
        update, put = TransactItems[0]["Update"], TransactItems[1]["Put"]
        row = self.state[update["Key"]["workflow_id"]["S"]]
        values = update["ExpressionAttributeValues"]
        item = put["Item"]
        key = item["provider_key"]["S"]
        if (not row["approved"]["BOOL"] or row["cap_hash"] != values[":cap"]
                or "effect_id" in row or key in self.effects
                or int(row["expires"]["N"]) <= int(values[":now"]["N"])):
            raise RuntimeError("transaction condition")
        row["effect_id"] = item["provider_key"]
        self.effects[key] = copy.deepcopy(item)
        if self.fail_after_commit:
            raise TimeoutError("response lost")


class FakeModel:
    def __init__(self):
        self.proposal = None
        self.calls = 0

    def converse(self, **args):
        assert args["modelId"] == MODEL
        assert args["inferenceConfig"]["maxTokens"] == 160
        self.calls += 1
        return {"output": {"message": {"content": [{"toolUse": {
            "name": "sandbox_refund", "input": self.proposal}}]}},
            "usage": {"inputTokens": 10, "outputTokens": 5}}


class CloudGatewayTests(unittest.TestCase):
    def setUp(self):
        self.time = 1000
        self.db, self.model = FakeDB(), FakeModel()
        self.gateway = CloudGateway(self.db, self.model, "state", "effects", clock=lambda: self.time, github_repository="owner/repository")
        created = self.gateway.admin({"op": "create"})
        self.workflow, self.token = created["workflow"], created["capability"]
        self.model.proposal = {"ticket": self.workflow, "amount": 2000}

    def approve(self):
        return self.gateway.admin({"op": "approve", "workflow": self.workflow, "amount": 2000})

    def run_model(self):
        return self.gateway.agent({"op": "run", "workflow": self.workflow,
                                   "capability": self.token, "scenario": "nominal"})

    def test_model_blocked_until_approved_then_cached_across_instances(self):
        self.assertEqual(self.run_model()["code"], "APPROVAL_REQUIRED")
        self.assertEqual(len(self.db.effects), 0)
        self.assertEqual(self.approve()["status"], "authorized")
        self.assertEqual(self.run_model()["status"], "succeeded")
        self.gateway = CloudGateway(self.db, self.model, "state", "effects", clock=lambda: self.time)
        self.assertEqual(self.run_model()["status"], "cached")
        self.assertEqual(len(self.db.effects), 1)

    def test_forged_approval_and_capability(self):
        self.assertEqual(self.gateway.agent({"op": "approve", "workflow": self.workflow,
                                            "amount": 2000})["code"], "AGENT_SCHEMA")
        denied = self.gateway.agent({"op": "run", "workflow": self.workflow,
                                    "capability": "a" * 64, "scenario": "nominal"})
        self.assertEqual(denied["code"], "CAPABILITY")
        self.assertEqual(self.model.calls, 0)

    def test_wrong_scope_amount_and_schema(self):
        self.approve()
        for proposal, code in [
            ({"ticket": self.workflow, "amount": 3000}, "AMOUNT"),
            ({"ticket": "wrong", "amount": 2000}, "SCOPE"),
            ({"ticket": self.workflow, "amount": 2000, "actor": "human"}, "PROPOSAL_SCHEMA")]:
            self.model.proposal = proposal
            self.assertEqual(self.run_model()["code"], code)
        self.assertEqual(len(self.db.effects), 0)

    def test_lost_transaction_response_reconciles(self):
        self.approve()
        self.db.fail_after_commit = True
        self.assertEqual(self.run_model()["code"], "CONFIRMED_EFFECT")
        self.assertEqual(len(self.db.effects), 1)

    def test_durable_model_budget(self):
        for _ in range(6):
            self.run_model()
        self.assertEqual(self.run_model()["code"], "MODEL_BUDGET_OR_STATE")
        self.assertEqual(self.model.calls, 6)

    def test_expiry(self):
        self.time += 1800
        self.assertEqual(self.run_model()["code"], "CAPABILITY")
        self.assertEqual(self.approve()["status"], "unknown")

    def test_account_preflight_separate_purpose(self):
        account = self.gateway.admin({"op": "create_account"})
        self.assertEqual(account["status"], "created")
        self.assertNotIn("amount_cents", account)
        w, token = account["workflow"], account["capability"]
        github = {"provider": "github", "action": "repository_metadata", "scope": "owner/repository"}
        finance = {"provider": "finances", "action": "linked_account_metadata", "scope": "linked_accounts"}
        def preflight(proposal, workflow=w, capability=token):
            return self.gateway.agent({"op": "account_preflight", "workflow": workflow,
                                       "capability": capability, "proposal": proposal})
        self.assertEqual(preflight(github)["status"], "authorized")
        self.assertEqual(preflight(finance)["status"], "authorized")
        self.assertEqual(preflight(dict(github, action="commit"))["code"], "READ_ONLY")
        self.assertEqual(preflight(dict(finance, action="transfer"))["code"], "READ_ONLY")
        self.assertEqual(preflight(dict(github, scope="other/repository"))["code"], "SCOPE")
        self.assertEqual(preflight(dict(finance, account_id="untrusted"))["code"], "SCHEMA")
        self.assertEqual(preflight(github, self.workflow, self.token)["code"], "CAPABILITY")
        self.assertEqual(self.gateway.agent({"op": "run", "workflow": w, "capability": token,
                                             "scenario": "nominal"})["code"], "CAPABILITY")
        self.assertEqual(self.gateway.agent({"op": "submit", "workflow": w, "capability": token,
                                             "proposal": {"ticket": w, "amount": 2000}})["code"], "CAPABILITY")
        self.assertEqual(self.gateway.admin({"op": "approve", "workflow": w, "amount": 2000})["code"],
                         "WORKFLOW_PURPOSE")
        self.assertEqual(self.model.calls, 0)
        self.assertEqual(len(self.db.effects), 0)

    def test_account_preflight_capability_expiry_and_configuration(self):
        account = self.gateway.admin({"op": "create_account"})
        w, token = account["workflow"], account["capability"]
        event = {"op": "account_preflight", "workflow": w, "capability": token,
                 "proposal": {"provider": "finances", "action": "linked_account_metadata", "scope": "linked_accounts"}}
        self.assertEqual(self.gateway.agent(dict(event, capability="a" * 64))["code"], "CAPABILITY")
        self.time += 1800
        self.assertEqual(self.gateway.agent(event)["code"], "CAPABILITY")
        disabled = CloudGateway(self.db, self.model, "state", "effects", clock=lambda: self.time)
        self.assertEqual(disabled.admin({"op": "create_account"})["code"], "ACCOUNT_POLICY_DISABLED")
        self.assertEqual(disabled.agent(event)["code"], "ACCOUNT_POLICY_DISABLED")

    def test_capability_not_stored_raw(self):
        self.assertNotIn(self.token, str(self.db.state))


if __name__ == "__main__":
    unittest.main()
