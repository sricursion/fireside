"""End-to-end tests of the Lambda with AWS replaced by in-memory fakes.

Run:  .venv\\Scripts\\python.exe -m unittest discover -s tests -v
"""
import base64
import io
import json
import os
import sys
import unittest
from decimal import Decimal
from unittest import mock

os.environ.update(BUCKET="b", TABLE="t", AWS_DEFAULT_REGION="ap-south-1", BUDGET_USD="0.05")
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))
import app  # noqa: E402


class FakeTable:
    def __init__(self):
        self.items = {}

    class meta:  # mimic table.meta.client.exceptions.ConditionalCheckFailedException
        class client:
            class exceptions:
                class ConditionalCheckFailedException(Exception):
                    pass

    def put_item(self, Item):
        self.items[(Item["sid"], Item["tid"])] = dict(Item)

    def update_item(self, Key, UpdateExpression, ConditionExpression, ExpressionAttributeValues):
        k = (Key["sid"], Key["tid"])
        cur = self.items.get(k, {}).get("usd")
        if cur is not None and cur >= ExpressionAttributeValues[":cap"]:
            raise self.meta.client.exceptions.ConditionalCheckFailedException()
        self.items.setdefault(k, dict(Key))["usd"] = (cur or Decimal(0)) + ExpressionAttributeValues[":x"]

    def query(self, KeyConditionExpression, Select=None):
        # Our only queries: sid == X, optionally tid begins_with "card#"
        expr = KeyConditionExpression.get_expression()
        if expr["operator"] == "AND":
            sid = expr["values"][0].get_expression()["values"][1]
            prefix = expr["values"][1].get_expression()["values"][1]
        else:
            sid, prefix = expr["values"][1], ""
        rows = [v for (s, t), v in sorted(self.items.items()) if s == sid and t.startswith(prefix)]
        return {"Count": len(rows)} if Select == "COUNT" else {"Items": rows}


def event(method, path, body=None, qs=None):
    return {"requestContext": {"http": {"method": method}}, "rawPath": path,
            "body": json.dumps(body) if body is not None else None, "queryStringParameters": qs}


def pcm(seconds):
    return base64.b64encode(b"\x01\x00" * 16000 * seconds).decode()


class FiresideTest(unittest.TestCase):
    def setUp(self):
        app._bedrock_blocked = False
        self.table = FakeTable()
        self.s3 = mock.Mock()
        self.s3.generate_presigned_url.side_effect = lambda op, Params, ExpiresIn: f"https://s3/{Params['Key']}"
        self.polly = mock.Mock()
        self.polly.synthesize_speech.return_value = {"AudioStream": io.BytesIO(b"mp3")}
        self.translate = mock.Mock()
        self.translate.translate_text.side_effect = lambda Text, SourceLanguageCode, TargetLanguageCode, **kw: {
            "TranslatedText": f"[{TargetLanguageCode}] {Text}"}
        self.bedrock = mock.Mock()
        def converse(**kw):  # titles get a title; translations get a recognisable translation
            sys_text = kw["system"][0]["text"]
            out = ("Kolam at dawn." if "title" in sys_text else
                   "LLM: " + kw["messages"][0]["content"][0]["text"] + " (told to the whole family, gathered round)")
            return {"output": {"message": {"content": [{"text": out}]}}}
        self.bedrock.converse.side_effect = converse
        patches = [
            mock.patch.object(app, "table", self.table), mock.patch.object(app, "s3", self.s3),
            mock.patch.object(app, "polly", self.polly), mock.patch.object(app, "translate", self.translate),
            mock.patch.object(app, "bedrock", self.bedrock), mock.patch.object(app, "BUDGET_USD", 0.05),
            mock.patch.object(app, "stream_to_text", return_value="பொங்கல் அன்று காலையில் கோலம் போடுவோம், எல்லோரும் சேர்ந்து"),
            mock.patch.object(app, "openai_key", return_value=""),
        ]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)

    def call(self, *a, **k):
        r = app.handler(event(*a, **k), None)
        return r["statusCode"], json.loads(r["body"]) if r["headers"]["content-type"].startswith("application/json") else r["body"]

    def test_page_served(self):
        code, body = self.call("GET", "/")
        self.assertEqual(code, 200)
        self.assertIn("<title>Fireside</title>", body)

    def test_elder_turn_end_to_end(self):
        code, t = self.call("POST", "/api/turn", {"sid": "g1", "src": "ta", "dst": "en", "speaker": "elder:Paati", "audio": pcm(3)})
        self.assertEqual(code, 200, t)
        self.assertTrue(t["said"].startswith("LLM: "))                # Tamil goes through the language model
        self.assertEqual(t["title"], "Kolam at dawn")            # Bedrock title, trailing full stop removed
        self.assertTrue(t["original_audio"].endswith("-said.wav"))  # her voice kept as WAV
        self.assertTrue(t["translated_audio"].endswith(".mp3"))     # English spoken by Polly
        wav = self.s3.put_object.call_args_list[0].kwargs["Body"]
        self.assertEqual(wav[:4], b"RIFF")
        ssml = self.polly.synthesize_speech.call_args.kwargs["Text"]
        self.assertIn('rate="100%"', ssml)                        # normal speed for the grandchild

    def test_question_card_is_spoken_slowly_to_elder_in_hindi(self):
        code, t = self.call("POST", "/api/say", {"sid": "g1", "src": "en", "dst": "hi", "speaker": "young:Me", "text": "What did you cook?"})
        self.assertEqual(code, 200, t)
        kw = self.polly.synthesize_speech.call_args.kwargs
        self.assertEqual(kw["LanguageCode"], "hi-IN")
        self.assertIn('rate="88%"', kw["Text"])
        self.assertEqual(t["title"], "")                          # questions get no story title

    def test_tamil_without_openai_key_is_text_only(self):
        code, t = self.call("POST", "/api/say", {"sid": "g1", "src": "en", "dst": "ta", "speaker": "young:Me", "text": "Hello Paati"})
        self.assertEqual(code, 200)
        self.assertIsNone(t["translated_audio"])

    def test_ssml_is_escaped(self):
        self.call("POST", "/api/say", {"sid": "g1", "src": "en", "dst": "hi", "speaker": "young:Me", "text": "Salt & <spice>"})
        self.assertIn("&amp; &lt;spice&gt;", self.polly.synthesize_speech.call_args.kwargs["Text"])

    def test_storybook_and_family_questions(self):
        self.call("POST", "/api/question", {"sid": "g1", "text": "What was your first Pongal in Chennai like?", "from": "Arjun"})
        self.call("POST", "/api/turn", {"sid": "g1", "src": "ta", "dst": "en", "speaker": "elder:Paati", "audio": pcm(2)})
        code, s = self.call("GET", "/api/session", qs={"sid": "g1"})
        self.assertEqual(code, 200)
        self.assertEqual(s["cards"], [{"text": "What was your first Pongal in Chennai like?", "from": "Arjun"}])
        self.assertEqual(len(s["turns"]), 1)                      # cards are not mixed into the turns

    def test_rejects_bad_input(self):
        for body, msg in [({"sid": "g1", "src": "ta", "dst": "ta", "audio": pcm(2)}, "different"),
                          ({"sid": "g1", "src": "ta", "dst": "en", "audio": ""}, "too short"),
                          ({"sid": "", "src": "ta", "dst": "en", "audio": pcm(2)}, "gathering")]:
            code, r = self.call("POST", "/api/turn", body)
            self.assertEqual(code, 400)
            self.assertIn(msg, r["error"])
        code, r = self.call("POST", "/api/question", {"sid": "g1", "text": "hi"})
        self.assertEqual(code, 400)

    def test_budget_cap_refuses_new_turns(self):
        codes = [self.call("POST", "/api/turn", {"sid": "g1", "src": "ta", "dst": "en", "speaker": "elder:P", "audio": pcm(20)})[0]
                 for _ in range(10)]
        self.assertIn(400, codes)                                 # $0.05 cap reached within 10 x 20 s turns
        code, r = self.call("POST", "/api/turn", {"sid": "g1", "src": "ta", "dst": "en", "audio": pcm(20)})
        self.assertIn("budget", r["error"])

    def test_tamil_uses_custom_terminology(self):
        app._terms_ready.clear()
        self.call("POST", "/api/turn", {"sid": "g3", "src": "ta", "dst": "en", "audio": pcm(2)})
        self.bedrock.converse.side_effect = RuntimeError("Operation not allowed")  # no LLM: Amazon Translate fallback
        self.call("POST", "/api/turn", {"sid": "g3", "src": "ta", "dst": "en", "audio": pcm(2)})
        self.assertEqual(self.translate.translate_text.call_args.kwargs.get("TerminologyNames"), ["fireside-ta"])
        csv = self.translate.import_terminology.call_args.kwargs["TerminologyData"]["File"].decode()
        self.assertIn("கோலம்,kolam", csv)
        self.call("POST", "/api/say", {"sid": "g3", "src": "en", "dst": "ta", "speaker": "young:Me", "text": "What did you cook?"})
        self.assertNotIn("TerminologyNames", self.translate.translate_text.call_args.kwargs)

    def test_title_falls_back_when_bedrock_blocked(self):
        self.bedrock.converse.side_effect = RuntimeError("Operation not allowed")
        code, t = self.call("POST", "/api/turn", {"sid": "g4", "src": "ta", "dst": "en", "speaker": "elder:P", "audio": pcm(2)})
        self.assertEqual(code, 200)
        self.assertEqual(t["title"], "")  # no OpenAI key in tests: story kept, just no heading

    def test_streaming_failure_falls_back_to_batch(self):
        with mock.patch.object(app, "stream_to_text", side_effect=RuntimeError("no stream")), \
             mock.patch.object(app, "speech_to_text", return_value="batch words here for the story") as batch:
            code, t = self.call("POST", "/api/turn", {"sid": "g2", "src": "ta", "dst": "en", "audio": pcm(2)})
        self.assertEqual(code, 200, t)
        batch.assert_called_once()
        self.assertIn("batch words", t["said"])

    def test_every_direction_uses_the_language_model(self):
        code, t = self.call("POST", "/api/turn", {"sid": "g5", "src": "hi", "dst": "en", "audio": pcm(2)})
        self.assertTrue(t["said"].startswith("LLM: "))
        code, t = self.call("POST", "/api/say", {"sid": "g5", "src": "en", "dst": "ta", "speaker": "young:Me", "text": "Hello Paati"})
        self.assertTrue(t["said"].startswith("LLM: "))

    def test_stray_indic_letters_removed_from_english(self):
        self.bedrock.converse.side_effect = lambda **kw: {"output": {"message": {"content": [{"text": "Ammா drew a kolam"}]}}}
        code, t = self.call("POST", "/api/turn", {"sid": "g7", "src": "ta", "dst": "en", "audio": pcm(2)})
        self.assertEqual(t["said"], "Amm drew a kolam")

    def test_translation_never_fails_without_a_model(self):
        self.bedrock.converse.side_effect = RuntimeError("Operation not allowed")
        code, t = self.call("POST", "/api/say", {"sid": "g6", "src": "en", "dst": "hi", "speaker": "young:Me", "text": "Hello Nani"})
        self.assertEqual(code, 200)
        self.assertTrue(t["said"].startswith("[hi] "))           # Amazon Translate fallback


if __name__ == "__main__":
    unittest.main()
