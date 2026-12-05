"""Azure Speech on the person's own resource (#53): connecting, the key, the usage limit, pauses and failures. Azure itself is replaced by a recorder; nothing here reaches the internet."""
import http.client
import json
import pathlib
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "dashboard"))
import appapi  # noqa: E402
import azurespeech as az  # noqa: E402
import server  # noqa: E402

KEY_A = "A1b2C3d4E5f6G7h8I9j0K1l2M3n4O5p6"
KEY_B = "Z9y8X7w6V5u4T3s2R1q0P9o8N7m6L5k4"
VOICES = [{"ShortName": n, "Locale": n[:5], "Gender": "Female"} for n in (
    "en-US-JennyNeural", "en-US-EmmaMultilingualNeural", "sq-AL-AnilaNeural", "sq-AL-IlirNeural", "mk-MK-MarijaNeural", "mk-MK-AleksandarNeural", "de-DE-KatjaNeural")]


class Azure:
    """A stand-in for the network: records every request and answers from a script."""

    def __init__(self):
        self.calls = []
        self.answers = {}               # (region, "voices"|"speak") -> list of (status, headers, body) used one by one, the last one repeats
        self.error = None

    def __call__(self, method, url, headers, body=None, timeout=20):
        region = url.split("//")[1].split(".")[0]
        kind = "voices" if url.endswith("/voices/list") else "speak"
        self.calls.append({"method": method, "url": url, "region": region, "kind": kind, "headers": dict(headers), "body": body})
        if self.error:
            raise self.error
        script = self.answers.get((region, kind)) or [(200, {}, json.dumps(VOICES).encode() if kind == "voices" else b"ID3-audio")]
        return script.pop(0) if len(script) > 1 else script[0]

    def spoken(self, region=None):
        return [c for c in self.calls if c["kind"] == "speak" and (region is None or c["region"] == region)]


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.data = pathlib.Path(self.tmp.name)
        old = appapi.APPDATA
        appapi.APPDATA = self.data
        self.addCleanup(setattr, appapi, "APPDATA", old)
        self.net = Azure()
        patcher = patch.object(az, "_http", self.net)
        patcher.start()
        self.addCleanup(patcher.stop)

    def connect(self, name="Personal", region="westeurope", key=KEY_A, limit=None):
        r = az.save(name, region, key, limit)
        self.assertTrue(r["ok"], r)
        return r["id"]


class Connecting(Base):
    def test_a_resource_needs_a_name_a_region_and_a_key_that_looks_like_one(self):
        for args, word in (((" ", "westeurope", KEY_A), "name"), (("P", "west europe!", KEY_A), "region"), (("P", "westeurope", "short"), "key"), (("P", "westeurope", ""), "key"),
                           (("P", "westeurope", KEY_A, "abc"), "limit"), (("P", "westeurope", KEY_A, 5), "limit")):
            r = az.save(*args)
            self.assertFalse(r["ok"], args)
            self.assertIn(word, r["error"].lower())
        self.assertEqual(az.status()["profiles"], [])

    def test_the_first_resource_becomes_the_active_one_and_the_default_limit_is_below_the_free_allowance(self):
        pid = self.connect()
        st = az.status()
        self.assertEqual(st["active"], pid)
        self.assertEqual(st["profiles"][0]["monthlyLimit"], 400_000)
        self.assertLess(az.DEFAULT_LIMIT, st["free"])
        self.assertTrue(st["profiles"][0]["hasKey"])

    def test_the_key_is_not_in_the_settings_the_status_or_anything_that_can_be_shared(self):
        pid = self.connect()
        self.net.answers[("westeurope", "speak")] = [(401, {}, ("denied for " + KEY_A).encode())]
        info, _ = az.speak("Hello there", "en", pid)
        self.assertFalse(info["ok"])
        everything = json.dumps(az.status()) + json.dumps(info)
        self.assertNotIn(KEY_A, everything)
        for path in self.data.rglob("*"):
            if path.is_file() and path.name != "azure-speech.keys":
                self.assertNotIn(KEY_A, path.read_text(encoding="utf-8", errors="replace"), path.name)
        self.assertEqual(az.get_key(pid), KEY_A)                         # and it comes back for the person's own requests
        if az.storage_kind() == "windows":
            self.assertNotIn(KEY_A, (self.data / "azure-speech.keys").read_text(encoding="utf-8"))      # encrypted for the signed-in Windows user

    def test_the_key_goes_only_to_the_persons_own_region_and_only_in_the_header(self):
        pid = self.connect(region="northeurope")
        az.test(pid)
        az.speak("Hello", "en", pid)
        for call in self.net.calls:
            self.assertEqual(call["region"], "northeurope")
            self.assertTrue(call["url"].startswith("https://northeurope.tts.speech.microsoft.com/"))
            self.assertEqual(call["headers"]["Ocp-Apim-Subscription-Key"], KEY_A)
            self.assertNotIn(KEY_A, call["url"])
            self.assertNotIn(KEY_A, (call["body"] or b"").decode("utf-8", "replace"))

    def test_changing_a_resource_keeps_its_key_when_none_is_pasted_and_a_new_key_lifts_the_pause(self):
        pid = self.connect()
        self.net.answers[("westeurope", "speak")] = [(403, {}, b"")]
        az.speak("Hello", "en", pid)
        self.assertEqual(az.status()["profiles"][0]["paused"]["reason"], "key")
        self.assertTrue(az.save("Personal", "westeurope", "", 200000, pid)["ok"])          # only the limit changed
        self.assertEqual(az.get_key(pid), KEY_A)
        self.assertEqual(az.status()["profiles"][0]["paused"]["reason"], "key")            # the same key is still refused
        self.assertTrue(az.save("Personal", "westeurope", KEY_B, 200000, pid)["ok"])       # a new key is another chance
        self.assertIsNone(az.status()["profiles"][0]["paused"])
        self.assertEqual(az.get_key(pid), KEY_B)

    def test_disconnect_forgets_the_key_the_usage_and_the_resource_and_picks_another_active_one(self):
        a = self.connect("A")
        b = self.connect("B", "eastus", KEY_B)
        az.speak("Hello", "en", a)
        self.assertTrue(az.disconnect(a)["ok"])
        self.assertEqual(az.get_key(a), "")
        self.assertEqual(az.used(a), 0)
        st = az.status()
        self.assertEqual([p["id"] for p in st["profiles"]], [b])
        self.assertEqual(st["active"], b)
        self.assertNotIn(KEY_A, (self.data / "azure-speech.keys").read_text(encoding="utf-8"))
        self.assertFalse(az.disconnect(a)["ok"])

    def test_two_resources_cannot_share_a_name(self):
        self.connect("Work")
        self.assertFalse(az.save("work", "eastus", KEY_B)["ok"])


class ConnectionTest(Base):
    def test_a_working_resource_reports_how_many_voices_and_picks_the_listed_voices_for_each_language(self):
        pid = self.connect()
        r = az.test(pid)
        self.assertTrue(r["ok"], r)
        self.assertEqual(r["voiceCount"], len(VOICES))
        self.assertEqual(r["voices"]["sq"]["voice"], "sq-AL-AnilaNeural")
        self.assertEqual(r["voices"]["mk"]["voice"], "mk-MK-MarijaNeural")
        self.assertEqual(r["voices"]["en"]["voice"], "en-US-EmmaMultilingualNeural")
        self.assertEqual([c["kind"] for c in self.net.calls], ["voices"])              # the test asks for the voice list only: no characters are spent
        self.assertEqual(az.used(pid), 0)

    def test_a_voice_the_resource_does_not_offer_is_not_chosen(self):
        pid = self.connect()
        self.net.answers[("westeurope", "voices")] = [(200, {}, json.dumps([v for v in VOICES if not v["ShortName"].startswith("mk-")]).encode())]
        r = az.test(pid)
        self.assertIsNone(r["voices"]["mk"]["voice"])                                  # not guessed: Macedonian is reported as unavailable on this resource

    def test_a_refused_key_a_wrong_region_a_limit_and_no_connection_each_say_so(self):
        pid = self.connect()
        for status, code in ((401, "key"), (403, "key"), (404, "region"), (429, "quota"), (500, "down")):
            self.net.answers[("westeurope", "voices")] = [(status, {}, b"")]
            r = az.test(pid)
            self.assertFalse(r["ok"])
            self.assertEqual(r["code"], code, status)
        self.net.error = OSError("connection refused for " + KEY_A)
        r = az.test(pid)
        self.assertEqual(r["code"], "offline")
        self.assertNotIn(KEY_A, r["error"])


class Speaking(Base):
    def test_a_sentence_is_sent_as_ssml_to_the_persons_resource_and_counted(self):
        pid = self.connect()
        az.test(pid)
        info, audio = az.speak("Tom & Jerry <3 > 2 'quotes'", "sq", pid)
        self.assertTrue(info["ok"], info)
        self.assertEqual(audio, b"ID3-audio")
        self.assertEqual(info["voice"], "sq-AL-AnilaNeural")
        call = self.net.spoken()[0]
        self.assertEqual(call["headers"]["Content-Type"], "application/ssml+xml")
        self.assertIn("audio-24khz-48kbitrate-mono-mp3", call["headers"]["X-Microsoft-OutputFormat"])
        body = call["body"].decode("utf-8")
        self.assertIn("xml:lang='sq-AL'", body)
        self.assertIn("Tom &amp; Jerry &lt;3 &gt; 2", body)                            # the text cannot break out of the SSML
        self.assertEqual(az.used(pid), len("Tom & Jerry <3 > 2 'quotes'"))
        self.assertEqual(info["used"], az.used(pid))

    def test_the_monthly_limit_stops_speech_before_azure_is_asked_and_keeps_the_text(self):
        pid = self.connect(limit=1000)
        az.speak("x" * 600, "en", pid)
        info, audio = az.speak("y" * 600, "en", pid)
        self.assertFalse(info["ok"])
        self.assertEqual(info["code"], "limit")
        self.assertIsNone(audio)
        self.assertIn("limit you set", info["error"])
        self.assertIn("text", info["error"])
        self.assertEqual(len(self.net.spoken()), 1)                                    # the second sentence never left the computer
        self.assertEqual(az.used(pid), 600)                                            # and nothing was counted for it
        self.assertTrue(az.set_limit(pid, 5000)["ok"])                                 # raising the limit is the person's choice
        self.assertTrue(az.speak("y" * 600, "en", pid)[0]["ok"])

    def test_a_new_month_starts_from_zero(self):
        pid = self.connect(limit=1000)
        az.speak("x" * 900, "en", pid)
        with patch.object(az, "month", lambda: "2099-01"):
            self.assertEqual(az.used(pid), 0)
            self.assertTrue(az.speak("y" * 900, "en", pid)[0]["ok"])
        self.assertEqual(az.used(pid), 900)

    def test_azure_reporting_a_limit_pauses_that_resource_until_the_person_retries(self):
        pid = self.connect()
        self.net.answers[("westeurope", "speak")] = [(429, {"Retry-After": "120"}, b"Quota Exceeded"), (200, {}, b"audio")]
        info, _ = az.speak("Hello", "en", pid)
        self.assertEqual(info["code"], "quota")
        self.assertIn("reached its limit", info["error"])
        self.assertIn("text", info["error"])
        self.assertEqual(az.used(pid), 0)                                              # nothing was spoken, nothing is counted
        paused, _ = az.speak("Hello again", "en", pid)
        self.assertEqual(paused["code"], "paused")
        self.assertEqual(len(self.net.spoken()), 1)                                    # while paused Azure is not asked again
        self.assertTrue(az.status()["profiles"][0]["paused"]["until"] > time.time())
        self.assertTrue(az.retry(pid)["ok"])
        self.assertTrue(az.speak("Hello again", "en", pid)[0]["ok"])
        self.assertEqual(len(self.net.spoken()), 2)

    def test_a_pause_ends_by_itself(self):
        pid = self.connect()
        self.net.answers[("westeurope", "speak")] = [(429, {"Retry-After": "1"}, b""), (200, {}, b"audio")]
        az.speak("Hello", "en", pid)
        cfg = az._config()
        cfg["profiles"][0]["pausedUntil"] = time.time() - 1
        az._write("azure-speech.json", cfg)
        self.assertTrue(az.speak("Hello", "en", pid)[0]["ok"])

    def test_a_refused_key_stops_asking_until_the_key_is_changed(self):
        pid = self.connect()
        self.net.answers[("westeurope", "speak")] = [(401, {}, b"")]
        info, _ = az.speak("Hello", "en", pid)
        self.assertEqual(info["code"], "key")
        self.assertEqual(az.speak("Hello", "en", pid)[0]["code"], "paused")
        self.assertEqual(len(self.net.spoken()), 1)

    def test_no_connection_and_a_server_error_say_so_and_do_not_count_anything(self):
        pid = self.connect()
        self.net.error = OSError("timed out talking to " + KEY_A)
        info, audio = az.speak("Hello", "en", pid)
        self.assertEqual((info["code"], audio), ("offline", None))
        self.assertNotIn(KEY_A, info["error"])
        self.assertEqual(az.used(pid), 0)
        self.net.error = None
        self.net.answers[("westeurope", "speak")] = [(503, {}, b"")]
        self.assertEqual(az.speak("Hello", "en", pid)[0]["code"], "down")
        self.assertEqual(az.used(pid), 0)

    def test_nothing_is_read_when_no_resource_is_connected_and_there_is_no_other_voice_to_fall_back_to(self):
        info, audio = az.speak("Hello", "en")
        self.assertEqual((info["ok"], info["code"], audio), (False, "off", None))
        self.assertEqual(self.net.calls, [])

    def test_empty_text_and_over_long_text(self):
        pid = self.connect()
        self.assertEqual(az.speak("   ", "en", pid)[0]["code"], "empty")
        info, _ = az.speak("w" * 9000, "en", pid)
        self.assertEqual(info["chars"], az.MAX_TEXT)


class TwoResources(Base):
    def test_a_limit_on_one_leaves_the_other_usable_and_each_counts_by_itself(self):
        a = self.connect("Personal", "westeurope", KEY_A, limit=1000)
        b = self.connect("Work", "eastus", KEY_B, limit=1000)
        az.speak("x" * 900, "en", a)
        self.assertEqual(az.speak("y" * 300, "en", a)[0]["code"], "limit")
        info, audio = az.speak("y" * 300, "en", b)
        self.assertTrue(info["ok"], info)
        self.assertEqual((az.used(a), az.used(b)), (900, 300))
        self.assertEqual([c["region"] for c in self.net.spoken()], ["westeurope", "eastus"])             # each request went to its own resource
        self.assertEqual(self.net.spoken("eastus")[0]["headers"]["Ocp-Apim-Subscription-Key"], KEY_B)
        self.assertEqual(self.net.spoken("westeurope")[0]["headers"]["Ocp-Apim-Subscription-Key"], KEY_A)

    def test_azure_pausing_one_resource_does_not_pause_the_other(self):
        a = self.connect("Personal", "westeurope", KEY_A)
        b = self.connect("Work", "eastus", KEY_B)
        self.net.answers[("westeurope", "speak")] = [(429, {}, b"")]
        self.assertEqual(az.speak("Hello", "en", a)[0]["code"], "quota")
        self.assertTrue(az.speak("Hello", "en", b)[0]["ok"])
        paused = {p["name"]: p["paused"] for p in az.status()["profiles"]}
        self.assertIsNotNone(paused["Personal"])
        self.assertIsNone(paused["Work"])

    def test_the_active_resource_is_the_one_used_when_none_is_named(self):
        a = self.connect("Personal", "westeurope", KEY_A)
        b = self.connect("Work", "eastus", KEY_B)
        az.speak("Hello", "en")
        self.assertEqual(self.net.spoken()[-1]["region"], "westeurope")
        self.assertTrue(az.set_active(b)["ok"])
        az.speak("Hello", "en")
        self.assertEqual(self.net.spoken()[-1]["region"], "eastus")
        self.assertFalse(az.set_active("nope")["ok"])
        self.assertEqual(az.status()["active"], b)
        self.assertNotEqual(a, b)


class OverHttp(Base):
    """The page talks to these through the app's own server: audio comes back as audio, every failure as plain JSON."""

    def setUp(self):
        super().setUp()
        with patch.object(server.Handler, "relay", None):
            pass
        self.httpd = server.ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()
        self.addCleanup(lambda: (self.httpd.shutdown(), self.httpd.server_close()))
        self.port = self.httpd.server_address[1]

    def call(self, method, path, body=None):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        headers = {"Content-Type": "application/json", "Origin": "http://127.0.0.1:%d" % self.port, "Host": "127.0.0.1:%d" % self.port}
        conn.request(method, path, json.dumps(body) if body is not None else None, headers)
        resp = conn.getresponse()
        data = resp.read()
        conn.close()
        return resp, data

    def test_save_test_speak_and_status(self):
        resp, data = self.call("POST", "/api/azure/save", {"name": "Personal", "region": "westeurope", "key": KEY_A})
        saved = json.loads(data)
        self.assertTrue(saved["ok"], saved)
        self.assertNotIn(KEY_A, data.decode())
        resp, data = self.call("POST", "/api/azure/test", {"id": saved["id"]})
        self.assertTrue(json.loads(data)["ok"])
        resp, data = self.call("POST", "/api/azure/speak", {"text": "Hello there", "lang": "en"})
        self.assertEqual(resp.getheader("Content-Type"), "audio/mpeg")
        self.assertEqual(data, b"ID3-audio")
        self.assertEqual(resp.getheader("X-Azure-Chars"), "11")
        resp, data = self.call("GET", "/api/azure/status")
        st = json.loads(data)
        self.assertEqual(st["profiles"][0]["used"], 11)
        self.assertNotIn(KEY_A, data.decode())

    def test_a_failure_comes_back_as_json_with_a_reason(self):
        _, data = self.call("POST", "/api/azure/speak", {"text": "Hello", "lang": "en"})
        info = json.loads(data)
        self.assertEqual((info["ok"], info["code"]), (False, "off"))


class PageWiring(unittest.TestCase):
    JS = (ROOT / "dashboard" / "council.js").read_text(encoding="utf-8")

    def test_the_page_uses_azure_only_when_chosen_and_keeps_the_text_when_it_cannot(self):
        for needle in ("/api/azure/speak", "/api/azure/status", "tkAzure"):
            self.assertIn(needle, self.JS)


if __name__ == "__main__":
    unittest.main()
