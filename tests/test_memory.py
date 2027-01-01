"""Memory isolation, persistence and limits."""
import copy
import importlib
from types import SimpleNamespace as NS
import unittest
from test_protocol import p

m = importlib.import_module("chatgpt_subscription.memory")


class Store:
    def __init__(self):
        self.data = None

    async def async_load(self):
        return copy.deepcopy(self.data)

    async def async_save(self, data):
        self.data = copy.deepcopy(data)

    async def async_remove(self):
        self.data = None


class MemoryTests(unittest.IsolatedAsyncioTestCase):
    def test_scope(self):
        options = {"memory_enabled": True, "memory_devices": ["echo"]}
        user = NS(context=NS(user_id="owner"), device_id="echo")
        self.assertEqual(m.memory_scope(options, user), "device:echo")
        user.device_id = "guest"
        self.assertIsNone(m.memory_scope(options, user))
        user.device_id = None
        self.assertEqual(m.memory_scope(options, user), "user:owner")
        user.context.user_id = None
        self.assertIsNone(m.memory_scope(options, user))
        user.device_id = "echo"
        self.assertIsNone(m.memory_scope({}, user))

    async def test_restart_and_isolation(self):
        store = Store()
        memory = m.Memory(store)
        revision, _ = await memory.snapshot("device:echo")
        await memory.append("device:echo", revision, "Oğlumun adı Deniz.", "Merhaba Deniz.", "2026-12-31T18:00:00+03:00")
        restarted = m.Memory(store)
        _, messages = await restarted.snapshot("device:echo")
        self.assertEqual(messages[0]["content"], "[Earlier dialogue at 2026-12-31T18:00:00+03:00] Oğlumun adı Deniz.")
        self.assertEqual(messages[1]["content"], "Merhaba Deniz.")
        self.assertEqual((await restarted.snapshot("device:other"))[1], [])
        self.assertEqual((await restarted.snapshot("user:owner"))[1], [])

    async def test_limits_and_explicit_notes(self):
        memory = m.Memory(Store())
        rev, _ = await memory.snapshot("user:a")
        await memory.append("user:a", rev, "Kedim Pamuk, bunu hatırla.", "Tamam")
        for i in range(m.MAX_TURNS + 1):
            await memory.append("user:a", rev, str(i), "x" * (m.MAX_TEXT + 4))
        _, history = await memory.snapshot("user:a")
        self.assertLessEqual(len(history), (m.MAX_TURNS + 1) * 2)
        self.assertLessEqual(sum(len(item["content"]) for item in history), m.MAX_HISTORY_CHARS + 3000)
        self.assertIn("Pamuk", history[0]["content"])
        self.assertEqual(len(history[-1]["content"]), m.MAX_TEXT)

    async def test_clear_invalidates_inflight(self):
        store = Store()
        memory = m.Memory(store)
        rev, _ = await memory.snapshot("user:a")
        await memory.append("user:a", rev, "old", "old")
        await memory.clear()
        await memory.append("user:a", rev, "late", "late")
        self.assertIsNone(store.data)
        self.assertEqual((await memory.snapshot("user:a"))[1], [])

    def test_recall_and_notes(self):
        for text in ("Dün ne konuştuk?", "Oğlumun adı neydi?", "Dün tanıştırdığım kişiyi hatırlıyor musun?", "What did we discuss yesterday?"):
            self.assertTrue(m.recall_request(text), text)
        for text in ("Bugün hava nasıl?", "Dünkü haberleri özetle", "Sunucuların durumu ne?", "Dünkü dolar kurunu hatırlıyor musun?"):
            self.assertFalse(m.recall_request(text), text)
        self.assertTrue(m.explicit_note("Bunu hafızana kaydet."))
        self.assertFalse(m.explicit_note("Hava nasıl?"))
