"""Run a disposable synthetic two-tenant authorization demo; no real API calls."""
from pathlib import Path
from tempfile import TemporaryDirectory

from .organization_gateway import OrganizationGateway, Principals, verify_audit
from .organization_policy import Actor, OrganizationPolicy, Rule


def main():
    with TemporaryDirectory() as folder:
        tokens = {name: Principals.new_token() for name in ("agent", "engineering", "security", "outsider")}
        people = {"agent": ("automation",), "engineering": ("engineering",), "security": ("security",)}
        rule = Rule("github", "propose_commit", "example/repository", ("automation",), ("engineering","security"))
        policy = OrganizationPolicy("company","v1",people,[rule])
        second = OrganizationPolicy("other","v1",{"outsider":("automation",)},[Rule(
            "github","repository_metadata","other/repository",("automation",))])
        principals = Principals([(tokens[n], Actor("company" if n!="outsider" else "other",n)) for n in tokens])
        gateway = OrganizationGateway(Path(folder)/"trace.db",principals,[policy,second],
            {("company","github","propose_commit","example/repository"):lambda: print("Synthetic adapter invoked")})
        gateway.activate("company")
        gateway.activate("other")
        request = {"request_id":"demo","provider":"github","action":"propose_commit","scope":"example/repository"}
        print("Propose:",gateway.propose(tokens["agent"],request)["code"])
        print("Cross-tenant review:",gateway.review(tokens["outsider"],"demo")["code"])
        print("Before approval:",gateway.execute(tokens["agent"],"demo")["code"])
        for name in ("engineering","security"):
            print(name, gateway.review(tokens[name],"demo")["code"])
        result = gateway.execute(tokens["agent"],"demo")
        print("Execute:",result["code"])
        print("Replay:",gateway.execute(tokens["agent"],"demo")["code"])
        print("Audit verified:",verify_audit(gateway.audit("company","demo"),result["audit_tip"]))


if __name__ == "__main__":
    main()
