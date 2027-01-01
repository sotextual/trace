"""Unattached managed policies; separately authorized operator assigns them."""
import json
from pathlib import Path
root=Path(__file__).resolve().parents[1]
ref=lambda x:{"Ref":x}
sub=lambda x:{"Fn::Sub":x}
ctx="com.aws.cloudformation.Context"
template={"AWSTemplateFormatVersion":"2010-09-09",
 "Description":"Unattached least-privilege caller policies for private Trace organization pilot",
 "Metadata":{"AWSToolsMetrics":{"AWSAgentToolkit":"aws-cloudformation@3"},ctx:{
        "must":["No attachment to existing users or roles","Only corresponding private function invocation","No credentials or provider rights"],
        "ref":["research/ORGANIZATION-IDENTITY-001.md"]}},
 "Parameters":{"PilotStackName":{"Type":"String","Default":"trace-organization-pilot","AllowedPattern":"[A-Za-z][A-Za-z0-9-]{1,50}"}},
 "Resources":{},"Outputs":{}}
for role in ("agent","engineering","security"):
    name=role.title()+"CallerPolicy"
    template["Resources"][name]={"Type":"AWS::IAM::ManagedPolicy",
        "Metadata":{ctx:{"why":"Separately attach to validated "+role+" identity","must":["No Users/Roles/Groups attachment","Exact invoke ARN only"]}},
        "Properties":{"Description":"Trace "+role+" caller only",
        "PolicyDocument":{"Version":"2012-10-17","Statement":[{"Effect":"Allow","Action":"lambda:InvokeFunction",
            "Resource":sub("arn:${AWS::Partition}:lambda:${AWS::Region}:${AWS::AccountId}:function:${PilotStackName}-"+role)}]}}}
    template["Outputs"][name]={"Description":"Unattached "+role+" invocation policy ARN","Value":ref(name)}
out=root/"infra/trace-organization-caller-policies.json"
out.write_text(json.dumps(template,indent=2)+"\n")
print(out)
