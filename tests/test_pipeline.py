"""End-to-end run on synthetic Google News RSS with a fake LLM and fake Slack.
Day 1 posts a digest; day 2 must skip seen items and label a follow-up as UPDATE."""
import json
import re
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from email.utils import format_datetime
from pathlib import Path
from unittest import mock
from xml.sax.saxutils import escape

import run_digest
from digest import slack

ROOT = Path(__file__).resolve().parent.parent


def rss(items):
    now = datetime.now(timezone.utc)
    out = []
    for n, (title, source, domain) in enumerate(items):
        out.append(
            f"<item><title>{escape(title)} - {escape(source)}</title>"
            f"<link>https://news.google.com/rss/articles/CBMi{abs(hash(title))}?oc=5</link>"
            f'<guid isPermaLink="false">CBMi{abs(hash(title))}</guid>'
            f"<pubDate>{format_datetime(now - timedelta(hours=n + 1))}</pubDate>"
            f'<source url="https://{domain}">{escape(source)}</source></item>')
    return f'<?xml version="1.0" encoding="UTF-8"?><rss version="2.0"><channel>{"".join(out)}</channel></rss>'


DAY1_PRIMARY = [
    ("MeitY notifies IT Rules amendments mandating labels on AI-generated content", "The Hindu", "thehindu.com"),
    ("Govt notifies synthetic media labelling rules; platforms get 10 days to comply", "Mint", "livemint.com"),
    ("Centre&#39;s new deepfake rules: what platforms must do now", "The Indian Express", "indianexpress.com"),
    ("IndiaAI Mission adds 3,000 GPUs to common compute portal", "ETGovernment", "government.economictimes.indiatimes.com"),
    ("IndiaAI Mission adds 3,000 GPUs to common compute portal", "ETGovernment", "government.economictimes.indiatimes.com"),
    ("Delhi High Court reserves order on jurisdiction in ANI v OpenAI copyright case", "LiveLaw", "livelaw.in"),
    ("Sarvam AI raises $50 million to build Indic large language models", "Inc42", "inc42.com"),
    ("AI Market Size to Reach USD 2,400 Billion by 2032, at 30% CAGR", "openPR", "openpr.com"),
    ("Infosys launches agentic AI platform for banks", "PR Newswire", "prnewswire.com"),
    ("Rosen Law Firm Encourages AI Stock Investors with Losses to Secure Counsel", "Business Wire", "businesswire.com"),
    ("India beat South Africa by 6 wickets in second ODI at Raipur", "NDTV Sports", "sports.ndtv.com"),
]
DAY1_SECONDARY = [
    ("EU Commission proposes delay to AI Act high-risk obligations", "Reuters", "reuters.com"),
    ("Brussels moves to push back AI Act deadlines for high-risk systems", "Financial Times", "ft.com"),
    ("OpenAI releases new reasoning model for enterprise customers", "The Verge", "theverge.com"),
    ("SHAREHOLDER ALERT: class action filed against AI chipmaker", "GlobeNewswire", "globenewswire.com"),
    ("Best AI stocks to buy in December", "Motley Fool", "fool.com"),
]
DAY2_PRIMARY = DAY1_PRIMARY + [
    ("MeitY issues FAQs clarifying scope of AI content labelling rules", "MediaNama", "medianama.com"),
]


def fake_llm_day1(prompt: str) -> str:
    idx = _index(prompt)
    return f"""SUMMARY: India notified AI labelling rules and expanded public compute. The EU signalled delays to the AI Act.
ACT: {idx('Govt notifies synthetic')} | Platforms have 10 days to implement labelling.
INDIA
{idx('Govt notifies synthetic')},{idx('MeitY notifies IT Rules')},{idx("Centre's new deepfake")} | NEW | Government notifies AI content labelling rules | Creates labelling duties for intermediaries hosting synthetic media.
{idx('Delhi High Court')} | NEW | Delhi HC reserves order on jurisdiction in ANI v OpenAI | Jurisdiction ruling will shape where AI copyright claims can be brought in India.
GLOBAL
{idx('EU Commission proposes')},{idx('Brussels moves')} | NEW | EU proposes delaying AI Act high-risk duties | Indian exporters to the EU get more time on conformity work.
MORE
{idx('IndiaAI Mission adds')} | NEW | IndiaAI adds 3,000 GPUs to compute portal
{idx('Sarvam AI raises')} | NEW | Sarvam AI raises $50m for Indic LLMs
{idx('OpenAI releases')} | NEW | OpenAI releases enterprise reasoning model
END"""


def fake_llm_day2(prompt: str) -> str:
    idx = _index(prompt)
    prior = re.search(r"^(P\d+) \| [\d-]+ \| Government notifies AI content labelling", prompt, re.M).group(1)
    return f"""SUMMARY: MeitY clarified the labelling rules.
INDIA
{idx('MeitY issues FAQs')} | UPDATE {prior} | MeitY issues FAQs on AI labelling rules | Narrows which platforms are covered.
END"""


def _index(prompt):
    lines = prompt.split("CANDIDATE ITEMS\n", 1)[1].split("\n\nEARLIER STORIES")[0].splitlines()
    table = {line.split(" | ")[4]: int(line.split(" | ")[0]) for line in lines}
    return lambda frag: next(n for t, n in table.items() if t.startswith(frag))


class PipelineTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.cfg = self.tmp / "cfg.toml"
        text = (ROOT / "config/ai.toml").read_text()
        text = text.replace('state_file = "state.json"', f'state_file = "{self.tmp}/state.json"')
        self.cfg.write_text(text)
        self.posted = []

    def run_day(self, primary, secondary, llm):
        fx = self.tmp / "fx"
        fx.mkdir(exist_ok=True)
        (fx / "primary.xml").write_text(rss(primary))
        (fx / "secondary.xml").write_text(rss(secondary))
        with mock.patch.dict("os.environ", {"SLACK_WEBHOOK_URL": "https://hooks.example/x"}), \
             mock.patch.object(run_digest, "call_llm", side_effect=llm), \
             mock.patch.object(slack.net, "post_json", side_effect=self._fake_post):
            return run_digest.main(["--config", str(self.cfg), "--fixtures", str(fx)])

    def _fake_post(self, url, payload, **kw):
        self.posted.append(payload)
        assert len(payload["blocks"]) <= 50
        for b in payload["blocks"]:
            assert len(json.dumps(b.get("text", {}))) < 3100
        return mock.Mock(text="ok", status=200)

    def test_two_days(self):
        self.assertEqual(self.run_day(DAY1_PRIMARY, DAY1_SECONDARY, fake_llm_day1), 0)
        msg = json.dumps(self.posted[-1])
        self.assertIn("Government notifies AI content labelling rules", msg)
        self.assertIn("+2 more outlets", msg)
        self.assertIn("Worth acting on", msg)
        for noise in ("openPR", "Rosen Law", "Infosys launches", "South Africa", "Best AI stocks", "SHAREHOLDER"):
            self.assertNotIn(noise, msg)
        state = json.loads((self.tmp / "state.json").read_text())
        self.assertEqual(len(state["stories"]), 6)

        # Day 2: same feed plus one follow-up. Only the follow-up is new; it becomes an UPDATE.
        self.assertEqual(self.run_day(DAY2_PRIMARY, DAY1_SECONDARY, fake_llm_day2), 0)
        msg = json.dumps(self.posted[-1])
        self.assertIn("Updates to earlier stories", msg)
        self.assertIn("Earlier (", msg)
        self.assertNotIn("Delhi HC", msg)
        state = json.loads((self.tmp / "state.json").read_text())
        upd = state["stories"][-1]
        self.assertEqual(upd["status"], "UPDATE")
        self.assertIsNotNone(upd["prior_id"])

    def test_llm_failure_falls_back(self):
        def boom(prompt):
            raise RuntimeError("quota exceeded")
        self.assertEqual(self.run_day(DAY1_PRIMARY, DAY1_SECONDARY, boom), 0)
        msg = json.dumps(self.posted[-1])
        self.assertIn("AI curation unavailable", msg)
        self.assertIn("MeitY notifies", msg)
        self.assertNotIn("openPR", msg)

    def test_slack_failure_keeps_state_untouched(self):
        with mock.patch.object(slack.net, "post_json", side_effect=RuntimeError("500")):
            fx = self.tmp / "fx"; fx.mkdir()
            (fx / "primary.xml").write_text(rss(DAY1_PRIMARY))
            with mock.patch.dict("os.environ", {"SLACK_WEBHOOK_URL": "https://hooks.example/x"}), \
                 mock.patch.object(run_digest, "call_llm", side_effect=fake_llm_day1):
                with self.assertRaises(RuntimeError):
                    run_digest.main(["--config", str(self.cfg), "--fixtures", str(fx)])
        self.assertFalse((self.tmp / "state.json").exists())

    def test_collect_then_post_from_pool(self):
        fx = self.tmp / "fx"; fx.mkdir()
        (fx / "primary.xml").write_text(rss(DAY1_PRIMARY))
        (fx / "secondary.xml").write_text(rss(DAY1_SECONDARY))
        env = {"SLACK_WEBHOOK_URL": "https://hooks.example/x"}
        with mock.patch.dict("os.environ", env):
            self.assertEqual(run_digest.main(["--config", str(self.cfg), "--fixtures", str(fx), "--collect"]), 0)
        state = json.loads((self.tmp / "state.json").read_text())
        self.assertGreater(len(state["pool"]), 5)
        self.assertEqual(self.posted, [])                     # collect never posts
        # Post time: the fetch returns nothing, but the pool carries the digest.
        empty = self.tmp / "empty"; empty.mkdir()
        (empty / "primary.xml").write_text(rss([]))
        with mock.patch.dict("os.environ", env), \
             mock.patch.object(run_digest, "call_llm", side_effect=fake_llm_day1), \
             mock.patch.object(slack.net, "post_json", side_effect=self._fake_post):
            self.assertEqual(run_digest.main(["--config", str(self.cfg), "--fixtures", str(empty)]), 0)
        self.assertIn("Government notifies AI content labelling rules", json.dumps(self.posted[-1]))
        state = json.loads((self.tmp / "state.json").read_text())
        self.assertEqual(state["pool"], {})

    def test_post_at_validation_and_past_time(self):
        from zoneinfo import ZoneInfo
        with self.assertRaises(ValueError):
            run_digest.wait_until("10am", ZoneInfo("Asia/Kolkata"))
        with mock.patch.object(run_digest.time, "sleep") as sl:
            run_digest.wait_until("00:00", ZoneInfo("Asia/Kolkata"))   # already passed today
            sl.assert_not_called()
            run_digest.wait_until("23:59", ZoneInfo("Asia/Kolkata"))
            self.assertTrue(sl.called)


if __name__ == "__main__":
    unittest.main()
