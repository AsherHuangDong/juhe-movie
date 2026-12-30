"""注册表契约：每个已注册片源都要能被发现、能报出完整能力清单、能按域名路由。"""

from __future__ import annotations

import os
import sys
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from juhe.domain import Source  # noqa: E402
from juhe.sites import base as sites_base  # noqa: E402
from juhe.sites import adapter_for, describe_registry, kind_for_url, known_kinds, load_errors, load_all  # noqa: E402

CONTRACT_KEYS = {
    "id": str, "name": str, "kind": str, "base": str, "domains": list,
    "discover": bool, "search": bool, "detail": bool, "resolve": bool,
    "paging": bool, "session_required": bool, "session_hint": str,
}


class RegistryContractTest(unittest.TestCase):
    def setUp(self) -> None:
        load_all()
        self.kinds = known_kinds()

    def test_all_modules_import(self) -> None:
        errors = load_errors()
        if errors:
            # 本机缺可选第三方库时（例如没装 pycryptodome，Crypto 导不进来），
            # 不把「环境缺库」当成「适配器写坏了」：只允许这类 ImportError，其余一律算失败。
            missing_dep = {k: v for k, v in errors.items()
                           if "ModuleNotFoundError" in v or "ImportError" in v}
            try:
                import Crypto  # noqa: F401
                has_crypto = True
            except Exception:  # noqa: BLE001
                has_crypto = False
            if not has_crypto and set(missing_dep) == set(errors):
                self.skipTest(f"本机缺可选依赖，跳过导入检查：{errors}")
        self.assertEqual(errors, {}, f"有适配器模块导入失败：{errors}")

    def test_every_kind_routes_back_to_itself(self) -> None:
        self.assertTrue(self.kinds, "一个适配器都没注册上")
        for kind in self.kinds:
            cls = sites_base.KINDS[kind]
            source = Source(kind, kind, f"https://{'/'.join(cls.domains) if cls.domains else 'example.com'}",
                            kind)
            adapter = adapter_for(source)
            self.assertIsInstance(adapter, cls, f"{kind} 没路由到自己的适配器")
            self.assertEqual(adapter.kind, cls.kind, f"{kind} 的 kind 对不上")

    def test_domain_routing(self) -> None:
        for host, cls in sites_base.DOMAINS.items():
            self.assertEqual(kind_for_url(f"https://{host}"), cls.kind, f"{host} 没路由到 {cls.kind}")
            self.assertEqual(kind_for_url(f"https://m.{host}"), cls.kind, f"子域名 {host} 没路由上")

    def test_contract_is_complete(self) -> None:
        for kind in self.kinds:
            cls = sites_base.KINDS[kind]
            adapter = cls(Source(kind, kind, "https://example.com", kind))
            contract = adapter.contract()
            for key, typ in CONTRACT_KEYS.items():
                self.assertIn(key, contract, f"{kind} 的契约缺 {key}")
                self.assertIsInstance(contract[key], typ, f"{kind}.{key} 类型不对")
            self.assertEqual(contract["kind"], cls.kind)
            self.assertEqual(contract["id"], kind)

    def test_probe_keyword_is_usable(self) -> None:
        for kind in self.kinds:
            cls = sites_base.KINDS[kind]
            adapter = cls(Source(kind, kind, "https://example.com", kind))
            for title in ("示例剧名很长很长很长", "", "剧"):
                kw = adapter.probe_keyword(title)
                self.assertIsInstance(kw, str)
                self.assertTrue(kw.strip(), f"{kind} 对标题 {title!r} 给出的探针是空的")
                self.assertLessEqual(len(kw), 12, f"{kind} 的探针太长：{kw}")

    def test_capability_flags_match_implementation(self) -> None:
        """声明不支持的能力，必须是真的不出网：要么基类直接拒绝，要么返回空页。"""
        from juhe.domain import CatalogPage

        for kind in self.kinds:
            cls = sites_base.KINDS[kind]
            adapter = cls(Source(kind, kind, "https://example.com", kind))
            if not adapter.supports_search:
                try:
                    page = adapter.search("示例")
                except NotImplementedError:
                    page = None
                if page is not None:
                    self.assertIsInstance(page, CatalogPage, f"{kind} 的搜索返回值类型不对")
                    self.assertEqual(page.total, 0, f"{kind} 声明不搜索却返回了 {page.total} 条")
            if not adapter.supports_discover:
                try:
                    page = adapter.discover()
                except NotImplementedError:
                    page = None
                if page is not None:
                    self.assertIsInstance(page, CatalogPage, f"{kind} 的发现返回值类型不对")
                    self.assertEqual(page.total, 0, f"{kind} 声明不发现却返回了 {page.total} 条")
            self.assertIsNot(type(adapter).detail, sites_base.Adapter.detail, f"{kind} 没实现详情")
            self.assertIsNot(type(adapter).resolve, sites_base.Adapter.resolve, f"{kind} 没实现播放解析")

    def test_describe_registry_covers_all_kinds(self) -> None:
        rows = describe_registry()
        kinds = {row.get("kind") for row in rows}
        for kind in self.kinds:
            self.assertIn(kind, kinds, f"片源页的能力清单里没有 {kind}")


if __name__ == "__main__":
    unittest.main()
