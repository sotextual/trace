"""Fixed, read-only provider adapters for the organizational gateway.

The operator binds an exact resource and authenticated SDK client. Callers
never choose an ARN, credential, method, URL or provider payload at runtime.
Raw provider records are discarded. These adapters are not deployed.
"""
import re

STACK_ARN = re.compile(r"arn:aws(?:-[a-z0-9]+)*:cloudformation:[a-z0-9-]+:[0-9]{12}:stack/[A-Za-z][A-Za-z0-9-]{0,127}/[0-9a-fA-F-]{36}")


class AdapterError(Exception):
    """A bounded failure label; no underlying provider detail exposed."""


class CloudFormationStackMetadata:
    """Read one immutable stack ARN, not an ambiguous name or arbitrary query."""
    def __init__(self, client, stack_arn):
        if not isinstance(stack_arn, str) or not STACK_ARN.fullmatch(stack_arn):
            raise ValueError("exact CloudFormation stack ARN required")
        self._client, self._arn = client, stack_arn

    def __call__(self):
        try:
            response = self._client.describe_stacks(StackName=self._arn)
            rows = response.get("Stacks")
            if (not isinstance(rows, list) or len(rows) != 1
                    or rows[0].get("StackId") != self._arn
                    or not isinstance(rows[0].get("StackStatus"), str)
                    or not rows[0]["StackStatus"]):
                raise AdapterError("PROVIDER_RESPONSE")
        except AdapterError:
            raise
        except Exception:
            raise AdapterError("PROVIDER_UNKNOWN") from None
        # Deliberately return nothing: stack parameters/outputs can be sensitive.
