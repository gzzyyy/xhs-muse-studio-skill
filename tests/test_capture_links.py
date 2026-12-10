from pathlib import Path
import sys
import unittest

SCRIPTS = Path(__file__).resolve().parents[1] / "xhs-muse-studio" / "scripts"
sys.path.insert(0, str(SCRIPTS))

from link_capture import parse_share, parse_shares, platform_session, validate_navigation


class TestShareLinks(unittest.TestCase):
    def test_accepts_copied_share_message(self):
        platform, url = parse_share("小红书分享：周末随手拍 https://xhslink.com/a/abc123。复制打开")
        self.assertEqual((platform, url), ("xiaohongshu", "https://xhslink.com/a/abc123"))

    def test_accepts_mobile_taobao_share(self):
        self.assertEqual(
            parse_share("【淘宝】https://e.tb.cn/h.demo CZ0001"),
            ("taobao", "https://e.tb.cn/h.demo"),
        )

    def test_accepts_product_id_and_keeps_useful_query(self):
        platform, url = parse_share("https://item.taobao.com/item.htm?id=123456")
        self.assertEqual(platform, "taobao")
        self.assertTrue(url.endswith("?id=123456"))

    def test_accepts_and_deduplicates_the_five_share_formats(self):
        text = r"""
        [https://www.xiaohongshu.com/explore/123456789012345678901234?xsec_token=demo&xsec_source=pc_feed](https://www.xiaohongshu.com/explore/123456789012345678901234?xsec_token=demo\&xsec_source=pc_feed)
        https://item.taobao.com/item.htm?id=123456\&skuId=987\&utparam=%7B%22userId%22%3A1%7D\&spm=demo
        笔记 https://xhslink.com/o/noteDemo 【小红书】
        商品 https://xhslink.com/m/itemDemo 点击链接
        【淘宝】https://e.tb.cn/h.demo?tk=demo&tracking=unused 「商品」
        """
        self.assertEqual(parse_shares(text), [
            ("xiaohongshu", "https://www.xiaohongshu.com/explore/123456789012345678901234?xsec_token=demo&xsec_source=pc_feed"),
            ("taobao", "https://item.taobao.com/item.htm?id=123456&skuId=987"),
            ("xiaohongshu", "https://xhslink.com/o/noteDemo"),
            ("xiaohongshu", "https://xhslink.com/m/itemDemo"),
            ("taobao", "https://e.tb.cn/h.demo?tk=demo"),
        ])

    def test_rejects_spoof_and_cross_platform_redirect(self):
        for bad in ("https://taobao.com.invalid/item.htm?id=1", "https://item.taobao.com@127.0.0.1/", "https://www.xiaohongshu.com:8443/explore/test"):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                parse_share(bad)
        with self.assertRaises(ValueError):
            validate_navigation("https://xhslink.com/a/abc", "taobao")

    def test_requires_one_target_when_two_are_present(self):
        with self.assertRaises(ValueError):
            parse_share("https://xhslink.com/a/aaa https://e.tb.cn/h.bbb")

    def test_local_session_only_loads_state_for_the_selected_platform(self):
        public_note = {"origin": "https://www.xiaohongshu.com", "localStorage": []}
        shopping = {"domain": ".taobao.com", "name": "fixture", "value": "demo"}
        spoofed = {"domain": "xiaohongshu.com.example.org", "name": "fixture", "value": "demo"}
        state = {"cookies": [shopping, spoofed], "origins": [public_note]}
        self.assertEqual(platform_session(state, "taobao"), {"cookies": [shopping], "origins": []})
        self.assertEqual(platform_session(state, "xiaohongshu"), {"cookies": [], "origins": [public_note]})


if __name__ == "__main__":
    unittest.main()
