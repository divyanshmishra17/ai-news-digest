import unittest

from digest.filters import order_cluster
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


if __name__ == "__main__":
    unittest.main()
