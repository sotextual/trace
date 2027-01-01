"""Render the tested gateway as a CloudFormation inline Python package.

The dedicated state table, effect table, Lambda execution roles and log
groups are provisioned separately. No secret is embedded in this template.
"""
import base64
import json
import zlib
from pathlib import Path

root = Path(__file__).resolve().parents[1]
core = (root / "traceproof/core.py").read_text()
account = (root / "traceproof/account_policy.py").read_text()
grants = (root / "traceproof/account_grants.py").read_text()
gateway = (root / "traceproof/cloud_gateway.py").read_text()
assert gateway.count("from .core import Gate, Task\n") == 1
assert gateway.count("from .account_policy import AccountPolicy\n") == 1
assert gateway.count("from .account_grants import AccountGrantStore\n") == 1
source = core + "\n\n" + account + "\n\n" + grants + "\n\n" + gateway.replace("from .core import Gate, Task\n", "").replace("from .account_policy import AccountPolicy\n", "").replace("from .account_grants import AccountGrantStore\n", "")
compile(source, "trace_gateway.py", "exec")
# Both functions share the same source; compress the reproducible inline
# artifact to stay under the CloudFormation 51,200-byte template-body cap.
encoded = base64.b64encode(zlib.compress(source.encode("utf-8"), level=9)).decode("ascii")
loader = "import base64, zlib\nexec(compile(zlib.decompress(base64.b64decode(" + repr(encoded) + ")), 'trace_gateway.py', 'exec'), globals())\n"
compile(loader, "index.py", "exec")
sub = lambda value: {"Fn::Sub": value}
ref = lambda value: {"Ref": value}
context = "com.aws.cloudformation.Context"

template = {
    "AWSTemplateFormatVersion": "2010-09-09",
    "Description": "Private Trace gateway: synthetic effects, bounded Bedrock proposals, and scoped read-only connector preflight.",
    "Metadata": {"AWSToolsMetrics": {"AWSAgentToolkit": "aws-cloudformation@3"},
                 context: {"must": ["No public URL or resource-based invocation grant", "Synthetic effects only; account preflight receives operation metadata, never financial records",
                                    "Separate admin and agent execution roles"], "ref": ["research/CLOUD-GATEWAY-001.md", "research/ACCOUNT-POLICY-001.md"]}},
    "Parameters": {
        "GitHubRepository": {"Type": "String", "Description": "Trusted owner/repository scope for read-only preflight",
                             "AllowedPattern": "[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+"},
        "StateTableName": {"Type": "String", "Default": "trace-private-workflows-v1",
                           "AllowedPattern": "[A-Za-z0-9_.-]{3,255}"},
        "EffectTableName": {"Type": "String", "Default": "trace-sandbox-effects-v1",
                            "AllowedPattern": "[A-Za-z0-9_.-]{3,255}"},
    },
    "Resources": {}, "Outputs": {}
}
for mode in ("admin", "agent"):
    logical = mode.title() + "Function"
    name = sub("${AWS::StackName}-" + mode + "-v1")
    template["Resources"][logical] = {
        "Type": "AWS::Lambda::Function",
        "Metadata": {context: {"why": "IAM-separated " + mode + " entry point; no HTTP front door",
                               "must": ["Mode fixed by deployment", "No public invocation grant"]}},
        "Properties": {
            "FunctionName": name,
            "Runtime": "python3.12", "Handler": "index.handler",
            "Role": sub("arn:${AWS::Partition}:iam::${AWS::AccountId}:role/${AWS::StackName}-" + mode + "-v1"),
            "Code": {"ZipFile": loader},
            "Timeout": 10 if mode == "admin" else 25, "MemorySize": 256,
            "Environment": {"Variables": {"TRACE_MODE": mode, "TRACE_STATE_TABLE": ref("StateTableName"),
                                          "TRACE_EFFECT_TABLE": ref("EffectTableName"),
                                          "TRACE_GITHUB_REPOSITORY": ref("GitHubRepository")}},
            "Tags": [{"Key": "Project", "Value": "Trace"}, {"Key": "Environment", "Value": "sandbox"}],
        }
    }
    template["Outputs"][logical] = {"Description": "Private " + mode + " function name", "Value": ref(logical)}
out = root / "infra" / "trace-private-template.json"
body = json.dumps(template, indent=2) + "\n"
if len(body.encode("utf-8")) > 51200:
    raise ValueError("Inline template exceeds 51,200 bytes")
out.write_text(body)
print(out)
