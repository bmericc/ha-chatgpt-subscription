"""Offline tests for strict Music Assistant routing."""
import importlib
import unittest
from test_protocol import p

m = importlib.import_module("chatgpt_subscription.music")


class MusicTests(unittest.TestCase):
    def test_radio(self):
        for text in ["Radyo C'yi aç", "Radyo C’yi çal", "Radyo C aç"]:
            self.assertEqual(m.parse(text), m.MusicCommand("play_media", "Radyo C", "radio"))

    def test_other_commands(self):
        self.assertEqual(m.parse("EchoDot üzerinde Radyo G'yi aç").target, "EchoDot")
        self.assertEqual(m.parse("Şarkı Example çal").media_type, "track")
        self.assertEqual(m.parse("Sanatçı Example çal").media_type, "artist")
        self.assertEqual(m.parse("play playlist Example").name, "Example")
        self.assertEqual(m.parse("Müziği durdur").action, "media_stop")
        self.assertEqual(m.parse("Müzik sesini yüzde 30 yap").volume, .3)

    def test_noncommands(self):
        for text in ["Radyo C nedir?", "Lambayı aç", "Radyo https://example.org aç",
                     "Radyo C aç ve kapıyı aç?", "Müzik sesini yüzde 200 yap"]:
            self.assertIsNone(m.parse(text))

    def test_target(self):
        a = m.Player("media_player.a", "study", "a", ("EchoDot", "Çalışma Odası"))
        b = m.Player("media_player.b", "living", "b", ("Living",))
        cmd = m.parse("Radyo C'yi aç")
        self.assertEqual(m.choose([a,b], cmd, "satellite", "study"), a)
        self.assertIsNone(m.choose([a,b], cmd))
        self.assertIsNone(m.choose([a], cmd, "satellite", "other"))
        self.assertEqual(m.choose([a,b], m.parse("EchoDot üzerinde Radyo C'yi aç")), a)
        self.assertIsNone(m.choose([a,b], m.parse("Unknown üzerinde Radyo C'yi aç")))
        self.assertIsNone(m.choose([a, m.Player("media_player.c","study","c",("Other",))], cmd, "satellite","study"))
