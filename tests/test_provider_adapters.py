import unittest
from traceproof.provider_adapters import CloudFormationStackMetadata,AdapterError

ARN="arn:aws:cloudformation:us-east-2:123456789012:stack/trace-test/12345678-1234-1234-1234-123456789012"

class Fake:
    def __init__(self,response=None,fail=False):
        self.calls=[]
        self.response=response
        self.fail=fail
    def describe_stacks(self,**kwargs):
        self.calls.append(kwargs)
        if self.fail: raise TimeoutError("private details")
        return self.response

class AdapterTests(unittest.TestCase):
    def test_exact_read_only_and_discard(self):
        f=Fake({"Stacks":[{"StackId":ARN,"StackStatus":"CREATE_COMPLETE","Outputs":[{"OutputValue":"sensitive"}]}]})
        self.assertIsNone(CloudFormationStackMetadata(f,ARN)())
        self.assertEqual(f.calls,[{"StackName":ARN}])
    def test_reject_names_and_mismatched_stack(self):
        for v in ("trace-test","*","https://example.com",ARN+"*"):
            with self.assertRaises(ValueError):CloudFormationStackMetadata(Fake(),v)
        for response in ({"Stacks":[]},{"Stacks":[{"StackId":ARN+"wrong","StackStatus":"CREATE_COMPLETE"}]},
                         {"Stacks":[{"StackId":ARN,"StackStatus":"CREATE_COMPLETE"}]*2}):
            with self.assertRaisesRegex(AdapterError,"PROVIDER_RESPONSE"):CloudFormationStackMetadata(Fake(response),ARN)()
    def test_provider_error_is_bounded(self):
        f=Fake(fail=True)
        with self.assertRaisesRegex(AdapterError,"^PROVIDER_UNKNOWN$"):CloudFormationStackMetadata(f,ARN)()
        self.assertEqual(len(f.calls),1)
