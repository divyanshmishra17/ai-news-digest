import unittest
from unittest import mock

from digest import llm


class GithubModelsTest(unittest.TestCase):
    def test_request_shape_and_parse(self):
        captured = {}

        def fake_post(url, payload, headers=None, **kw):
            captured.update(url=url, payload=payload, headers=headers)
            return mock.Mock(json=lambda: {"choices": [{"message": {"content": "SUMMARY: ok"},
                                                        "finish_reason": "stop"}]})

        env = {"LLM_PROVIDER": "github", "GITHUB_MODELS_TOKEN": "t"}
        with mock.patch.dict("os.environ", env, clear=False), \
             mock.patch.object(llm.net, "post_json", side_effect=fake_post):
            self.assertEqual(llm.call_llm("hi"), "SUMMARY: ok")
        self.assertIn("models.github.ai", captured["url"])
        self.assertEqual(captured["headers"]["Authorization"], "Bearer t")
        self.assertLessEqual(captured["payload"]["max_tokens"], 4000)

    def test_missing_token_is_clear(self):
        with mock.patch.dict("os.environ", {"LLM_PROVIDER": "github", "GITHUB_MODELS_TOKEN": ""}):
            with self.assertRaisesRegex(llm.LLMError, "GITHUB_MODELS_TOKEN"):
                llm.call_llm("hi")


class GeminiRetiredModelTest(unittest.TestCase):
    def test_follows_suggested_replacement(self):
        calls = []

        def fake_post(url, payload, **kw):
            calls.append(url)
            if "old-model" in url:
                raise llm.net.HttpError(404, '{"message": "no longer available. Please update your code '
                                             'to use models/new-model-lite for the latest"}', url)
            return mock.Mock(json=lambda: {"candidates": [{"content": {"parts": [{"text": "SUMMARY: ok"}]},
                                                           "finishReason": "STOP"}]})

        env = {"LLM_PROVIDER": "gemini", "LLM_MODEL": "old-model", "GEMINI_API_KEY": "k"}
        with mock.patch.dict("os.environ", env), mock.patch.object(llm.net, "post_json", side_effect=fake_post):
            self.assertEqual(llm.call_llm("hi"), "SUMMARY: ok")
        self.assertIn("new-model-lite", calls[-1])

    def test_model_list_falls_back_on_quota(self):
        calls = []

        def fake_post(url, payload, **kw):
            calls.append(url)
            if "big-model" in url:
                raise llm.net.HttpError(429, '{"message": "quota exhausted"}', url)
            return mock.Mock(json=lambda: {"candidates": [{"content": {"parts": [{"text": "ok"}]}}]})

        env = {"LLM_PROVIDER": "gemini", "LLM_MODEL": "big-model, small-model", "GEMINI_API_KEY": "k"}
        with mock.patch.dict("os.environ", env), mock.patch.object(llm.net, "post_json", side_effect=fake_post):
            self.assertEqual(llm.call_llm("hi"), "ok")
        self.assertEqual(len(calls), 2)
        self.assertIn("small-model", calls[1])

    def test_auth_error_is_not_retried_on_other_models(self):
        def fake_post(url, payload, **kw):
            raise llm.net.HttpError(403, "bad key", url)
        env = {"LLM_PROVIDER": "gemini", "LLM_MODEL": "a,b", "GEMINI_API_KEY": "k"}
        with mock.patch.dict("os.environ", env), mock.patch.object(llm.net, "post_json", side_effect=fake_post):
            with self.assertRaises(llm.LLMError):
                llm.call_llm("hi")


if __name__ == "__main__":
    unittest.main()
