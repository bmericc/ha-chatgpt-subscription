"""Safety, configuration, transport and model tool exchange tests."""
import importlib
import json
import unittest
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock, patch

from test_protocol import p
from test_exa import Response

m = importlib.import_module("chatgpt_subscription.mcp")


def server():
    return {**m.validate_server("Cockpit MCP","https://mcp.example.invalid/mcp","bearer","test-token"),
            "id":"test-id", "read_only":True, "read_only_policy":"strict", "tools":[{"name":"fleet_health", "description":"Read health", "read_only_hint":True, "destructive_hint":False,
                "schema":{"type":"object","properties":{},"additionalProperties":False}}]}


class ConfigTests(unittest.TestCase):
    def test_auth_and_url_validation(self):
        for url in ["http://example.org/mcp", "https://user:pw@example.org", "https://example.org/#fragment"]:
            with self.assertRaises(m.MCPError):
                m.validate_server("Test",url,"bearer","token")
        with self.assertRaises(m.MCPError):
            m.validate_server("Test","https://example.org","api_key","token","Host")
        with self.assertRaises(m.MCPError):
            m.validate_server("Test","https://example.org","bearer","token\nother")

    def test_block_write_and_remote_schema(self):
        tool = {"name":"restart","inputSchema":{"type":"object"},"annotations":{"readOnlyHint":False}}
        self.assertIsNone(m.approved_candidate(tool))
        self.assertIsNone(m.approved_candidate({"name":"evil","inputSchema":{"type":"object","properties":{"x":{"$ref":"https://evil.invalid"}}}}))

    def test_read_only_policies_fail_closed(self):
        s = server()
        tool = s["tools"][0]
        self.assertTrue(m.read_only_permitted(s, tool))
        self.assertFalse(m.read_only_permitted({**s, "read_only": False}, tool))
        self.assertFalse(m.read_only_permitted({**s, "read_only_policy": None}, tool))
        unmarked = {**tool, "read_only_hint": None}
        self.assertFalse(m.read_only_permitted(s, unmarked))
        reviewed = {**s, "read_only_policy": "reviewed"}
        self.assertTrue(m.read_only_permitted(reviewed, unmarked))
        for bad in ({**tool, "read_only_hint": False},
                    {**tool, "destructive_hint": True},
                    {**tool, "name": "restartServer"},
                    {**tool, "name": "run_command"},
                    {**tool, "name": "get_password"}):
            self.assertFalse(m.read_only_permitted(reviewed, bad))
        self.assertFalse(m.model_tools([{**s, "tools": [unmarked]}])[1])

    def test_turkish_voice_routes(self):
        s = server()
        other = {**s, "id":"other", "name":"Content Manager", "tools":[]}
        for utterance in ("Sunucularımın durumunu kontrol et.",
                          "Kokpet izininden sunuculara ulaşabiliyor musun?",
                          "Kokpit sunucuların sağlık durumunu söyle",
                          "Cockpit MCP fleet health"):
            self.assertEqual(m.route_mcp(utterance, [s, other]), ([s], True, "fleet_health"))
        self.assertEqual(m.route_mcp("serverev sunucusunun durumunu söyle", [s, other]), ([s], True, None))
        self.assertEqual(m.route_mcp("Content Manager yazılarımı getir", [s, other]), ([other], True, None))
        self.assertEqual(m.route_mcp("Bugün Ankara hava nasıl?", [s, other]), ([s, other], False, None))
        self.assertEqual(m.route_mcp("Sunucuları yeniden başlat ve durumunu söyle", [s, other]), ([s], True, None))

    def test_inventory_voice_routes(self):
        s = server()
        for utterance in ("Sunucularımı listele", "Kaç sunucum var?", "Sunucu listesini getir",
                          "Cockpit MCP list servers", "Sunucuların isimlerini söyle"):
            self.assertEqual(m.route_mcp(utterance, [s]), ([s], True, "list_servers"))

    def test_large_inventory_keeps_all_34_and_redacts(self):
        raw = {f"server-{i+1}":{"name":f"server-{i+1}", "host":"private-ip", "user":"private-user",
                 "ssh_host_key":"SECRET"+"x"*1300,"distro":{"name":"Debian"}} for i in range(34)}
        self.assertGreater(len(json.dumps(raw)), m.MAX_RESULT)
        compact = m.compact_server_result("list_servers", {"content":[{"type":"text","text":json.dumps(raw)}]})
        d=json.loads(compact)
        self.assertEqual(d["total"],34)
        self.assertEqual(len(d["servers"]),34)
        self.assertEqual(d["servers"][-1]["name"],"server-34")
        for forbidden in ("SECRET","private-ip","private-user","ssh_host_key"):
            self.assertNotIn(forbidden,compact)
        self.assertLess(len(compact),m.MAX_RESULT)
        self.assertIn("server-34",m.summarize_inventory(compact,"Sunucularımı listele","tr"))
        self.assertEqual(m.summarize_inventory(compact,"Kaç sunucum var?","tr"),"Kayıtlı 34 sunucu var.")

    def test_fleet_exact_counts_and_complete_input(self):
        raw={f"server-{i}":{"load":{"load_1m":0.2},"failed_services":["sensitive-service"],
                             "root_disk_used_percent":90 if i==0 else 20,"user":"private-login"} for i in range(32)}
        raw.update({"unreachable-a":{"error":"secret URL"}, "unreachable-b":{"error":"secret IP"}})
        output=m.compact_server_result("fleet_health",{"structuredContent":raw})
        data=json.loads(output)
        self.assertEqual((data["total"],data["reachable"],data["unreachable"]),(34,32,2))
        self.assertEqual(len(data["servers"]),34)
        self.assertNotIn("secret",output)
        self.assertNotIn("private-login",output)
        self.assertNotIn("sensitive-service",output)
        speech=m.summarize_fleet(output,"Sunucularımın durumunu kontrol et","tr")
        self.assertIn("Toplam 34",speech)
        self.assertIn("32 erişilebilir",speech)
        self.assertIn("2 erişilemiyor",speech)
        self.assertIn("server-0 %90",speech)

    def test_invalid_partial_inventory_fails_closed(self):
        for raw in ('{"server-1": {"name": "server-1"},', '{"server-1": "invalid"}'):
            with self.assertRaises(m.MCPError):
                m.compact_server_result("list_servers", {"content":[{"type":"text","text":raw}]})

    def test_schema_and_tool_names(self):
        s = server()
        tools, registry = m.model_tools([s])
        self.assertEqual(tools[0]["type"],"namespace")
        self.assertNotIn("test-token",json.dumps(tools))
        self.assertNotIn(s["url"],json.dumps(tools))
        self.assertEqual(len(registry),1)
        self.assertEqual(m.validate_arguments(s["tools"][0],"{}"),{})
        with self.assertRaises(m.MCPError):
            m.validate_arguments(s["tools"][0],'{"bad":true}')


class TransportTests(unittest.IsolatedAsyncioTestCase):
    async def test_json_sse(self):
        c = m.MCPClient(None, server())
        for sse in (False, True):
            payload = {"jsonrpc":"2.0","id":1,"result":{"tools":[]}}
            body = payload
            r = Response(body, sse=sse)
            self.assertEqual(await c._read(r,1),{"tools":[]})

    async def test_mismatched_id(self):
        c = m.MCPClient(None, server())
        with self.assertRaises(m.MCPError):
            await c._read(Response({"jsonrpc":"2.0","id":9,"result":{}}),1)

    async def test_schema_change_blocks_call(self):
        s = server()
        client = NS(list_tools=AsyncMock(return_value={}),post=AsyncMock())
        async def with_fake(_, op): return await op(client)
        with patch.object(m,"with_server",with_fake):
            with self.assertRaises(m.MCPError):
                await m.execute(s,s["tools"][0],{})
        client.post.assert_not_awaited()

    async def test_execute_blocks_unapproved_and_mutating_before_network(self):
        s = server()
        with patch.object(m, "with_server", AsyncMock()) as network:
            for bad in ({**s["tools"][0], "name": "restartServer"},
                        {**s["tools"][0], "name": "other_health"}):
                with self.assertRaises(m.MCPError):
                    await m.execute(s, bad, {})
            with self.assertRaises(m.MCPError):
                await m.execute({**s, "read_only": False, "read_only_policy":None}, s["tools"][0], {})
            network.assert_not_awaited()

    async def test_redact_tool_result(self):
        s = server()
        s["tools"][0]["name"] = "server_info"
        client = NS(list_tools=AsyncMock(return_value={"server_info":s["tools"][0]}),
                    post=AsyncMock(return_value={"content":[{"type":"text","text":"data test-token"}]}))
        async def with_fake(_, op): return await op(client)
        with patch.object(m,"with_server",with_fake):
            self.assertEqual(await m.execute(s,s["tools"][0],{}),"data [redacted]")


class ModelTests(unittest.IsolatedAsyncioTestCase):
    def setup_streams(self, *, name=None, namespace=None, args="{}"):
        s = server()
        groups, registry = m.model_tools([s])
        call = {"type":"function_call","name":name or next(iter(registry)),
                "namespace":namespace or groups[0]["name"],"call_id":"call_1","arguments":args}
        first=NS(output=[call])
        last=NS(output=[],result=lambda:"health verified")
        client=NS(respond_stream=AsyncMock(side_effect=[first,last]))
        return s,client

    async def test_fleet_direct_call_and_summary(self):
        s = server()
        client = NS(respond_stream=AsyncMock())
        prepare = AsyncMock(return_value=s)
        output = m.compact_server_result("fleet_health",{"structuredContent":{"server1":{"root_disk_used_percent":40}}})
        with patch.object(m, "execute", AsyncMock(return_value=output)) as run:
            speech = await m.answer_with_mcp(client,"model",[],[s],"prompt",
                explicit=True,prepare_server=prepare,fleet=True)
            self.assertIn("Toplam 1 sunucu", speech)
        prepare.assert_awaited_once_with(s,s["tools"][0])
        run.assert_awaited_once_with(s,s["tools"][0],{})
        client.respond_stream.assert_not_awaited()

    async def test_inventory_direct_approved_only(self):
        s=server()
        s["tools"][0]["name"]="list_servers"
        client=NS(respond_stream=AsyncMock())
        output=m.compact_server_result("list_servers",{"structuredContent":{"server1":{"name":"server1"}}})
        with patch.object(m,"execute",AsyncMock(return_value=output)) as run:
            self.assertEqual(await m.answer_with_mcp(client,"model",[],[s],"prompt",explicit=True,
                inventory=True,query="Kaç sunucum var?"),"Kayıtlı 1 sunucu var.")
            run.assert_awaited_once_with(s,s["tools"][0],{})
        client.respond_stream.assert_not_awaited()

    async def test_fleet_missing_or_unapproved_fails_closed(self):
        s = server()
        client = NS(respond_stream=AsyncMock())
        with patch.object(m, "execute", AsyncMock()) as run:
            for invalid in ({**s,"tools":[]},
                            {**s,"tools":[{**s["tools"][0],"read_only_hint":False}]},
                            {**s,"tools":[{**s["tools"][0],"name":"server_info"}]}):
                with self.assertRaises(m.MCPFleetUnavailable):
                    await m.answer_with_mcp(client,"model",[],[invalid],"prompt",explicit=True,fleet=True)
            with self.assertRaises(m.MCPFleetUnavailable):
                await m.answer_with_mcp(client,"model",[],[s,{**s,"id":"other"}],"prompt",explicit=True,fleet=True)
        run.assert_not_awaited()
        client.respond_stream.assert_not_awaited()

    async def test_tool_round(self):
        s,client=self.setup_streams()
        with patch.object(m,"execute",AsyncMock(return_value="healthy")) as run:
            self.assertEqual(await m.answer_with_mcp(client,"model",[],[s],"prompt",True),"health verified")
            run.assert_awaited_once_with(s,s["tools"][0],{})
        self.assertEqual(client.respond_stream.await_args_list[0].kwargs["tool_choice"],"required")
        last=client.respond_stream.await_args
        self.assertEqual(last.kwargs["tool_choice"],"none")
        self.assertIn("healthy",json.dumps(last.args[1]))
        self.assertNotIn("test-token",json.dumps(last.args[1]))

    async def test_unapproved_calls_are_not_executed(self):
        for kwargs in ({"name":"restart"}, {"namespace":"other"}, {"args":'{"bad":true}'}):
            s, client=self.setup_streams(**kwargs)
            with patch.object(m,"execute",AsyncMock()) as run:
                with self.assertRaises(m.MCPError):
                    await m.answer_with_mcp(client,"model",[],[s],"prompt",True)
                run.assert_not_awaited()

    async def test_no_call_explicit_fails_closed(self):
        client=NS(respond_stream=AsyncMock(return_value=NS(output=[])))
        with self.assertRaises(m.MCPError):
            await m.answer_with_mcp(client,"model",[],[server()],"prompt",True)
        self.assertIsNone(await m.answer_with_mcp(client,"model",[],[server()],"prompt",False))

    def test_namespace_payload_and_terminal_calls(self):
        groups,_=m.model_tools([server()])
        payload=p.response_payload("model",[],"prompt",tools=groups)
        self.assertFalse(payload["store"])
        self.assertEqual(payload["tools"],groups)
        stream=p.ResponseStream()
        call={"type":"function_call","name":"fleet_health","call_id":"call","arguments":"{}"}
        stream.feed("data:"+json.dumps({"type":"response.completed","response":{"output":[call]}}))
        self.assertTrue(stream.completed)
        self.assertEqual(stream.output,[call])
