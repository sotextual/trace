import unittest
from traceproof.organization_policy import Actor, Approval, OrganizationPolicy, Rule

MEMBERS = {"agent": ("automation",), "lead": ("engineering", "security"),
           "reviewer": ("security",), "other": ("automation", "security")}
RULES = (Rule("github", "repository_metadata", "org/repo", ("automation",)),
         Rule("github", "propose_commit", "org/repo", ("automation",), ("engineering", "security")))
READ = {"request_id":"r1", "provider":"github", "action":"repository_metadata","scope":"org/repo"}
WRITE = {**READ, "action":"propose_commit"}


class OrganizationPolicyTests(unittest.TestCase):
    def setUp(self):
        self.p = OrganizationPolicy("tenant-a", "v1", MEMBERS, RULES)
        self.actor = Actor("tenant-a", "agent")
        self.pending = self.p.evaluate(self.actor, WRITE, now=100)

    def approval(self, reviewer, **changes):
        args = dict(tenant="tenant-a", reviewer=reviewer, request_digest=self.pending.request_digest, expires=200)
        return Approval(**(args | changes))

    def test_read_and_default_deny(self):
        self.assertEqual(self.p.evaluate(self.actor, READ, now=100).disposition, "allow")
        self.assertEqual(self.p.evaluate(self.actor, {**READ,"scope":"other/repo"}, now=100).disposition, "deny")
        self.assertEqual(self.p.evaluate(self.actor, {**READ,"action":"delete_repository"}, now=100).disposition, "deny")

    def test_tenant_isolation_and_untrusted_role(self):
        self.assertEqual(self.p.evaluate(Actor("tenant-b","agent"), READ, now=100).code, "IDENTITY_OR_TENANT")
        self.assertEqual(self.p.evaluate(Actor("tenant-a","unknown"), READ, now=100).code, "IDENTITY_OR_TENANT")
        self.assertEqual(self.p.evaluate(self.actor, {**READ,"role":"admin"}, now=100).code, "REQUEST_SCHEMA")

    def test_distinct_reviewer_quorum(self):
        self.assertEqual(self.pending.disposition, "approval_required")
        one = [self.approval("lead"), self.approval("lead")]
        self.assertEqual(self.p.evaluate(self.actor, WRITE, one, now=100).disposition,"approval_required")
        two = [self.approval("lead"), self.approval("reviewer")]
        self.assertEqual(self.p.evaluate(self.actor, WRITE, two, now=100).code,"APPROVAL_QUORUM_MET")

    def test_approval_binding(self):
        for bad in (self.approval("reviewer",tenant="tenant-b"),
                    self.approval("reviewer",expires=100),
                    self.approval("reviewer",request_digest="bad"),
                    self.approval("agent")):
            self.assertEqual(self.p.evaluate(self.actor, WRITE,[self.approval("lead"),bad],now=100).disposition,"approval_required")
        two = [self.approval("lead"), self.approval("reviewer")]
        self.assertEqual(self.p.evaluate(self.actor,{**WRITE,"request_id":"r2"},two,now=100).disposition,"approval_required")
        changed = OrganizationPolicy("tenant-a","v2",MEMBERS,RULES)
        self.assertEqual(changed.evaluate(self.actor,WRITE,two,now=100).disposition,"approval_required")

    def test_self_approval_is_excluded(self):
        actor = Actor("tenant-a", "other")
        binding = self.p.evaluate(actor, WRITE, now=100).request_digest
        self.assertEqual(self.p.evaluate(actor, WRITE,
            [self.approval("lead",request_digest=binding),self.approval("other",request_digest=binding)],now=100).disposition,"approval_required")

    def test_policy_rejects_wildcards_and_ambiguous_rules(self):
        with self.assertRaises(ValueError):
            OrganizationPolicy("tenant-a","v1",MEMBERS,[Rule("github","read","*",("automation",))])
        with self.assertRaises(ValueError):
            OrganizationPolicy("tenant-a","v1",MEMBERS,[RULES[0],RULES[0]])

    def test_policy_digest_reproducible(self):
        p2 = OrganizationPolicy("tenant-a","v1",dict(reversed(list(MEMBERS.items()))),tuple(reversed(RULES)))
        self.assertEqual(self.p.digest,p2.digest)
