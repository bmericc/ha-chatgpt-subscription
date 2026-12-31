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
            self.assertEqual(m.route_mcp(utterance, [s, other]), ([s], True, True))
        self.assertEqual(m.route_mcp("serverev sunucusunun durumunu söyle", [s, other]), ([s], True, False))
        self.assertEqual(m.route_mcp("Content Manager yazılarımı getir", [s, other]), ([other], True, False))
        self.assertEqual(m.route_mcp("Bugün Ankara hava nasıl?", [s, other]), ([s, other], False, False))
        self.assertEqual(m.route_mcp("Sunucuları yeniden başlat ve durumunu söyle", [s, other]), ([s], True, False))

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
                await m.execute({**s, "read_only": False}, s["tools"][0], {})
            network.assert_not_awaited()

    async def test_redact_tool_result(self):
        s = server()
        client = NS(list_tools=AsyncMock(return_value={"fleet_health":s["tools"][0]}),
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
        client = NS(respond_stream=AsyncMock(return_value=NS(output=[], result=lambda: "fleet verified")))
        prepare = AsyncMock(return_value=s)
        with patch.object(m, "execute", AsyncMock(return_value="healthy")) as run:
            self.assertEqual(await m.answer_with_mcp(client,"model",[],[s],"prompt",
                explicit=True,prepare_server=prepare,fleet=True),"fleet verified")
        prepare.assert_awaited_once_with(s,s["tools"][0])
        run.assert_awaited_once_with(s,s["tools"][0],{})
        client.respond_stream.assert_awaited_once()
        self.assertIn("healthy", json.dumps(client.respond_stream.await_args.args[1]))
        self.assertNotIn("tools", client.respond_stream.await_args.kwargs)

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
