"""Small AWS IAM client for Trace's private organizational pilot.

AWS credentials are resolved by boto3, not passed as model/tool input.
Use separate, least-privileged AWS identities per agent/reviewer. No retries
or automatic re-approval on ambiguous invocation outcomes.
"""
import json
import re

ARN = re.compile(r"arn:aws(?:-[a-z]+)*:lambda:[a-z0-9-]+:[0-9]{12}:function:[A-Za-z0-9_-]+")
ROLES = ("agent","engineering","security")
MAX_RESPONSE=65536


class TraceAWSClient:
    def __init__(self, client, function_arn, role):
        if role not in ROLES or not isinstance(function_arn,str) or not ARN.fullmatch(function_arn):
            raise ValueError("exact function ARN and supported caller role required")
        if not function_arn.endswith("-"+role):
            raise ValueError("function/role mismatch")
        self.client,self.function_arn,self.role=client,function_arn,role

    @classmethod
    def connect(cls,function_arn,role,*,region="us-east-2",profile=None):
        """Use AWS's default credential chain or opted-in local profile."""
        import boto3
        from botocore.config import Config
        session=boto3.Session(profile_name=profile,region_name=region)
        return cls(session.client("lambda",config=Config(retries={"total_max_attempts":1,"mode":"standard"},
                   connect_timeout=5,read_timeout=25)),function_arn,role)

    def _invoke(self,event):
        try:
            r=self.client.invoke(FunctionName=self.function_arn,InvocationType="RequestResponse",
                                 Payload=json.dumps(event,separators=(",",":")).encode())
            if r.get("StatusCode")!=200 or r.get("FunctionError"):
                return {"status":"unknown","code":"INVOCATION_NOT_CONFIRMED"}
            stream=r["Payload"]
            try: data=stream.read(MAX_RESPONSE+1)
            finally: stream.close()
            if len(data)>MAX_RESPONSE:
                return {"status":"unknown","code":"RESPONSE_NOT_CONFIRMED"}
            result=json.loads(data)
            permitted={"status","code","request_id","audit_tip"}
            if (not isinstance(result,dict) or not set(result)<=permitted
                    or result.get("status") not in ("denied","unknown","recorded","approval_required","succeeded")
                    or not isinstance(result.get("code"),str)):
                return {"status":"unknown","code":"RESPONSE_NOT_CONFIRMED"}
            return result
        except Exception:
            # A timeout may have reached the service. Do not retry or reissue.
            return {"status":"unknown","code":"INVOCATION_NOT_CONFIRMED"}

    def propose(self,request_id,*,scope="sandbox/repository"):
        if self.role!="agent": raise PermissionError("agent operation")
        return self._invoke({"op":"propose","request_id":request_id,"provider":"synthetic","action":"propose_change","scope":scope})

    def review(self,request_id,*,approve):
        if self.role not in ("engineering","security"): raise PermissionError("reviewer operation")
        if type(approve) is not bool: raise ValueError("explicit boolean required")
        return self._invoke({"op":"review","request_id":request_id,"approve":approve})

    def execute(self,request_id):
        if self.role!="agent": raise PermissionError("agent operation")
        return self._invoke({"op":"execute","request_id":request_id})
