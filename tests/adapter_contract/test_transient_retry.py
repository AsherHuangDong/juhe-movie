"""瞬时网络故障不该让整部剧判死：荔枝接口的重试要真的重试。"""

from __future__ import annotations

import os
import sys
import unittest
from unittest import mock

import requests

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from juhe.domain import Source  # noqa: E402
from juhe.sites.modules import litchi  # noqa: E402
from juhe.sites.modules.litchi import LitchiAdapter  # noqa: E402


class _Resp:
    status_code = 200
    text = '{"success": true, "data": [{"epNo": 1}]}'

    def json(self):
        return {"success": True, "data": [{"epNo": 1}]}


class TransientRetryTest(unittest.TestCase):
    def setUp(self) -> None:
        self.a = LitchiAdapter(Source("lizhidj-com", "荔枝短剧", "https://lizhidj.com", "litchi"))

    def test_retries_after_ssl_eof(self) -> None:
        boom = requests.exceptions.SSLError("SSL: UNEXPECTED_EOF_WHILE_READING")
        with mock.patch.object(litchi.requests, "get", side_effect=[boom, boom, _Resp()]) as m, \
                mock.patch.object(litchi.time, "sleep", return_value=None):
            data = self.a._api("/drama/146/episodes")
        self.assertEqual(data, [{"epNo": 1}])
        self.assertEqual(m.call_count, 3, "SSL 断了两次，第三次该成功")

    def test_gives_up_after_three_attempts_with_clear_message(self) -> None:
        boom = requests.exceptions.ConnectionError("连接被重置")
        with mock.patch.object(litchi.requests, "get", side_effect=[boom, boom, boom]) as m, \
                mock.patch.object(litchi.time, "sleep", return_value=None):
            with self.assertRaises(RuntimeError) as ctx:
                self.a._api("/drama/146/episodes")
        self.assertEqual(m.call_count, 3)
        self.assertIn("已试 3 次", str(ctx.exception))
        self.assertIn("ConnectionError", str(ctx.exception))

    def test_5xx_is_retried_then_surfaces(self) -> None:
        bad = _Resp()
        bad.status_code = 502
        good = _Resp()
        with mock.patch.object(litchi.requests, "get", side_effect=[bad, good]) as m, \
                mock.patch.object(litchi.time, "sleep", return_value=None):
            data = self.a._api("/drama/146/episodes")
        self.assertEqual(data, [{"epNo": 1}])
        self.assertEqual(m.call_count, 2, "5xx 应该再试一次")

    def test_4xx_is_not_retried(self) -> None:
        bad = _Resp()
        bad.status_code = 404
        bad.text = "not found"
        with mock.patch.object(litchi.requests, "get", side_effect=[bad]) as m:
            with self.assertRaises(RuntimeError):
                self.a._api("/drama/999/episodes")
        self.assertEqual(m.call_count, 1, "404 是确定性失败，不该重试")


if __name__ == "__main__":
    unittest.main()
