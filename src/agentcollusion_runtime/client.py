"""A synchronous, standard-library client. No automatic retries or redirects."""

from __future__ import annotations

import http.client
import json
import math
from datetime import datetime, timezone
from pathlib import Path
import re
import ssl
from typing import Any, Mapping
from urllib.parse import quote, urlsplit
from uuid import uuid4

_CREDENTIAL = re.compile(r"[A-Za-z0-9_-]{43}\Z")
_ERROR_CODE = re.compile(r"[A-Z][A-Z0-9_]{0,63}\Z")
_MAX_REQUEST_BYTES = 1024 * 1024
_MAX_RESPONSE_BYTES = 64 * 1024 * 1024


def utc_timestamp(value: datetime) -> str:
    """Format an aware datetime as the host's canonical UTC millisecond timestamp."""
    if not isinstance(value, datetime) or value.tzinfo is None or value.utcoffset() is None:
        raise ValueError("Supply a timezone-aware datetime.")
    return value.astimezone(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")


class TransportError(Exception):
    """No trustworthy Runtime reply. Writes may already have happened."""

    def __init__(self, code: str, *, method: str):
        self.code = code
        self.may_have_committed = method not in {"GET", "HEAD"}
        super().__init__(f"Runtime transport failed ({code}).")


class ProtocolError(TransportError):
    """The endpoint's reply was not the bounded JSON object expected here."""


class ClientError(Exception):
    """An HTTP error response, retaining its code without its potentially private body."""

    def __init__(self, status: int, code: str, *, method: str):
        self.status = status
        self.code = code if _ERROR_CODE.fullmatch(code) else "HTTP_ERROR"
        self.may_have_committed = method not in {"GET", "HEAD"}
        super().__init__(f"Runtime returned HTTP {status} ({self.code}).")


def _credential(value: str) -> str:
    if not isinstance(value, str) or not _CREDENTIAL.fullmatch(value):
        raise ValueError("Expected a Runtime credential.")
    return value


def _header(value: str, label: str) -> str:
    if not isinstance(value, str) or not value or len(value) > 512 or any(ord(c) < 32 or ord(c) > 126 for c in value):
        raise ValueError(f"Expected a printable ASCII {label}.")
    return value


def _segment(value: str) -> str:
    if not isinstance(value, str) or not value:
        raise ValueError("Expected a nonempty resource ID.")
    return quote(value, safe="")


def _object(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("Duplicate JSON property.")
        result[key] = value
    return result


def _constant(_: str) -> Any:
    raise ValueError("Expected a finite JSON number.")


def _validate_json(value: Any, depth: int = 0) -> None:
    if depth > 128:
        raise ValueError("JSON nesting exceeds the client limit.")
    if value is None or isinstance(value, (str, bool)):
        return
    if isinstance(value, int):
        if abs(value) > 9007199254740991:
            raise ValueError("Expected finite, interoperable JSON numbers.")
        return
    if isinstance(value, float):
        if not math.isfinite(value) or value.is_integer() and abs(value) > 9007199254740991:
            raise ValueError("Expected finite, interoperable JSON numbers.")
        return
    if isinstance(value, dict):
        if any(not isinstance(key, str) for key in value):
            raise ValueError("JSON object keys must be strings.")
        for item in value.values():
            _validate_json(item, depth + 1)
        return
    if isinstance(value, (list, tuple)):
        for item in value:
            _validate_json(item, depth + 1)
        return
    raise ValueError("Expected JSON data.")


class RuntimeClient:
    """Use the host's explicit CA and credential, with per-socket timeouts.

    Responses remain reports from the configured host. Exported signatures need
    independent verification; this client does not authenticate their meaning.
    """

    def __init__(self, *, url: str, ca: str, token: str, timeout_seconds: float = 30,
                 max_response_bytes: int = _MAX_RESPONSE_BYTES):
        if not isinstance(url, str) or any(ord(c) <= 32 for c in url):
            raise ValueError("Expected an exact HTTPS Runtime origin.")
        try:
            parsed = urlsplit(url)
            port = parsed.port
        except ValueError:
            raise ValueError("Expected an exact HTTPS Runtime origin.") from None
        if (parsed.scheme != "https" or not parsed.hostname or parsed.username is not None or
                parsed.password is not None or parsed.path not in {"", "/"} or "?" in url or "#" in url):
            raise ValueError("Expected an exact HTTPS Runtime origin without credentials, path, query or fragment.")
        if not isinstance(ca, str) or not ca.strip():
            raise ValueError("Supply the independently trusted Runtime CA certificate.")
        if isinstance(timeout_seconds, bool) or not isinstance(timeout_seconds, (int, float)) or not math.isfinite(timeout_seconds) or not 0.1 <= timeout_seconds <= 300:
            raise ValueError("timeout_seconds must be 0.1–300.")
        if isinstance(max_response_bytes, bool) or not isinstance(max_response_bytes, int) or not 1 <= max_response_bytes <= _MAX_RESPONSE_BYTES:
            raise ValueError("max_response_bytes must be 1–67108864.")
        self._token = _credential(token)
        if port is not None and port < 1:
            raise ValueError("Expected a Runtime port from 1 to 65535.")
        self._host, self._port = parsed.hostname, port if port is not None else 443
        self._timeout = timeout_seconds
        self._max_response_bytes = max_response_bytes
        self._context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        self._context.minimum_version = ssl.TLSVersion.TLSv1_2
        self._context.load_verify_locations(cadata=ca)
        self._context.set_alpn_protocols(["http/1.1"])

    @classmethod
    def from_config(cls, config: Mapping[str, Any], **options: Any) -> RuntimeClient:
        return cls(url=config["url"], ca=config["ca"], token=config["token"], **options)

    @classmethod
    def from_file(cls, file: str | Path, **options: Any) -> RuntimeClient:
        with Path(file).open("rb") as stream:
            value = stream.read(1024 * 1024 + 1)
        if len(value) > 1024 * 1024:
            raise ValueError("Runtime configuration exceeds 1 MiB.")
        config = json.loads(value.decode("utf-8"), object_pairs_hook=_object, parse_constant=_constant)
        if not isinstance(config, dict):
            raise ValueError("Expected a Runtime configuration object.")
        return cls.from_config(config, **options)

    def _request(self, method: str, path: str, value: Any = None,
                 headers: Mapping[str, str] | None = None) -> dict[str, Any]:
        _validate_json(value)
        body = None if value is None else json.dumps(value, allow_nan=False, separators=(",", ":")).encode("utf-8")
        if body is not None and len(body) > _MAX_REQUEST_BYTES:
            raise ValueError("Runtime request exceeds 1 MiB.")
        request_headers = {"Authorization": f"Bearer {self._token}", "Accept": "application/json"}
        if body is not None:
            request_headers["Content-Type"] = "application/json"
        if headers:
            request_headers.update(headers)
        connection = http.client.HTTPSConnection(self._host, self._port, context=self._context, timeout=self._timeout)
        try:
            connection.request(method, "/v1/" + path, body=body, headers=request_headers)
            response = connection.getresponse()
            raw = response.read(self._max_response_bytes + 1)
            if len(raw) > self._max_response_bytes:
                raise ProtocolError("RESPONSE_TOO_LARGE", method=method)
            is_json = response.getheader("Content-Type", "").split(";", 1)[0].strip().lower() == "application/json"
            decoded = None
            if is_json:
                try:
                    decoded = json.loads(raw.decode("utf-8"), object_pairs_hook=_object, parse_constant=_constant)
                    _validate_json(decoded)
                except (ValueError, UnicodeError, RecursionError):
                    if 200 <= response.status < 300:
                        raise ProtocolError("INVALID_JSON", method=method) from None
            if not 200 <= response.status < 300:
                error = decoded.get("error") if isinstance(decoded, dict) else None
                code = error.get("code") if isinstance(error, dict) else None
                if code == self._token or (headers and code == headers.get("X-Claim-Token")):
                    code = None
                raise ClientError(response.status, code if isinstance(code, str) else "HTTP_ERROR", method=method)
            if not is_json or not isinstance(decoded, dict):
                raise ProtocolError("INVALID_RESPONSE", method=method)
            return decoded
        except (ProtocolError, ClientError):
            raise
        except ssl.SSLCertVerificationError:
            raise TransportError("TLS_VERIFICATION", method=method) from None
        except TimeoutError:
            raise TransportError("TIMEOUT", method=method) from None
        except (OSError, http.client.HTTPException):
            raise TransportError("CONNECTION_ERROR", method=method) from None
        finally:
            connection.close()

    def info(self) -> dict[str, Any]:
        return self._request("GET", "info")

    def agents(self) -> dict[str, Any]:
        return self._request("GET", "agents")

    def create_agent(self, agent: Mapping[str, Any]) -> dict[str, Any]:
        return self._request("POST", "agents", dict(agent))

    def revoke_agent(self, agent_id: str) -> dict[str, Any]:
        return self._request("DELETE", f"agents/{_segment(agent_id)}")

    def grant(self, grant: Mapping[str, Any]) -> dict[str, Any]:
        return self._request("POST", "grants", dict(grant))

    def revoke_grant(self, grant_id: str) -> dict[str, Any]:
        return self._request("DELETE", f"grants/{_segment(grant_id)}")

    def submit(self, task: Mapping[str, Any], key: str | None = None, claim_token: str | None = None) -> dict[str, Any]:
        headers = {"Idempotency-Key": _header(key if key is not None else str(uuid4()), "idempotency key")}
        if claim_token is not None:
            headers["X-Claim-Token"] = _credential(claim_token)
        return self._request("POST", "tasks", dict(task), headers)

    def tasks(self) -> dict[str, Any]:
        return self._request("GET", "tasks")

    def inbox(self) -> dict[str, Any]:
        return self._request("GET", "inbox")

    def task(self, task_id: str) -> dict[str, Any]:
        return self._request("GET", f"tasks/{_segment(task_id)}")

    def claim(self, task_id: str, lease_ms: int = 60000) -> dict[str, Any]:
        return self._request("POST", f"tasks/{_segment(task_id)}/claim", {"leaseMs": lease_ms})

    def heartbeat(self, task_id: str, claim_token: str, lease_ms: int = 60000) -> dict[str, Any]:
        return self._request("POST", f"tasks/{_segment(task_id)}/heartbeat", {"leaseMs": lease_ms}, {"X-Claim-Token": _credential(claim_token)})

    def put_artifact(self, task_id: str, artifact_id: str, value: Any, claim_token: str,
                     media_type: str = "application/json") -> dict[str, Any]:
        return self._request("PUT", f"tasks/{_segment(task_id)}/artifacts/{_segment(artifact_id)}",
                             {"value": value, "mediaType": media_type}, {"X-Claim-Token": _credential(claim_token)})

    def artifact(self, task_id: str, artifact_id: str) -> dict[str, Any]:
        return self._request("GET", f"tasks/{_segment(task_id)}/artifacts/{_segment(artifact_id)}")

    def invoke_tool(self, task_id: str, tool_id: str, value: Any, claim_token: str,
                    *, traceparent: str | None = None) -> dict[str, Any]:
        headers = {"X-Claim-Token": _credential(claim_token)}
        if traceparent is not None:
            headers["traceparent"] = _header(traceparent, "traceparent")
        return self._request("POST", f"tasks/{_segment(task_id)}/tools/{_segment(tool_id)}", {"value": value}, headers)

    def inspect_tool(self, invocation_id: str) -> dict[str, Any]:
        return self._request("GET", f"tool-calls/{_segment(invocation_id)}")

    def reconcile_tool(self, invocation_id: str, observation: Mapping[str, Any]) -> dict[str, Any]:
        return self._request("POST", f"tool-calls/{_segment(invocation_id)}/reconcile", dict(observation))

    def complete(self, task_id: str, result: Mapping[str, Any], claim_token: str) -> dict[str, Any]:
        return self._request("POST", f"tasks/{_segment(task_id)}/complete", {"result": dict(result)}, {"X-Claim-Token": _credential(claim_token)})

    def fail(self, task_id: str, result: Mapping[str, Any], claim_token: str) -> dict[str, Any]:
        return self._request("POST", f"tasks/{_segment(task_id)}/fail", {"result": dict(result)}, {"X-Claim-Token": _credential(claim_token)})

    def cancel(self, task_id: str) -> dict[str, Any]:
        return self._request("POST", f"tasks/{_segment(task_id)}/cancel", {})

    def receipt(self, task_id: str) -> dict[str, Any]:
        return self._request("GET", f"tasks/{_segment(task_id)}/receipt")

    def audit(self) -> dict[str, Any]:
        return self._request("GET", "audit")
