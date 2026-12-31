"""Render the tested gateway as a CloudFormation inline Python package.

The dedicated state table, effect table, Lambda execution roles and log
groups are provisioned separately. No secret is embedded in this template.
"""
import json
from pathlib import Path

root = Path(__file__).resolve().parents[1]
core = (root / "traceproof/core.py").read_text()
gateway = (root / "traceproof/cloud_gateway.py").read_text()
assert gateway.count("from .core import Gate, Task\n") == 1
source = core + "\n\n" + gateway.replace("from .core import Gate, Task\n", "")
compile(source, "index.py", "exec")
sub = lambda value: {"Fn::Sub": value}
ref = lambda value: {"Ref": value}
context = "com.aws.cloudformation.Context"

template = {
    "AWSTemplateFormatVersion": "2010-09-09",
    "Description": "Private Trace synthetic gateway: separate IAM entry points, atomic DynamoDB effects and bounded Bedrock tool proposals.",
    "Metadata": {"AWSToolsMetrics": {"AWSAgentToolkit": "aws-cloudformation@3"},
                 context: {"must": ["No public URL or resource-based invocation grant", "Synthetic data only",
                                    "Separate admin and agent execution roles"], "ref": ["research/CLOUD-GATEWAY-001.md"]}},
    "Parameters": {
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
            "Code": {"ZipFile": source},
            "Timeout": 10 if mode == "admin" else 25, "MemorySize": 256,
            "Environment": {"Variables": {"TRACE_MODE": mode, "TRACE_STATE_TABLE": ref("StateTableName"),
                                          "TRACE_EFFECT_TABLE": ref("EffectTableName")}},
            "Tags": [{"Key": "Project", "Value": "Trace"}, {"Key": "Environment", "Value": "sandbox"}],
        }
    }
    template["Outputs"][logical] = {"Description": "Private " + mode + " function name", "Value": ref(logical)}
out = root / "infra" / "trace-private-template.json"
out.write_text(json.dumps(template, indent=2) + "\n")
print(out)
