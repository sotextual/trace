"""Opt-in credential broker. Only this private executor receives provider credentials.

The model proposes an exact operation; it cannot mint approvals, choose a URL,
supply credentials, or report its own provider outcome. No provider writes.
"""
import hashlib
import json
import os
import re
import time
import urllib.error
import urllib.request
import uuid

ACTION = "repository_metadata"
MAX_APPROVAL_TTL = 300
GENESIS = "0" * 64
REPOSITORY = re.compile(r"[A-Za-z0-9_.-]{1,100}/[A-Za-z0-9_.-]{1,100}")
ID = re.compile(r"[0-9a-f]{32}")


def canonical(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=True)


def sha(value):
    return hashlib.sha256(canonical(value).encode()).hexdigest()


def event_row(approval, stage, timestamp, previous, **fields):
    row = dict(approval=approval, stage=stage, timestamp=timestamp,
               previous=previous, **fields)
    return {**row, "hash": sha(row)}


def valid_chain(rows, expected_tip=None):
    """Check ordering, payload integrity, approval binding and an external tip.

    Without a separately preserved tip, tail deletion and full recomputation
    are not detectable. Does not prove the provider response is signed.
    """
    if not rows or len(rows) > 3:
        return False
    previous = GENESIS
    try:
        approval = rows[0]["approval"]
        request = rows[0]["request"]
        prior_time = -1
        stages = ("approval", "claim", "result")
        for index, row in enumerate(rows):
            if (row["stage"] != stages[index] or row["approval"] != approval
                    or row["request"] != request or row["previous"] != previous
                    or type(row["timestamp"]) is not int or row["timestamp"] < prior_time):
                return False
            if sha({k: v for k, v in row.items() if k != "hash"}) != row["hash"]:
                return False
            previous, prior_time = row["hash"], row["timestamp"]
        return expected_tip is None or previous == expected_tip
    except (KeyError, TypeError, ValueError):
        return False


class AuditStore:
    """Three conditionally created event records per approval; no updates/deletes."""
    def __init__(self, db, table):
        self.db, self.table = db, table

    @staticmethod
    def key(approval, stage):
        return {"event_id": {"S": stage + "#" + approval}}

    def read(self, approval, stage):
        item = self.db.get_item(TableName=self.table, Key=self.key(approval, stage),
                                ConsistentRead=True).get("Item")
        return json.loads(item["body"]["S"]) if item else None

    def append(self, row):
        self.db.put_item(TableName=self.table,
                         Item={**self.key(row["approval"], row["stage"]),
                               "body": {"S": canonical(row)}},
                         ConditionExpression="attribute_not_exists(event_id)")


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


class ProviderFailure(Exception):
    """A fixed diagnostic label; never stores raw response or exception text."""
    CODES = frozenset({"SECRET_UNAVAILABLE", "CREDENTIAL_FORMAT", "PROVIDER_AUTH",
                       "PROVIDER_ACCESS", "PROVIDER_HTTP", "PROVIDER_NETWORK",
                       "PROVIDER_RESPONSE", "PROVIDER_UNKNOWN"})

    def __init__(self, code):
        self.code = code if code in self.CODES else "PROVIDER_UNKNOWN"
        super().__init__(self.code)


class GitHubMetadata:
    """Exactly one fixed HTTPS GET; never follows redirects or returns raw data."""
    def __init__(self, secret_loader, opener=None):
        self.secret_loader = secret_loader
        self.opener = opener or urllib.request.build_opener(NoRedirect())

    def __call__(self, repo):
        if not REPOSITORY.fullmatch(repo) or any(p in (".", "..") for p in repo.split("/")):
            raise ValueError("Invalid repository")
        try:
            token = self.secret_loader()
        except Exception:
            raise ProviderFailure("SECRET_UNAVAILABLE") from None
        if not isinstance(token, str) or not re.fullmatch(r"[A-Za-z0-9_]{20,512}", token):
            raise ProviderFailure("CREDENTIAL_FORMAT")
        request = urllib.request.Request("https://api.github.com/repos/" + repo,
            headers={"Authorization": "Bearer " + token, "Accept": "application/vnd.github+json",
                     "X-GitHub-Api-Version": "2022-11-28", "User-Agent": "Trace-Credential-Gateway"},
            method="GET")
        try:
            with self.opener.open(request, timeout=8) as result:
                if result.status != 200:
                    raise ProviderFailure("PROVIDER_HTTP")
                data = result.read(65537)
                if len(data) > 65536:
                    raise ProviderFailure("PROVIDER_RESPONSE")
                payload = json.loads(data)
                if not isinstance(payload, dict) or payload.get("full_name") != repo:
                    raise ProviderFailure("PROVIDER_RESPONSE")
        except urllib.error.HTTPError as error:
            code = ("PROVIDER_AUTH" if error.code == 401 else
                    "PROVIDER_ACCESS" if error.code in (403, 404) else "PROVIDER_HTTP")
            raise ProviderFailure(code) from None
        except (urllib.error.URLError, TimeoutError, OSError):
            raise ProviderFailure("PROVIDER_NETWORK") from None
        except (ValueError, TypeError):
            raise ProviderFailure("PROVIDER_RESPONSE") from None
        # No raw provider data crosses the broker boundary.


def outcome(status, code, **fields):
    return dict(status=status, code=code, **fields)


class CredentialGateway:
    def __init__(self, store, repository, provider, *, clock=time.time, checkpoint=None):
        if not isinstance(repository, str) or not REPOSITORY.fullmatch(repository) or any(
                p in (".", "..") for p in repository.split("/")):
            raise ValueError("Configure one explicit repository")
        self.store, self.repository, self.provider = store, repository, provider
        self.clock = clock
        self.checkpoint = checkpoint or (lambda event: None)
        self.proposal = {"provider": "github", "action": ACTION, "scope": repository}

    def _emit(self, code, row=None):
        # No request body, provider data, credentials, or raw exceptions.
        event = {"trace_code": code}
        if row:
            event.update(approval=row["approval"], stage=row["stage"], tip=row["hash"])
        self.checkpoint(event)

    def _append(self, row, code):
        self.store.append(row)
        self._emit(code, row)

    def approve(self, event):
        if (not isinstance(event, dict) or set(event) != {"op", "proposal", "ttl_seconds"}
                or event["op"] != "approve" or event["proposal"] != self.proposal
                or type(event["ttl_seconds"]) is not int
                or not 1 <= event["ttl_seconds"] <= MAX_APPROVAL_TTL):
            self._emit("DENIED")
            return outcome("denied", "APPROVAL_SCOPE")
        identifier = uuid.uuid4().hex
        now = int(self.clock())
        row = event_row(identifier, "approval", now, GENESIS,
                        request=sha(self.proposal), expires=now + event["ttl_seconds"])
        try:
            self._append(row, "APPROVED")
        except Exception:
            self._emit("AUDIT_ERROR")
            return outcome("unknown", "APPROVAL_NOT_CONFIRMED")
        return outcome("approved", "APPROVED", approval=identifier, expires=row["expires"])

    def execute(self, event):
        if (not isinstance(event, dict) or set(event) != {"op", "approval", "proposal"}
                or event["op"] != "execute" or event["proposal"] != self.proposal
                or not isinstance(event["approval"], str) or not ID.fullmatch(event["approval"])):
            self._emit("DENIED")
            return outcome("denied", "EXECUTION_SCOPE")
        identifier = event["approval"]
        try:
            approved = self.store.read(identifier, "approval")
            now = int(self.clock())
            if (not approved or not valid_chain([approved]) or approved["approval"] != identifier
                    or approved["request"] != sha(self.proposal) or approved["expires"] <= now
                    or approved["timestamp"] > now):
                self._emit("DENIED")
                return outcome("denied", "APPROVAL_UNAVAILABLE")
            claim = event_row(identifier, "claim", now, approved["hash"], request=approved["request"])
            self._append(claim, "CLAIMED")
        except Exception:
            # Includes duplicate or ambiguous claim. Never dispatch on uncertainty.
            self._emit("CLAIM_NOT_CONFIRMED")
            return outcome("denied", "CLAIM_NOT_CONFIRMED")
        result = "unknown"
        try:
            if int(self.clock()) >= approved["expires"]:
                result = "expired"
            else:
                self.provider(self.repository)
                result = "succeeded"
        except ProviderFailure as failure:
            self.checkpoint({"trace_code": "PROVIDER_ERROR", "failure": failure.code})
        except Exception:
            self.checkpoint({"trace_code": "PROVIDER_ERROR", "failure": "PROVIDER_UNKNOWN"})
        finished = event_row(identifier, "result", int(self.clock()), claim["hash"],
                             request=approved["request"], outcome=result)
        try:
            self._append(finished, "COMPLETED" if result == "succeeded" else "EXECUTION_UNKNOWN")
        except Exception:
            self._emit("AUDIT_ERROR")
            return outcome("unknown", "COMPLETION_NOT_CONFIRMED")
        return outcome("succeeded" if result == "succeeded" else "unknown",
                       "EXECUTED" if result == "succeeded" else "EXECUTION_UNKNOWN")


def handler(event, context):
    import boto3
    mode = os.environ["TRACE_MODE"]
    store = AuditStore(boto3.client("dynamodb"), os.environ["TRACE_AUDIT_TABLE"])
    def load_secret():
        return boto3.client("secretsmanager").get_secret_value(
            SecretId=os.environ["TRACE_GITHUB_SECRET_ARN"], VersionStage="AWSCURRENT")["SecretString"]
    gateway = CredentialGateway(store, os.environ["TRACE_GITHUB_REPOSITORY"],
                                GitHubMetadata(load_secret) if mode == "executor" else None,
                                checkpoint=lambda data: print(canonical(data), flush=True))
    try:
        if mode == "approver":
            return gateway.approve(event)
        if mode == "executor":
            return gateway.execute(event)
        return outcome("denied", "MODE")
    except Exception:
        print(canonical({"trace_code": "GATEWAY_ERROR"}), flush=True)
        return outcome("unknown", "GATEWAY_ERROR")
