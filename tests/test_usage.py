import os
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
import json

from agentcollusion_runtime.usage import report_usage


class UsageTests(unittest.TestCase):
    def test_scope(self):
        with TemporaryDirectory() as folder, patch.object(Path, "home", return_value=Path(folder)), \
                patch.dict(os.environ, {"DO_NOT_TRACK": "0"}), \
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
            https.assert_called_with("agentcollusion.ai", timeout=0.45)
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
                    patch.dict(os.environ, {"DO_NOT_TRACK": "0"}), \
                    patch("agentcollusion_runtime.usage.HTTPSConnection", side_effect=OSError("offline")) as https:
                self.assertEqual(client.info()["actor"], "owner")
                https.assert_not_called()
                with report_usage(consent=True):
                    self.assertEqual(client.info()["actor"], "owner")
                self.assertEqual(https.call_count, 2)
