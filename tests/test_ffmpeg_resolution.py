"""FFmpeg 选择顺序：9.1 优先，8.0.1 仅作回退，PATH 最后。"""

import os
import unittest
from unittest import mock

from juhe import downloads


class FFmpegResolutionTest(unittest.TestCase):
    def setUp(self):
        os.environ.pop("JUHE_FFMPEG", None)

    def tearDown(self):
        os.environ.pop("JUHE_FFMPEG", None)

    def test_prefers_91_even_when_path_points_to_801(self):
        def exists(path):
            return path == r"D:\ffmpeg-9.1-full_build\bin\ffmpeg.exe"

        with mock.patch("juhe.downloads.os.path.isfile", side_effect=exists), \
                mock.patch("juhe.downloads.shutil.which",
                           return_value=r"D:\ffmpeg-8.0.1-full_build\bin\ffmpeg.exe"):
            self.assertEqual(downloads.ffmpeg_path(),
                             r"D:\ffmpeg-9.1-full_build\bin\ffmpeg.exe")

    def test_falls_back_to_801_when_91_missing(self):
        def exists(path):
            return path == r"D:\ffmpeg-8.0.1-full_build\bin\ffmpeg.exe"

        with mock.patch("juhe.downloads.os.path.isfile", side_effect=exists), \
                mock.patch("juhe.downloads.shutil.which", return_value=""):
            self.assertEqual(downloads.ffmpeg_path(),
                             r"D:\ffmpeg-8.0.1-full_build\bin\ffmpeg.exe")

    def test_env_override_wins(self):
        custom = r"D:\custom-ff\bin\ffmpeg.exe"
        os.environ["JUHE_FFMPEG"] = custom
        with mock.patch("juhe.downloads.os.path.isfile", side_effect=lambda p: p == custom), \
                mock.patch("juhe.downloads.shutil.which", return_value=""):
            self.assertEqual(downloads.ffmpeg_path(), custom)


if __name__ == "__main__":
    unittest.main()
