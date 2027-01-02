"""Check the actual edge generator and its allow list against the ledger."""

import json
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from research_lab.antigravity_pool.deploy.matrix.signin.nginx import attach

POOL = Path(__file__).resolve().parents[1]
MATRIX = POOL / "deploy/matrix"


class MatrixSignInTests(unittest.TestCase):
    def setUp(self):
        ledger = json.loads((POOL / "ledger/test-groups.json").read_text())
        self.report = {
            "server_name": "ghelp-app-01",
            "check_scope": "server_loopback",
            "isolation_passed": True,
            "groups": [
                {
                    "sequence": g["sequence"],
                    "code": g["access"]["code"],
                    "port": g["access"]["port"],
                    "state": "reserved" if g["sequence"] == 7 else "verified",
                }
                for g in ledger["groups"] + ledger["deployment_variants"]
            ],
        }

    def generate(self, mode):
        with tempfile.TemporaryDirectory() as tmp:
            filename = Path(tmp) / "audit.json"
            filename.write_text(json.dumps(self.report))
            return subprocess.run(
                [
                    sys.executable,
                    str(MATRIX / "route_plan.py"),
                    mode,
                    "--bind",
                    "1.1.1.1",
                    "--report",
                    str(filename),
                ],
                check=False,
                capture_output=True,
                text=True,
            )

    def test_https_rollout_preserves_original_while_pending(self):
        self.report["groups"][-1]["https_pending"] = True
        result = self.generate("live")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertNotIn("agy-04-02", result.stdout)
        self.assertIn("agy-04-01.oaei.it.sc.cn 18510;", result.stdout)
        self.report["groups"][9]["https_pending"] = True
        self.assertNotEqual(self.generate("live").returncode, 0)

    def test_live(self):
        result = self.generate("live")
        self.assertEqual(result.returncode, 0, result.stderr)
        conf = result.stdout
        for g in self.report["groups"]:
            name = g["code"].replace(".", "-").lower() + ".oaei.it.sc.cn"
            if g["state"] == "verified":
                self.assertIn(f"{name} {g['port']};", conf)
            else:
                self.assertNotIn(name, conf)
        self.assertIn("agy-04-01.oaei.it.sc.cn 18510;", conf)
        self.assertIn("agy-04-02.oaei.it.sc.cn 18517;", conf)
        self.assertNotIn("agy-11-01", conf)
        self.assertEqual(conf.count("location ^~ /_oaei/"), 1)
        self.assertNotIn("ssl_verify_client", conf)
        self.assertIn("if ($ssl_server_name != $host)", conf)
        self.assertNotIn("ssl_client_", conf)
        self.assertIn("location = /_internal_oaei_auth {\n        internal;", conf)
        self.assertIn("return 303 https://oaei.it.sc.cn/_oaei/auth;", conf)
        self.assertNotIn("X-OAEI-Device", conf)
        self.assertIn("auth_request /_internal_oaei_auth;", conf)
        self.assertIn("proxy_set_header Cookie $oaei_cookie_result;", conf)
        self.assertIn("proxy_set_header X-OAEI-Internal check;", conf)
        self.assertIn("location = /_internal_oaei_compat {\n        internal;", conf)
        self.assertNotIn("return 204;", conf)
        self.assertIn("gzip on;", conf)
        self.assertIn("http2 on;", conf)
        self.assertIn("location = /_internal_oaei_icon {\n        internal;", conf)
        self.assertEqual(conf.count("GET:/favicon.ico 1;"), 3)
        self.assertIn("18504:GET:/favicon.ico 1;", conf)
        self.assertIn("18516:GET:/favicon.ico 1;", conf)
        self.assertIn("18514:POST:/api/system/updates/check 1;", conf)
        self.assertIn("proxy_pass_request_headers off;", conf)
        self.assertIn("proxy_pass http://127.0.0.1:18486/resolve;", conf)
        self.assertNotIn("login.py", conf)
        with self.assertRaises(ValueError):
            attach(conf)

    def test_scoped_immutable_scripts_and_css_use_private_cache(self):
        conf = self.generate("live").stdout
        paths = re.findall(r'"~(\^185[^"]+)" \$oaei_static_cache;', conf)
        self.assertEqual(len(paths), 5)
        static = "/_next/static"
        js = f"{static}/chunks/app/(dashboard)/home/page-330340285740cbb3.js"
        css = f"{static}/css/bee2a8c10a5c4bed.css"

        def eligible(key):
            return any(re.fullmatch(p, key) for p in paths)

        self.assertTrue(eligible("18517:200:" + js))
        self.assertTrue(eligible("18517:200:" + css))
        self.assertTrue(
            eligible(
                "18510:200:/_next/static/media/inter-latin-500-normal.a1b2c3d4.woff2"
            )
        )
        self.assertTrue(
            eligible("18511:200:/_next/static/media/586e57b3d60ee73a-s.p.woff2")
        )
        self.assertFalse(eligible("18517:200:/_next/static/media/inter-latin.woff2"))
        for key in (
            "18510:200:" + js,
            "18511:200:" + css,
            "18505:200:/assets/js/main.abcde01234.js",
            "18512:200:/assets/vendor-0bdcJYu4.css",
            "18516:200:/admin-next/assets/vendor-abcd1234.js",
        ):
            self.assertTrue(eligible(key))
        for key in (
            "18501:200:" + js,
            "18510:200:/api/settings",
            "18505:200:/assets/js/plain.js",
            "18517:401:" + js,
            "18517:200:/home",
            "18517:200:/api/keys",
            "18517:200:/_oaei/copy",
            f"18517:200:{static}/chunks/main.js",
            "18517:200:" + js + ".map",
        ):
            self.assertFalse(eligible(key))
        header = re.search(
            r'"~([^\n"]+immutable\$)" "private, max-age=604800, immutable";', conf
        )[1]
        good = (
            ":application/javascript; charset=UTF-8:public, max-age=31536000, immutable"
        )
        self.assertRegex(good, header)
        self.assertRegex(":font/woff2:public, max-age=31536000, immutable", header)
        locale = re.search(
            r'map \$args \$oaei_dictionary .*?"~([^"]+)"', conf, re.DOTALL
        )[1]
        self.assertRegex("v=3e8936cf257e&l=zh", locale)
        for extra in ("&param=1", "&l=zh&extra=1", "&l=../"):
            self.assertNotRegex("v=3e8936cf257e" + extra, locale)
        public = re.search(
            r'map "[^"]+" \$oaei_client_assets .*?"~([^"]+)"', conf, re.DOTALL
        )[1]
        self.assertRegex("GET:::application/javascript:", public)
        for value in (
            "GET:x=1::text/css:",
            "POST:::text/css:",
            "GET::id=a:text/css:",
            "GET:::application/json:",
            "GET:::application/javascript:no-store",
        ):
            self.assertNotRegex(value, public)
        self.assertRegex(good.replace("public, ", ""), header)
        self.assertIn('"18508:GET:/management.html:iframe:same-origin" 1;', conf)
        self.assertIn("rewrite ^ /_oaei/lts-frame? last;", conf)
        self.assertIn('"~^v=[a-f0-9]{12}$" $oaei_static_cache;', conf)
        for value in (
            "cookie=foo" + good,
            good.replace("javascript", "json"),
            good.replace("public", "private"),
        ):
            self.assertNotRegex(value, header)

    def test_rejects_unverified_gateway_and_mismatched_audit(self):
        with self.assertRaises(ValueError):
            attach(
                "server {\n    location / {\n        proxy_http_version 1.1;\n    }\n}"
            )
        self.report["groups"][6]["state"] = "verified"
        self.assertNotEqual(self.generate("live").returncode, 0)
        self.report["groups"][6]["state"] = "reserved"
        self.report["groups"][0]["port"] = 18516
        self.assertNotEqual(self.generate("test").returncode, 0)

    def test_challenge_excludes_login(self):
        result = self.generate("challenge")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertNotIn("18486", result.stdout)
        self.assertNotIn("signin-private.conf", result.stdout)
        self.assertIn("ssl_reject_handshake on;", result.stdout)


if __name__ == "__main__":
    unittest.main()
