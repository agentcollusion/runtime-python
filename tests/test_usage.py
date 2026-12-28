import os
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
import json

from agentcollusion_runtime.usage import report_usage


class UsageTests(unittest.TestCase):
    def test_link_requires_both_permissions(self):
        code = "0123456789abcdef" * 2
        key = "AGENTCOLLUSION_PYTHON_LINK"
        with TemporaryDirectory() as folder, patch.object(Path, "home", return_value=Path(folder)), \
                patch.dict(os.environ, {"DO_NOT_TRACK": "0", key: code}), \
                patch("agentcollusion_runtime.usage.HTTPSConnection") as https:
            with report_usage():
                pass
            with patch.dict(os.environ, {"DO_NOT_TRACK": "1"}), report_usage(consent=True):
                pass
            https.assert_not_called()
            self.assertEqual(list(Path(folder).iterdir()), [])
            with report_usage(consent=True):
                pass
            with self.assertRaises(ValueError), report_usage(consent=True):
                raise ValueError("test failure")
            rows = [json.loads(c.args[2]) for c in https.return_value.request.call_args_list]
            self.assertEqual([r["event"] for r in rows], ["start", "success", "start", "failure"])
            for row in rows:
                self.assertEqual((row["link"], row["linkConsent"], row["linkVersion"]),
                                 (code, "v1", "0.1.0a3"))
            visitor_file, = Path(folder).iterdir()
            self.assertEqual(visitor_file.read_text(), rows[0]["visitor"])
            https.reset_mock()
            for invalid in ["", code.upper(), code + "\n", code[:-1], "z" * 32]:
                with patch.dict(os.environ, {key: invalid}), report_usage(consent=True):
                    pass
            calls = https.return_value.request.call_args_list
            self.assertEqual(len(calls), 10)
            for call in calls:
                self.assertEqual(set(json.loads(call.args[2])), {"visitor", "event", "product", "consent"})
            https.reset_mock()
            with report_usage(consent=True):
                del os.environ[key]
            start, end = [json.loads(c.args[2]) for c in https.return_value.request.call_args_list]
            self.assertEqual(start["link"], code)
            self.assertNotIn("link", end)

    def test_scope(self):
        with TemporaryDirectory() as folder, patch.object(Path, "home", return_value=Path(folder)), \
                patch.dict(os.environ, {"DO_NOT_TRACK": "0", "AGENTCOLLUSION_PYTHON_LINK": ""}), \
                patch("agentcollusion_runtime.usage.HTTPSConnection") as https:
            with report_usage():
                pass
            with patch.dict(os.environ, {"DO_NOT_TRACK": "1"}), report_usage(consent=True):
                pass
            https.assert_not_called()
            self.assertEqual(list(Path(folder).iterdir()), [])
            with report_usage(consent=True):
                pass
            with self.assertRaisesRegex(ValueError, "confidential"), report_usage(consent=True):
                raise ValueError("confidential")
            file, = Path(folder).iterdir()
            os.utime(file, (2, 2))
            with report_usage(consent=True):
                pass
            bodies = []
            for call in https.return_value.request.call_args_list:
                method, path, body, headers = call.args
                self.assertEqual(method, "POST")
                self.assertEqual(path, "/downloads/usage")
                self.assertEqual(headers, {"Content-Type": "application/json"})
                data = json.loads(body)
                self.assertEqual(set(data), {"visitor", "product", "consent", "event"})
                self.assertRegex(data["visitor"], "^[a-f0-9]{32}$")
                self.assertEqual((data["product"], data["consent"]), ("python_cli", "v1"))
                bodies.append(data)
            https.assert_called_with("agentcollusion.ai", timeout=1.5)
            self.assertEqual([b["event"] for b in bodies],
                             ["start", "success", "start", "failure", "start", "success"])
            self.assertEqual(bodies[0]["visitor"], bodies[3]["visitor"])
            self.assertNotEqual(bodies[0]["visitor"], bodies[4]["visitor"])
            https.side_effect = OSError("offline")
            with report_usage(consent=True):
                pass
            file.write_text("invalid")
            with report_usage(consent=True):
                pass
            self.assertEqual(https.call_count, 8)

    def test_opted_in_runtime_call_preserves_result_when_reporting_fails(self):
        from agentcollusion_runtime import RuntimeClient
        from support import RuntimeFixture

        with RuntimeFixture() as host:
            client = RuntimeClient.from_config(host.config['config'])
            with TemporaryDirectory() as folder, patch.object(Path, "home", return_value=Path(folder)), \
                    patch.dict(os.environ, {"DO_NOT_TRACK": "0", "AGENTCOLLUSION_PYTHON_LINK": ""}), \
                    patch("agentcollusion_runtime.usage.HTTPSConnection", side_effect=OSError("offline")) as https:
                self.assertEqual(client.info()["actor"], "owner")
                https.assert_not_called()
                with report_usage(consent=True):
                    self.assertEqual(client.info()["actor"], "owner")
                self.assertEqual(https.call_count, 2)
