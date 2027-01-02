import io,json,unittest
from pathlib import Path
from traceproof.aws_client import TraceAWSClient

ARN="arn:aws:lambda:us-east-2:123456789012:function:trace-organization-pilot-"

class Fake:
    def __init__(self,fail=False):
        self.calls=[];self.fail=fail
    def invoke(self,**kw):
        self.calls.append(kw)
        if self.fail: raise TimeoutError("sensitive detail")
        return {"StatusCode":200,"Payload":io.BytesIO(b'{"status":"succeeded","code":"SYNTHETIC_EXECUTED"}')}

class AWSClientTests(unittest.TestCase):
    def test_scope_and_roles(self):
        f=Fake();a=TraceAWSClient(f,ARN+"agent","agent")
        self.assertEqual(a.propose("r")["code"],"SYNTHETIC_EXECUTED")
        self.assertEqual(f.calls[0]["FunctionName"],ARN+"agent")
        self.assertEqual(json.loads(f.calls[0]["Payload"])["provider"],"synthetic")
        with self.assertRaises(PermissionError): a.review("r",approve=True)
        e=TraceAWSClient(f,ARN+"engineering","engineering")
        e.review("r",approve=False)
        with self.assertRaises(PermissionError):e.execute("r")
        with self.assertRaises(ValueError): TraceAWSClient(f,ARN+"security","agent")
        with self.assertRaises(ValueError): TraceAWSClient(f,ARN+"agent:latest","agent")

    def test_ambiguous_response_never_retries(self):
        f=Fake(fail=True);a=TraceAWSClient(f,ARN+"agent","agent")
        r=a.execute("r")
        self.assertEqual(r,{"status":"unknown","code":"INVOCATION_NOT_CONFIRMED"})
        self.assertEqual(len(f.calls),1)

    def test_policies_unattached_and_exact(self):
        t=json.loads((Path(__file__).parents[1]/"infra/trace-organization-caller-policies.json").read_text())
        for role in ("agent","engineering","security"):
            p=t["Resources"][role.title()+"CallerPolicy"]["Properties"]
            self.assertTrue(not any(x in p for x in ("Users","Groups","Roles")))
            s=p["PolicyDocument"]["Statement"]
            self.assertEqual(len(s),1)
            self.assertEqual(s[0]["Action"],"lambda:InvokeFunction")
            self.assertTrue(s[0]["Resource"]["Fn::Sub"].endswith("-"+role))
            self.assertNotIn("*",s[0]["Resource"]["Fn::Sub"])
