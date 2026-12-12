"""成功才推进版本、旧 EXE 保护及静默发布门禁回归测试。"""
from __future__ import annotations

import json
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from build_assets import build_all as release


class VersionTests(unittest.TestCase):
    """版本使用整数十分位，候选计算不改写成功状态。"""

    def test_integer_tenths_rollover(self) -> None:
        """1.9 -> 2.0，而不是 1.10。"""
        self.assertEqual(release.version_text(19 + 1), "2.0")
        self.assertEqual(release.version_text(10 + 1), "1.1")

    def test_invalid_versions_are_rejected(self) -> None:
        """不接受浮点数、布尔值或无效历史。"""
        for value in (1.1, True, 0, 9):
            with self.subTest(value=value), self.assertRaises(ValueError):
                release.version_text(value)

    def test_resource_is_candidate_only(self) -> None:
        """生成新资源不提前修改当前版本文件。"""
        before = Path(release.VERSION_FILE).read_bytes()
        text = release.candidate_resource(20, "sample_V2.0.exe")
        self.assertIn("filevers=(2, 0, 0, 0)", text)
        self.assertIn("'FileVersion', '2.0.0.0'", text)
        self.assertIn("'OriginalFilename', 'sample_V2.0.exe'", text)
        self.assertEqual(Path(release.VERSION_FILE).read_bytes(), before)

    def test_bad_state_is_not_reset_to_one(self) -> None:
        """损坏状态必须失败，不重置或猜测下一版本。"""
        with tempfile.TemporaryDirectory() as folder:
            (Path(folder) / "release_version.json").write_text(
                '{"version_tenths": "11"}', encoding="utf-8")
            with patch.object(release, "PROJECT", folder), self.assertRaises(ValueError):
                release.current_tenths()

    def test_failed_process_cannot_reuse_stale_exe(self) -> None:
        """即使路径有旧EXE，PyInstaller返回失败也必须停止。"""
        with tempfile.TemporaryDirectory() as folder:
            output = Path(folder) / "dist" / "candidate.exe"
            output.parent.mkdir()
            output.write_bytes(b"stale")
            failed = subprocess.CompletedProcess([], 1, "", "build failure")
            with patch.object(release, "run", return_value=failed), \
                    self.assertRaisesRegex(RuntimeError, "构建失败"):
                release.build(release.VERSION_FILE, "candidate", folder)


class PublicationGateTests(unittest.TestCase):
    """每种失败均保留原产物和权威版本，成功才推进。"""

    def setUp(self) -> None:
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.root = Path(self.folder.name)
        self.assets = self.root / "assets"
        self.assets.mkdir()
        self.resource = self.assets / "version_info.txt"
        self.resource.write_bytes(Path(release.VERSION_FILE).read_bytes())
        self.old_resource = self.resource.read_bytes()
        self.original = self.root / (release.APP_NAME + ".exe")
        self.original.write_bytes(b"old valid release")
        (self.root / "main.py").write_text("pass\n", encoding="utf-8")
        self.candidate = self.root / "candidate.exe"
        self.candidate.write_bytes(b"new candidate release")
        for name, value in (("PROJECT", str(self.root)), ("HERE", str(self.assets)),
                            ("VERSION_FILE", str(self.resource))):
            guard = patch.object(release, name, value)
            guard.start()
            self.addCleanup(guard.stop)
        guard = patch("sys.argv", ["build_all.py"])
        guard.start()
        self.addCleanup(guard.stop)

    def execute(self, failure: str | None = None) -> None:
        """用隔离临时项目验证发布状态机，不触碰真实产物和证书。"""
        result = subprocess.CompletedProcess([], 1 if failure == "tests" else 0, "", "test result")
        with patch.object(release, "run", return_value=result) as runner, \
                patch.object(release, "ensure_icon"), \
                patch.object(release, "build", return_value=str(self.candidate),
                             side_effect=RuntimeError("build failed") if failure == "build" else None), \
                patch.object(release, "ensure_cert", return_value=("test-thumb", "test.cer")), \
                patch.object(release, "sign", return_value=failure != "sign"), \
                patch.object(release, "verify", return_value=failure != "verify"), \
                patch.object(release, "verify_artifact"), \
                patch.object(release, "smoke", return_value=failure != "smoke"):
            release.main()
            command = runner.call_args_list[0].args[0]
            self.assertEqual(Path(command[2]).name, "run_tests_silent.py")
            self.assertIn("--timeout", command)
            self.assertEqual(runner.call_args_list[0].kwargs["timeout"], 930)

    def test_all_failure_gates_preserve_old_release(self) -> None:
        """测试/构建/签名/验证/冒烟任一失败均不消耗版本。"""
        for gate in ("tests", "build", "sign", "verify", "smoke"):
            with self.subTest(gate=gate), self.assertRaises(RuntimeError):
                self.execute(gate)
            self.assertFalse((self.root / "release_version.json").exists())
            self.assertEqual(self.original.read_bytes(), b"old valid release")
            self.assertEqual(self.resource.read_bytes(), self.old_resource)

    def test_success_records_version_and_artifact_hash(self) -> None:
        """所有门禁成功后，版本化文件、通用文件和元数据一致。"""
        self.execute()
        state = json.loads((self.root / "release_version.json").read_text(encoding="utf-8"))
        current = release.current_tenths()
        self.assertEqual(current, state["version_tenths"])
        self.assertEqual(state["version"], "V" + release.version_text(current))
        self.assertEqual((self.root / state["artifact"]).read_bytes(), self.original.read_bytes())
        self.assertEqual(state["version"], json.loads(
            (self.assets / "release_report.json").read_text(encoding="utf-8"))["version"])

    def test_release_cannot_skip_sign_or_smoke(self) -> None:
        """不允许跳过关键门禁却写入成功发布状态。"""
        for flag in ("--no-sign", "--no-smoke"):
            with self.subTest(flag=flag), patch("sys.argv", ["build_all.py", flag]), \
                    self.assertRaises(SystemExit):
                release.main()
        self.assertFalse((self.root / "release_version.json").exists())


class HiddenCompiledEntryTests(unittest.TestCase):
    """专用离线入口必须使用真实隐藏Tk控件，且不访问真实网络。"""

    def test_source_self_test_is_hidden_and_offline(self) -> None:
        """隔离用户配置，验证编译前与编译后共用的自检逻辑。"""
        import os
        import main
        with tempfile.TemporaryDirectory() as directory:
            report = Path(directory) / "report.json"
            with patch.dict(os.environ, {"APPDATA": directory, "LOCALAPPDATA": directory}), \
                    patch.object(main.PospalClient, "_request") as request:
                code = main.run_silent_self_test(str(report))
            self.assertEqual(code, 0)
            request.assert_not_called()
            data = json.loads(report.read_text(encoding="utf-8"))
            self.assertEqual(data["RESULT"], "PASS")
            self.assertTrue(data["PASS_hidden_window"])
            self.assertTrue(data["PASS_other_account_independent"])


if __name__ == "__main__":
    unittest.main()
