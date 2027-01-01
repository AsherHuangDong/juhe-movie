"""文件定位层的回归：不启动文件管理器，只验证路径存在时才委托出去。"""

from __future__ import annotations

import os
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from juhe.ui import file_ops  # noqa: E402


class FileRevealTest(unittest.TestCase):
    def test_missing_file_is_not_opened(self) -> None:
        with patch.object(file_ops.os.path, "exists", return_value=False), \
                patch.object(file_ops.os, "startfile") as start:
            self.assertFalse(file_ops.reveal_in_explorer(r"C:\tmp\missing.mp4"))
            start.assert_not_called()

    def test_existing_file_falls_back_to_folder_off_windows(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            target = os.path.join(folder, "剧-1.mp4")
            with open(target, "wb") as handle:
                handle.write(b"x")
            with patch.object(file_ops.sys, "platform", "linux"), \
                    patch.object(file_ops.os, "startfile") as start:
                self.assertTrue(file_ops.reveal_in_explorer(target))
                start.assert_called_once_with(folder)

    @unittest.skipUnless(sys.platform.startswith("win"), "Windows only")
    def test_windows_uses_select_with_specific_file(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            target = os.path.join(folder, "剧-1.mp4")
            with open(target, "wb") as handle:
                handle.write(b"x")
            with patch("ctypes.windll.shell32.ShellExecuteW", return_value=42) as shell:
                self.assertTrue(file_ops.reveal_in_explorer(target))
                self.assertEqual(shell.call_args.args[2], "explorer.exe")
                self.assertEqual(
                    shell.call_args.args[3], f'/select,"{os.path.abspath(target)}"')


if __name__ == "__main__":
    unittest.main()
