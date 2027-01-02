"""Reproducibly package the IAM-only Phase 3 pilot (one tenant per stack)."""
import base64,json,zlib
from pathlib import Path
root=Path(__file__).resolve().parents[1]
policy=(root/"traceproof/organization_policy.py").read_text()
module=(root/"traceproof/organization_cloud.py").read_text()
source=policy+"\n\n"+module.replace("from .organization_policy import Actor, Approval, OrganizationPolicy, Rule, fingerprint\n","")
compile(source,"index.py","exec")
encoded=base64.b64encode(zlib.compress(source.encode(),9)).decode()
loader="import base64,zlib\nexec(compile(zlib.decompress(base64.b64decode("+repr(encoded)+")), 'index.py', 'exec'),globals())\n"
ref=lambda x:{"Ref":x}
sub=lambda x:{"Fn::Sub":x}
att=lambda x,y:{"Fn::GetAtt":[x,y]}
ctx="com.aws.cloudformation.Context"
t={"AWSTemplateFormatVersion":"2010-09-09","Description":"Phase 3 private organizational governance pilot: role-separated review and atomic synthetic execution",
   "Metadata":{"AWSToolsMetrics":{"AWSAgentToolkit":"aws-cloudformation@3"},ctx:{"must":["No public endpoint","Synthetic execution only","Assign caller invoke permissions independently"],"ref":["research/ORGANIZATION-CLOUD-001.md"]}},
   "Parameters":{"Tenant":{"Type":"String","Default":"pilot","AllowedPattern":"[A-Za-z0-9_.-]{1,100}"},
                 "Scope":{"Type":"String","Default":"sandbox/repository","AllowedPattern":"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+"},
                 "RequestTTL":{"Type":"Number","Default":3600,"MinValue":1,"MaxValue":86400}},
   "Resources":{},"Outputs":{}}
resources=t["Resources"]
def add(name,kind,props,why,must,**extra):
    resources[name]={"Type":kind,"Properties":props,"Metadata":{ctx:{"why":why,"must":must}},**extra}
add("EvidenceTable","AWS::DynamoDB::Table",{"BillingMode":"PAY_PER_REQUEST","AttributeDefinitions":[{"AttributeName":"event_id","AttributeType":"S"}],
    "KeySchema":[{"AttributeName":"event_id","KeyType":"HASH"}],"SSESpecification":{"SSEEnabled":True},
    "PointInTimeRecoverySpecification":{"PointInTimeRecoveryEnabled":True},"DeletionProtectionEnabled":True},
    "Separate durable approval and claim records",["No runtime delete/update","Retain evidence"],DeletionPolicy="Retain",UpdateReplacePolicy="Retain")
for subject in ("agent","engineering","security"):
    name=subject.title()
    fn=sub("${AWS::StackName}-"+subject)
    add(name+"Logs","AWS::Logs::LogGroup",{"LogGroupName":sub("/aws/lambda/${AWS::StackName}-"+subject),"RetentionInDays":30},
        "Bounded audit checkpoint logs",["Never log credentials or raw events"],DeletionPolicy="Retain",UpdateReplacePolicy="Retain")
    def permit(actions,stages):
        return {"Effect":"Allow","Action":actions,"Resource":att("EvidenceTable","Arn"),
            "Condition":{"ForAllValues:StringLike":{"dynamodb:LeadingKeys":[sub(s+"#${Tenant}#*") for s in stages]},"Null":{"dynamodb:LeadingKeys":"false"}}}
    statements=[{"Effect":"Allow","Action":["logs:CreateLogStream","logs:PutLogEvents"],
        "Resource":sub("arn:${AWS::Partition}:logs:${AWS::Region}:${AWS::AccountId}:log-group:/aws/lambda/${AWS::StackName}-"+subject+":log-stream:*")}]
    if subject=="agent":
        statements.extend([permit(["dynamodb:GetItem","dynamodb:ConditionCheckItem"],["proposal","engineering","security"]),
                           permit(["dynamodb:PutItem"],["proposal","claim","result"])])
    else:
        statements.extend([permit(["dynamodb:GetItem"],["proposal"]),permit(["dynamodb:PutItem"],[subject])])
    add(name+"Role","AWS::IAM::Role",{"AssumeRolePolicyDocument":{"Version":"2012-10-17","Statement":[{"Effect":"Allow","Principal":{"Service":"lambda.amazonaws.com"},"Action":"sts:AssumeRole"}]},
        "Policies":[{"PolicyName":"Phase3StagePermissions","PolicyDocument":{"Version":"2012-10-17","Statement":statements}}]},
        "Separate runtime stage and tenant permissions",["Agent cannot write reviewer rows","Reviewers cannot write claims","No provider or secret permissions"])
    add(name+"Function","AWS::Lambda::Function",{"FunctionName":fn,"Runtime":"python3.12","Handler":"index.handler","Role":att(name+"Role","Arn"),"Code":{"ZipFile":loader},
        "Timeout":15,"MemorySize":256,"ReservedConcurrentExecutions":5,
        "Environment":{"Variables":{"TRACE_TENANT":ref("Tenant"),"TRACE_SCOPE":ref("Scope"),"TRACE_REQUEST_TTL":ref("RequestTTL"),"TRACE_SUBJECT":subject,"TRACE_TABLE":ref("EvidenceTable")}}},
        "IAM-only synchronous invocation; fixed actor identity",["No public URL","Separate caller IAM permissions required"],DependsOn=[name+"Logs"])
    t["Outputs"][name+"Arn"]={"Description":"Private "+subject+" function ARN","Value":att(name+"Function","Arn")}
t["Outputs"]["EvidenceTableName"]={"Description":"Retained private evidence table","Value":ref("EvidenceTable")}
body=json.dumps(t,indent=2)+"\n"
assert len(body.encode())<51200
(root/"infra/trace-organization-cloud.json").write_text(body)
print(len(body.encode()),"bytes")
