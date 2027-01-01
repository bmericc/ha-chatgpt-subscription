import importlib
import unittest
from unittest.mock import AsyncMock
from test_mcp import m, server

sm = importlib.import_module("chatgpt_subscription.shared_memory")


def tool(name, read, destructive=False):
    return {"name":name, "description":name, "schema":{"type":"object"},
            "read_only_hint":read, "destructive_hint":destructive}


def memory_server(readonly=False):
    return {**server(), "id":"memory", "name":"Memory MCP", "auth":"oauth",
            "read_only":readonly, "memory_provider":True,
            "oauth":{"memory_scopes":["memory:read:voice","memory:write:voice"]},
            "tools":[tool("memory_search",True),tool("memory_submit",False),
                     tool("memory_delete",False),tool("fleet_health",True)]}


class Policies(unittest.TestCase):
    def test_per_connection(self):
        mem = memory_server()
        self.assertTrue(m.tool_permitted(mem,mem["tools"][1]))
        self.assertFalse(m.tool_permitted({**mem,"read_only":True},mem["tools"][1]))
        self.assertFalse(m.tool_permitted(mem,mem["tools"][2]))
        self.assertFalse(m.tool_permitted({**mem,"read_only":True},tool("memory_submit",True)))
        self.assertFalse(m.tool_permitted(mem,tool("memory_submit",True)))
        self.assertFalse(m.tool_permitted(mem,mem["tools"][3]))
        self.assertFalse(m.tool_permitted(server(),tool("create_note",False)))

    def test_named_write_only(self):
        s = {**server(),"read_only":False,"tools":[tool("create_note",False)]}
        self.assertFalse(m.model_tools([s],"create note")[1])
        self.assertFalse(m.model_tools([s],"Cockpit MCP yazma bunu yapma")[1])
        self.assertTrue(m.model_tools([s],"Cockpit MCP yazma işlemi yap: not oluştur")[1])
        self.assertFalse(any(t["name"] == "memory_submit" for _, _, t in m.model_tools([memory_server()],"Memory MCP write operation submit")[1].values()))
        self.assertFalse(m.tool_permitted(s,tool("run_command",False)))
        self.assertFalse(m.tool_permitted(s,tool("create_note",False,True)))

    def test_intent(self):
        self.assertEqual(sm.request_kind("Favori rengim mavi, bunu hatırla"),"submit")
        self.assertEqual(sm.note_content("Favori rengim mavi, bunu hatırla"),"Favori rengim mavi")
        self.assertEqual(sm.request_kind("Favori rengim ne?"),"search")
        self.assertIsNone(sm.request_kind("Sunucuların durumu nasıl?"))


class Operations(unittest.IsolatedAsyncioTestCase):
    async def test_submit_direct_and_no_model(self):
        s=memory_server();run=AsyncMock(return_value='{"ok":true}')
        result=await sm.shared_memory_action([s],"Mavi rengi seviyorum, bunu hatırla","submit",AsyncMock(return_value=s),run=run)
        self.assertEqual(result,'{"ok":true}')
        _, t, args=run.await_args.args
        self.assertEqual(t["name"],"memory_submit")
        self.assertEqual(args["content"],"Mavi rengi seviyorum")
        self.assertTrue(args["idempotency_key"])

    async def test_denied_or_ambiguous_no_network(self):
        s=memory_server();run=AsyncMock();prepare=AsyncMock(return_value=s)
        for servers,query in [([memory_server(True)],"Mavi, bunu hatırla"),([s,s],"Mavi, bunu hatırla"),([s],"Şifre 1234, bunu hatırla"),([s],"Bunu hatırla")]:
            with self.assertRaises(m.MCPError):
                await sm.shared_memory_action(servers,query,"submit",prepare,run=run)
        run.assert_not_awaited()
        prepare.assert_not_awaited()

    async def test_missing_scope(self):
        s=memory_server(); s["oauth"]["memory_scopes"]=["memory:read:voice"]
        run=AsyncMock()
        with self.assertRaises(m.MCPError):
            await sm.shared_memory_action([s],"Mavi, bunu hatırla","submit",AsyncMock(return_value=s),run=run)
        run.assert_not_awaited()

    async def test_read_only_search(self):
        s=memory_server(True);run=AsyncMock(return_value="data")
        await sm.shared_memory_action([s],"Favori rengim ne?","search",AsyncMock(return_value=s),run=run)
        self.assertEqual(run.await_args.args[2],{"query":"Favori rengim ne?","limit":5})
