import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import httpx

from app import providers as P


def provider(handler, key="rahasia"):
    return P.Provider("uji", "http://uji/v1", key, httpx.MockTransport(handler))


def answer(text, model="asli"):
    return httpx.Response(200, json={"model": model, "choices": [{"message": {"content": text}}]})


class ProviderTests(unittest.TestCase):
    def test_list_models(self):
        def handler(req):
            self.assertEqual(str(req.url), "http://uji/v1/models")
            self.assertEqual(req.headers["authorization"], "Bearer rahasia")
            return httpx.Response(200, json={"data": [{"id": "b"}, {"id": "a"}]})

        self.assertEqual(provider(handler).list_models(), ["a", "b"])

    def test_no_key_sends_no_auth_header(self):
        def handler(req):
            self.assertNotIn("authorization", req.headers)
            return httpx.Response(200, json={"data": []})

        self.assertEqual(provider(handler, key="").list_models(), [])

    def test_errors_are_readable_and_hide_key(self):
        for status in (401, 500):
            with self.assertRaises(P.ProviderError) as ctx:
                provider(lambda r: httpx.Response(status, text="bad key rahasia")).list_models()
            self.assertNotIn("rahasia", str(ctx.exception))
        with self.assertRaises(P.ProviderError):
            provider(lambda r: httpx.Response(200, text="<html>")).list_models()

    def test_chat_sends_image(self):
        def handler(req):
            part = json.loads(req.content)["messages"][0]["content"][0]
            self.assertTrue(part["image_url"]["url"].startswith("data:image/png;base64,"))
            return answer("ok")

        self.assertEqual(provider(handler).chat("combo", "hai", [b"png"]).model, "asli")

    def run_vision(self, replies):
        numbers = iter([["11111"], ["1", "2", "3", "4"]])
        texts = iter(replies)
        with patch.object(P, "make_test_image", lambda *a: (b"png", next(numbers))):
            return P.test_vision(provider(lambda r: answer(next(texts))), "m")

    def test_vision_levels(self):
        full = self.run_vision(["11111", "1, 2, 3, 4"])
        self.assertTrue(full["vision"] and full["small_text"])
        partial = self.run_vision(["11111", "1, 2, 3, 9"])
        self.assertTrue(partial["vision"] and not partial["small_text"])
        self.assertFalse(self.run_vision(["NO IMAGE"])["vision"])

    def test_vision_error_is_not_reported_as_blind(self):
        result = P.test_vision(provider(lambda r: httpx.Response(429, text="limit")), "m")
        self.assertIn("429", P.describe(result))

    def test_save_keeps_other_results(self):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "x" / "r.json"
            P.save_result("a", "m1", {"vision": True}, path)
            P.save_result("a", "m2", {"vision": False}, path)
            self.assertEqual(set(json.loads(path.read_text())["a"]), {"m1", "m2"})

    def test_add_switch_remove(self):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "providers.json"
            P.add_provider("a", "http://a/v1", "k1", path)
            P.add_provider("b", "http://b/v1", "", path)
            P.add_provider("a", "http://a2/v1", "k2", path)
            self.assertEqual(len(P.load_providers(path)), 2)
            with self.assertRaises(P.ProviderError):
                P.get_active(path)
            P.set_active("a", "m1", path)
            active, model = P.get_active(path)
            self.assertEqual((active.base_url, active.api_key, model), ("http://a2/v1", "k2", "m1"))
            P.set_active("b", "m2", path)
            self.assertEqual(P.get_active(path)[1], "m2")
            P.remove_provider("b", path)
            with self.assertRaises(P.ProviderError):
                P.get_active(path)

    def test_bad_config_is_readable(self):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "providers.json"
            for bad in ("{", "[]", '{"providers": [{"name": "a"}]}'):
                path.write_text(bad)
                with self.assertRaises(P.ProviderError):
                    P.load_providers(path)


if __name__ == "__main__":
    unittest.main()
