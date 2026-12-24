# Daily news digest → Slack

A free, serverless pipeline that collects the day's news on a topic, has an LLM curate it, and posts a short brief to Slack. It ships configured for **AI news, India first**, for a law, policy and consulting audience. Every topic-specific setting lives in one config file, so a new topic means a new config, not new code.

Runs on GitHub Actions (cron), Python stdlib only (no `pip install`), the Gemini API free tier for the LLM, a Slack Incoming Webhook, and a `state.json` committed back to the repo.

## How it works

```
fetch  ─▶ normalize ─▶ pre-filter ─▶ dedup ─▶ resolve URLs ─▶ LLM curate ─▶ Slack ─▶ save state
Google     titles,      wires, lead-   vs        Google link     cluster,       Block   seen URLs +
News RSS   sources,     gen, obvious   state     → publisher     drop, rank,    Kit     14-day story
(7 queries) dates       off-topic      .json                     why, NEW/UPDATE        memory
```

| Step | File | Notes |
|---|---|---|
| Fetch | `digest/fetch.py` | Provider registry. Add a class to swap RSS for a news API. |
| Normalize | `digest/normalize.py` | HTML entities, " - Source" suffix, region hint, Google link decoding. |
| Pre-filter, dedup | `digest/filters.py` | Deterministic. Driven by `[filters]` in config. |
| Prompt | `digest/prompt.py` | Tune wording here. Topic guidance comes from `[curation]`. |
| Parser | `digest/parser.py` | Lenient line-format parser. Change it only if you change the format. |
| LLM | `digest/llm.py` | `call_llm()` is the only provider-aware code. |
| Slack | `digest/slack.py` | Block Kit sections, size limits, uncurated fallback. |
| State | `digest/state.py` | Seen keys and story memory, pruned to `memory_days`. |
| Orchestration | `run_digest.py` | Logging, fallbacks, exit codes. |

**Failure behaviour.** One failed query: logged as a warning, the run continues. All fetches fail: a failure notice is posted to Slack and the run goes red. LLM error or unparseable output: an uncurated grouped list is posted with a warning banner and the run shows a warning annotation. Slack post fails: the run goes red and `state.json` is not updated, so tomorrow retries the same items. The raw LLM output is in a collapsible group in every run's log, for tuning.

## Setup (about 15 minutes)

### 1. Create the repo
Push this folder to a new GitHub repository. Public repos get unlimited Actions minutes; a private repo uses about 2 minutes a day of the 2,000 free monthly minutes.

### 2. Create the Slack webhook
1. Go to <https://api.slack.com/apps> → **Create New App** → **From scratch**. Name it (e.g. "AI Daily Brief") and pick your workspace.
2. In the app, open **Incoming Webhooks** and switch it on.
3. Click **Add New Webhook to Workspace**, choose the channel (e.g. `#ai-daily`), and **Allow**.
4. Copy the webhook URL (`https://hooks.slack.com/services/...`). Treat it as a password: anyone holding it can post to that channel.

Your workspace may require an admin to approve the app.

### 3. Get a Gemini API key
Create a key at <https://aistudio.google.com/apikey> (no billing needed for the free tier). Some Google Workspace accounts have the Gemini API switched off; a personal Google account works. In AI Studio, check that the model set in the workflow (`LLM_MODEL`, currently `gemini-3.8-flash` with `gemini-3.5-flash-lite` as backup) is still offered; if not, set `LLM_MODEL` in the workflow to a current Flash model.

### 4. Add the two secrets
Repo → **Settings** → **Secrets and variables** → **Actions** → **New repository secret**:

| Name | Value |
|---|---|
| `GEMINI_API_KEY` | your Gemini key |
| `SLACK_WEBHOOK_URL` | the webhook URL |

### 5. Test, then let it run
**Actions** → **AI daily digest** → **Run workflow**. Tick **Dry run** first: the Slack JSON appears in the log and nothing is posted. Then run it without dry run. After that it runs daily on its own.

If the repo's default workflow permissions are read-only, the state commit will fail. Fix: **Settings → Actions → General → Workflow permissions → Read and write**.

## Schedule
Two schedules live in `.github/workflows/ai-digest.yml` (cron is in **UTC**; IST = UTC+5:30):

| Cron | What it does |
|---|---|
| `17 */3 * * *` | **Collect** every 3 hours: fetch, filter, add new items to the pool in `state.json`. No AI call, no Slack post. |
| `50 1 * * *` | **Post**: starts 07:20 IST, curates the pool plus a fresh fetch, then waits and posts at **08:00 IST**. |

GitHub often starts scheduled runs 10 to 30 minutes late, so the post job starts early and holds the message until 08:00. To change the post time, change both the cron (start about 40 minutes before) and `--post-at 08:00` in the "Run digest" step. If you change a cron string, change the matching string in that step too.

**Manual runs:** Actions → AI daily digest → Run workflow. Choose `post` or `collect`, optionally type a time in **Post at** (IST, e.g. `10:00`) to hold the message until then, and tick **Dry run** to preview without posting. Re-running `post` on the same day only posts stories not already sent.

## Switching LLM provider
Set `LLM_PROVIDER` in the workflow and add the matching secret:

| `LLM_PROVIDER` | Secret / env | Notes |
|---|---|---|
| `gemini` (default) | `GEMINI_API_KEY` | Free tier; key from aistudio.google.com. |
| `github` | `GITHUB_MODELS_TOKEN: ${{ secrets.GITHUB_TOKEN }}` and `models: read` permission | GitHub Models, where available. |
| `anthropic` | `ANTHROPIC_API_KEY` | Paid, but one call a day costs very little. |
| `openai_compatible` | `LLM_API_KEY` + `LLM_BASE_URL` env | Groq, OpenRouter, OpenAI and similar. |

To add another provider, add a branch to `call_llm()` in `digest/llm.py`; nothing else changes.

## Cloning for a new topic
1. Copy `config/ai.toml` to e.g. `config/fintech.toml` and edit:
   - `[digest]`: title, topic, audience, focus, and a **new `state_file`** (e.g. `state-fintech.json`) so topics don't share memory.
   - `[regions]`: the primary/secondary split (e.g. India/Global, UK/World). `key` is the one-word section label the LLM writes.
   - `[[fetch.queries]]`: search queries, each tagged `primary` or `secondary`.
   - `[filters]`: blocklists and topic terms.
   - `[curation]`: ranking, dropping and "worth acting on" guidance in plain English.
   - `[slack]`: `webhook_env` (e.g. `SLACK_WEBHOOK_FINTECH`) and section sizes.
2. Copy the workflow to `.github/workflows/fintech-digest.yml`. Change `name`, `concurrency.group`, `DIGEST_CONFIG`, the cron time, and map the new webhook secret to the env name you chose.
3. Create a Slack webhook for the new channel and add it as a secret.

For a different repo per topic, fork this one and edit `config/ai.toml` in place.

## Tuning
- **Noise getting through:** add the source to `source_blocklist` or a regex to `title_blocklist_patterns`. Cheaper and more reliable than prompt changes.
- **Good stories missing:** check the log line `filter N fetched -> ...` to see where items were dropped. Broaden queries or loosen `max_age_hours`.
- **Ranking or tone off:** edit `[curation]` in config first, then `digest/prompt.py`.
- **Test prompt changes offline:**
  ```
  python run_digest.py --dry-run --print-prompt                       # live fetch, see prompt, no post
  python run_digest.py --dry-run --fixtures DIR --llm-response FILE   # fully offline
  python -m unittest discover -s tests -t .
  ```

## Things to know
- **Google link decoding is unofficial.** Google News RSS links don't redirect; the code decodes them through an undocumented Google endpoint. If Google changes it, links fall back to Google News URLs (they still open the article) and the log shows `resolve 0/N`. Dedup still works on Google's item IDs and titles.
- **Inactive repos.** GitHub disables scheduled workflows in public repos after 60 days without repository activity. The daily state commit counts as activity, so this should not trigger while the digest runs.
- **Google News RSS terms.** Google News RSS is offered for personal use. Sending a digest to clients is closer to commercial redistribution. Check Google's current terms yourself before sending it outside the firm. For a client product, move to a licensed news API (one new class in `fetch.py`).
- **LLM data use.** Whichever provider you use, prompts go to that provider under its terms; free tiers may allow use for product improvement. The pipeline only sends public headlines, but never put confidential client matters in the config or prompt. Check the provider's current terms.
- **Output is AI-curated.** The "why it matters" lines are model-written from headlines alone and can be wrong. The Slack footer says so; keep it for any client-facing channel.
