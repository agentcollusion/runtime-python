"""Check a prepared Runtime connection using one authenticated GET, without tasks."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import re

from agentcollusion_runtime import ClientError, RuntimeClient, TransportError


class CheckFailed(Exception):
    def __init__(self, code):
        self.code = code
        super().__init__(code)


def check_connection(config: Path, fingerprint: str, actor: str):
    # Pins and actor expectations must be supplied before contacting this host.
    if not re.fullmatch(r'[a-f0-9]{64}', fingerprint) or not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9._-]{0,127}', actor):
        raise CheckFailed('INVALID_EXPECTATION')
    client = RuntimeClient.from_file(config, timeout_seconds=3, max_response_bytes=65536)
    report = client.info()  # Exactly one GET; no submissions, claims or retries.
    if report.get('protocol') != 'agentcollusion-runtime/v1':
        raise CheckFailed('PROTOCOL_MISMATCH')
    if report.get('fingerprint') != fingerprint:
        raise CheckFailed('SIGNING_PIN_MISMATCH')
    if report.get('actor') != actor:
        raise CheckFailed('ACTOR_MISMATCH')
    return {'valid': True, 'request': 'GET /v1/info', 'tlsVerified': True,
            'authenticatedActorMatched': True, 'hostReportedSigningPinMatched': True,
            'taskOrToolRequestSent': False}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--config', type=Path, required=True, help='A private Runtime agent configuration file.')
    parser.add_argument('--fingerprint', required=True, help='A previously trusted lowercase SHA-256 signing fingerprint.')
    parser.add_argument('--actor', required=True, help='The exact previously expected agent ID, or owner.')
    args = parser.parse_args(argv)
    try:
        result = check_connection(args.config, args.fingerprint, args.actor)
    except (CheckFailed, ClientError, TransportError) as error:
        result = {'valid': False, 'code': error.code, 'taskOrToolRequestSent': False}
    except (ValueError, KeyError, TypeError, OSError):
        result = {'valid': False, 'code': 'CONFIG_INVALID', 'taskOrToolRequestSent': False}
    except KeyboardInterrupt:
        print(json.dumps({'valid': False, 'code': 'CANCELLED', 'taskOrToolRequestSent': False}))
        return 130
    except Exception:
        # Diagnostic output never includes config contents, remote bodies,
        # credentials, exceptions or tracebacks. Keep original files private.
        result = {'valid': False, 'code': 'CHECK_FAILED', 'taskOrToolRequestSent': False}
    print(json.dumps(result))
    return 0 if result['valid'] else 1


if __name__ == '__main__':
    raise SystemExit(main())
