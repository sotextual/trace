"""Generate an opt-in, separately deployed private broker — no credential embedded."""
import base64
import json
import zlib
from pathlib import Path

root = Path(__file__).resolve().parents[1]
source = (root / "traceproof/credential_gateway.py").read_text()
compile(source, "index.py", "exec")
encoded = base64.b64encode(zlib.compress(source.encode(), 9)).decode()
loader = "import base64,zlib\nexec(compile(zlib.decompress(base64.b64decode(" + repr(encoded) + ")), 'index.py', 'exec'),globals())\n"
ref = lambda n: {"Ref": n}
sub = lambda n: {"Fn::Sub": n}
attr = lambda n, a: {"Fn::GetAtt": [n, a]}
ctx = "com.aws.cloudformation.Context"
template = {
    "AWSTemplateFormatVersion": "2010-09-09",
    "Description": "Independent Trace credential broker: explicit approvals, fixed read-only GitHub dispatch, chained audit and alarms.",
    "Metadata": {"AWSToolsMetrics": {"AWSAgentToolkit": "aws-cloudformation@3"},
                 ctx: {"must": ["No public invocation", "No provider mutation", "Never grant agent principal direct credential access"],
                       "ref": ["research/CREDENTIAL-GATEWAY-001.md"]}},
    "Parameters": {
        "GitHubRepository": {"Type": "String", "AllowedPattern": "[A-Za-z0-9_.-]{1,100}/[A-Za-z0-9_.-]{1,100}"},
        "GitHubSecretArn": {"Type": "String", "AllowedPattern": "arn:aws[a-zA-Z-]*:secretsmanager:[a-z0-9-]+:[0-9]{12}:secret:[A-Za-z0-9/_+=.@-]+",
                            "Description": "Existing secret ARN; plain token value, never supplied as parameter"},
        "AlertTopicArn": {"Type": "String", "Default": "", "AllowedPattern": "^$|arn:aws[a-zA-Z-]*:sns:[a-z0-9-]+:[0-9]{12}:[A-Za-z0-9_-]+",
                          "Description": "Existing authorized SNS topic; empty means alarm state only"},
    },
    "Conditions": {"HasAlertTopic": {"Fn::Not": [{"Fn::Equals": [ref("AlertTopicArn"), ""]}]}},
    "Resources": {}, "Outputs": {}
}
resources = template["Resources"]


def add(name, kind, props, why, must=(), **extra):
    resources[name] = {"Type": kind, "Metadata": {ctx: {"why": why, "must": list(must)}},
                       "Properties": props, **extra}


add("AuditTable", "AWS::DynamoDB::Table",
    {"BillingMode": "PAY_PER_REQUEST", "AttributeDefinitions": [{"AttributeName": "event_id", "AttributeType": "S"}],
     "KeySchema": [{"AttributeName": "event_id", "KeyType": "HASH"}],
     "SSESpecification": {"SSEEnabled": True}, "PointInTimeRecoverySpecification": {"PointInTimeRecoveryEnabled": True},
     "DeletionProtectionEnabled": True},
    "Retained per-approval event chain, restore support", ["No TTL; no runtime delete/update access"],
    DeletionPolicy="Retain", UpdateReplacePolicy="Retain")

for mode in ("approver", "executor"):
    name = mode.title()
    fn_name = sub("${AWS::StackName}-" + mode)
    log_name = sub("/aws/lambda/${AWS::StackName}-" + mode)
    add(name + "Logs", "AWS::Logs::LogGroup", {"LogGroupName": log_name, "RetentionInDays": 90},
        "Separate audit checkpoint and bounded event stream", ["No raw payload or credential"], DeletionPolicy="Retain", UpdateReplacePolicy="Retain")
    prefixes = ["approval#*"] if mode == "approver" else ["claim#*", "result#*"]
    statements = [
        {"Effect": "Allow", "Action": ["dynamodb:PutItem"], "Resource": attr("AuditTable", "Arn"),
         "Condition": {"ForAllValues:StringLike": {"dynamodb:LeadingKeys": prefixes},
                       "Null": {"dynamodb:LeadingKeys": "false"}}},
        {"Effect": "Allow", "Action": ["logs:CreateLogStream", "logs:PutLogEvents"],
         "Resource": sub("arn:${AWS::Partition}:logs:${AWS::Region}:${AWS::AccountId}:log-group:/aws/lambda/${AWS::StackName}-" + mode + ":log-stream:*")}
    ]
    if mode == "executor":
        statements.extend([
            {"Effect": "Allow", "Action": ["dynamodb:GetItem"], "Resource": attr("AuditTable", "Arn"),
             "Condition": {"ForAllValues:StringLike": {"dynamodb:LeadingKeys": ["approval#*"]},
                           "Null": {"dynamodb:LeadingKeys": "false"}}},
            {"Effect": "Allow", "Action": ["secretsmanager:GetSecretValue"], "Resource": ref("GitHubSecretArn"),
             "Condition": {"StringEquals": {"secretsmanager:VersionStage": "AWSCURRENT"}}},
        ])
    add(name + "Role", "AWS::IAM::Role", {
        "AssumeRolePolicyDocument": {"Version": "2012-10-17", "Statement": [
            {"Effect": "Allow", "Principal": {"Service": "lambda.amazonaws.com"}, "Action": "sts:AssumeRole"}]},
        "Policies": [{"PolicyName": "BrokerLeastPrivilege", "PolicyDocument": {"Version": "2012-10-17", "Statement": statements}}]},
        "Separate execution capability by stage", ["Approver: no secret; executor: no approval writes; no delete/update"])
    env = {"TRACE_MODE": mode, "TRACE_AUDIT_TABLE": ref("AuditTable"), "TRACE_GITHUB_REPOSITORY": ref("GitHubRepository")}
    if mode == "executor":
        env["TRACE_GITHUB_SECRET_ARN"] = ref("GitHubSecretArn")
    add(name + "Function", "AWS::Lambda::Function",
        {"FunctionName": fn_name, "Runtime": "python3.12", "Handler": "index.handler",
         "Role": attr(name + "Role", "Arn"), "Code": {"ZipFile": loader}, "Timeout": 20,
         "MemorySize": 256, "ReservedConcurrentExecutions": 5,
         "Environment": {"Variables": env}},
        "IAM-only synchronous entry point", ["No Function URL or public invocation grants", "Separate caller identities"],
        DependsOn=[name + "Logs"])
    template["Outputs"][name + "Arn"] = {"Description": "Private " + mode + " invocation ARN", "Value": attr(name + "Function", "Arn")}
    for category, pattern, threshold in (
            ("Denied", '{ ($.trace_code = "DENIED") || ($.trace_code = "CLAIM_NOT_CONFIRMED") }', 5),
            ("Uncertain", '{ ($.trace_code = "AUDIT_ERROR") || ($.trace_code = "PROVIDER_ERROR") || ($.trace_code = "EXECUTION_UNKNOWN") || ($.trace_code = "GATEWAY_ERROR") }', 1)):
        metric = name + category
        namespace = sub("Trace/${AWS::StackName}")
        add(metric + "Filter", "AWS::Logs::MetricFilter",
            {"LogGroupName": ref(name + "Logs"), "FilterPattern": pattern,
             "MetricTransformations": [{"MetricNamespace": namespace, "MetricName": metric, "MetricValue": "1"}]},
            "Detect policy abuse or uncertain execution", ["Bounded codes only"])
        add(metric + "Alarm", "AWS::CloudWatch::Alarm",
            {"Namespace": namespace, "MetricName": metric, "Statistic": "Sum", "Period": 300,
             "EvaluationPeriods": 1, "Threshold": threshold, "ComparisonOperator": "GreaterThanOrEqualToThreshold",
             "TreatMissingData": "notBreaching",
             "AlarmActions": {"Fn::If": ["HasAlertTopic", [ref("AlertTopicArn")], ref("AWS::NoValue")]}},
            "Alert on denial bursts or uncertainty", ["Notification requires configured SNS topic"])
    add(name + "RuntimeAlarm", "AWS::CloudWatch::Alarm",
        {"Namespace": "AWS/Lambda", "MetricName": "Errors", "Dimensions": [{"Name": "FunctionName", "Value": ref(name + "Function")}],
         "Statistic": "Sum", "Period": 300, "EvaluationPeriods": 1, "Threshold": 1,
         "ComparisonOperator": "GreaterThanOrEqualToThreshold", "TreatMissingData": "notBreaching",
         "AlarmActions": {"Fn::If": ["HasAlertTopic", [ref("AlertTopicArn")], ref("AWS::NoValue")]}},
        "Catch runtime failures including timeout", ["No notification without configured topic"])

body = json.dumps(template, indent=2) + "\n"
assert len(body.encode()) < 51200
(root / "infra/trace-credential-gateway.json").write_text(body)
print(len(body.encode()), "bytes")
