import unittest

from digest.parser import ParseError, parse_curation

CLEAN = """SUMMARY: Regulators moved on labelling. Big compute deals too.
ACT: 2 | Comply within 10 days.
INDIA
2,1,3 | NEW | Government notifies AI labelling rules | Platforms must label synthetic media.
5 | UPDATE P3 | Data centre deal finalised | Confirms last week's report.
GLOBAL
7,8 | NEW | EU proposes AI Act delay | Gives firms more time on high-risk duties.
MORE
9 | NEW | OpenAI ships new model
END
ignored | after | end
"""

MESSY = """```
**SUMMARY:** A busy day.
## INDIA:
- 1, 2 | new | Rules notified | Why it matters here
* 2 | NEW | Duplicate idx should be ignored | x
3 | Headline with no status | why text
99 | NEW | out of range idx | dropped
Some stray prose the model added.
**GLOBAL**
1. 4 | UPDATE: P2 | EU delay | Why
MORE:
5 | Missing status in more
```"""


class ParserTest(unittest.TestCase):
    def test_clean(self):
        c = parse_curation(CLEAN, 10, "INDIA", "GLOBAL")
        self.assertTrue(c.summary.startswith("Regulators"))
        self.assertEqual(len(c.stories), 4)
        first = c.stories[0]
        self.assertEqual(first.idxs, [1, 0, 2])          # 0-based, representative first
        self.assertEqual(first.section, "primary")
        self.assertEqual(c.stories[1].status, "UPDATE")
        self.assertEqual(c.stories[1].prior_ref, "P3")
        self.assertEqual(c.stories[2].section, "secondary")
        self.assertEqual(c.stories[3].section, "more")
        self.assertEqual(c.stories[3].why, "")
        self.assertEqual(c.acts, [(1, "Comply within 10 days.")])

    def test_messy(self):
        c = parse_curation(MESSY, 10, "INDIA", "GLOBAL")
        self.assertEqual(c.summary, "A busy day.")
        heads = [s.headline for s in c.stories]
        self.assertEqual(heads, ["Rules notified", "Headline with no status", "EU delay",
                                 "Missing status in more"])
        self.assertEqual(c.stories[0].status, "NEW")
        self.assertEqual(c.stories[2].prior_ref, "P2")
        self.assertEqual(c.stories[2].section, "secondary")

    def test_act_must_point_to_kept_story(self):
        c = parse_curation("ACT: 9 | x\nINDIA\n1 | NEW | h | w", 10, "INDIA", "GLOBAL")
        self.assertEqual(c.acts, [])

    def test_garbage_raises(self):
        with self.assertRaises(ParseError):
            parse_curation('{"stories": [{"idx": 1}]}', 10, "INDIA", "GLOBAL")

    def test_custom_region_keys(self):
        c = parse_curation("UK\n1 | NEW | h | w\nWORLD\n2 | NEW | h2 | w2", 5, "UK", "WORLD")
        self.assertEqual([s.section for s in c.stories], ["primary", "secondary"])


if __name__ == "__main__":
    unittest.main()
