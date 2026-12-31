"""Exercise the dashboard adapter without any real service, keys or third-party imports."""
import runpy
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

ADAPTER = Path(__file__).resolve().parents[1] / "deploy/matrix/dashboard_logs.py"


class MatrixDashboardTests(unittest.TestCase):
    def setUp(self):
        self.handlers = dict.fromkeys(("api_logs", "api_logs_tail", "api_logs_clear"))
        self.response = Mock(status_code=200)
        self.get = Mock(return_value=self.response)
        request = SimpleNamespace(args=Mock())
        request.args.get.side_effect = lambda name, default, **kw: 5000 if name == "lines" else default
        modules = {
            "app": SimpleNamespace(
                MANAGEMENT_API_KEY="fake-secret",
                MANAGEMENT_API_URL="http://cpa:8317",
                app=SimpleNamespace(view_functions=self.handlers),
                format_file_size=str,
            ),
            "flask": SimpleNamespace(request=request, jsonify=lambda **kw: kw),
            "requests": SimpleNamespace(get=self.get, RequestException=OSError),
        }
        with patch.dict(sys.modules, modules):
            runpy.run_path(str(ADAPTER))

    def test_read_is_scoped_bounded_and_redacted(self):
        self.response.json.return_value = {
            "lines": ["normal line", "Authorization: hidden", "text fake-secret", "?token=abc"],
            "line-count": 7,
        }
        result = self.handlers["api_logs_tail"]()
        self.get.assert_called_once_with(
            "http://cpa:8317/v8/management/observability/logs",
            params={"limit": 1000},
            headers={"Authorization": "Bearer fake-secret"},
            allow_redirects=False,
            timeout=(2, 6),
        )
        self.assertEqual(result["total_lines"], 7)
        self.assertEqual(result["content"], "normal line\n" + "[敏感日志已隐藏]\n" * 3)

    def test_missing_logs_errors_and_clear(self):
        self.assertEqual(self.handlers["api_logs_clear"]()[1], 403)
        self.get.assert_not_called()
        self.response.status_code = 401
        self.assertEqual(self.handlers["api_logs"]()[1], 503)
        self.response.status_code = 200
        self.response.json.return_value = {"lines": [None]}
        self.assertEqual(self.handlers["api_logs"]()[1], 503)
        self.get.side_effect = OSError("unavailable")
        self.assertEqual(self.handlers["api_logs_tail"]()[1], 503)
