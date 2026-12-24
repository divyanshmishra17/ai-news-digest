import unittest

from datetime import date

from digest.filters import order_cluster, url_is_stale
from digest.normalize import Item


def mk(source, resolved=True):
    return Item(title="t", url="u", google_url="", guid=source, source=source, domain="",
                published=None, region="secondary", query_name="", resolved=resolved)


class OrderClusterTest(unittest.TestCase):
    def test_preferred_then_resolved_then_llm_order(self):
        items = [mk("TOKENPOST"), mk("BeInCrypto", resolved=False), mk("Reuters"), mk("GuruFocus")]
        out = order_cluster([0, 1, 2, 3], items, ["Hindustan Times", "Reuters"])
        self.assertEqual([items[i].source for i in out], ["Reuters", "TOKENPOST", "GuruFocus", "BeInCrypto"])

    def test_no_preferences_keeps_llm_order(self):
        items = [mk("A"), mk("B")]
        self.assertEqual(order_cluster([1, 0], items, []), [1, 0])

    def test_resolved_preferred_beats_unresolved_preferred(self):
        items = [mk("Indian Express", resolved=False), mk("Reuters"), mk("TOKENPOST")]
        out = order_cluster([0, 1, 2], items, ["Indian Express", "Reuters"])
        self.assertEqual(items[out[0]].source, "Reuters")


class StaleUrlTest(unittest.TestCase):
    def test_dates(self):
        today = date(2026, 12, 23)
        self.assertTrue(url_is_stale("https://apacnewsnetwork.com/2026/02/niti-aayog-x/", today, 45))
        self.assertFalse(url_is_stale("https://thenationalnews.com/business/2026/12/23/x/", today, 45))
        self.assertFalse(url_is_stale("https://x.com/2026/11/x", today, 45))
        self.assertFalse(url_is_stale("https://livemint.com/news/x-11797949334085.html", today, 45))


if __name__ == "__main__":
    unittest.main()
