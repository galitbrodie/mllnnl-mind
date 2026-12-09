"""Logging filter that removes tokens and secrets from log lines.

Meta's Graph API takes the access token as a URL parameter, and HTTP libraries log
request URLs. This filter blanks those values before any line reaches the logs.
"""

import logging
import re

_SENSITIVE = re.compile(r"(access_token|appsecret_proof|input_token|client_secret)=[^&\s\"']+", re.I)
_BEARER = re.compile(r"(Bearer\s+)[A-Za-z0-9._\-]+")


def redact(text: str) -> str:
    return _BEARER.sub(r"\1[redacted]", _SENSITIVE.sub(r"\1=[redacted]", text))


class RedactSecrets(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        try:
            message = record.getMessage()
        except Exception:
            return True
        cleaned = redact(message)
        if cleaned != message:
            record.msg, record.args = cleaned, None
        return True
