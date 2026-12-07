import unittest
from types import SimpleNamespace

from app.protocols import IDENTITY_FIELD, SUPPORTED_PROTOCOLS
from app.service import create_panel_account, get_connection_details


class FakePanel:
    def __init__(self):
        self.clients = {}
        self.generated = {
            "wgc": [{"config": "[Interface]\nPrivateKey = fake\n"}],
            "awg": [{"config": "[Interface]\nPrivateKey = fake-awg\n"}],
            "gre": [{"config": "GRE peer configuration"}],
            "ssh": [{"plain": "ssh user@example.test -p 22", "link": "ssh://example"}],
        }

    async def add_client(self, inbound_id, client):
        saved = dict(client)
        if saved.get("secret") == "":
            saved["secret"] = "0123456789abcdef0123456789abcdef"
        self.clients[int(inbound_id)] = saved
        return {"success": True}

    async def get_inbound(self, inbound_id):
        client = self.clients.get(int(inbound_id))
        return {
            "id": int(inbound_id),
            "protocol": self.protocol,
            "enable": True,
            "settings": {"clients": [client] if client else []},
        }

    async def get_generated_configs(self, inbound_id, kind, email):
        return self.generated[kind]

    async def download_openvpn_profile(self, inbound_id, transport):
        return b"client\nauth-user-pass\n"

    def set_protocol(self, protocol):
        self.protocol = protocol


class TestProtocolAdapters(unittest.IsolatedAsyncioTestCase):
    async def test_every_documented_protocol_has_a_real_client_adapter(self):
        for index, protocol in enumerate(sorted(SUPPORTED_PROTOCOLS), start=1):
            with self.subTest(protocol=protocol):
                panel = FakePanel()
                panel.set_protocol(protocol)
                inbound = {
                    "id": index, "protocol": protocol, "enable": True, "port": 443,
                    "settings": {"udpEnable": True, "tcpEnable": True},
                }
                made = await create_panel_account(
                    panel, SimpleNamespace(public_host="vpn.example.test",
                                           panel_base_url="https://panel.example.test"),
                    protocol, index, "buyer_test", 123456, 10, 1,
                    transport="udp", inbound_obj=inbound,
                )
                self.assertTrue(made["identity"])
                self.assertIn(IDENTITY_FIELD[protocol], made["client"])
                self.assertEqual(made["email"], "buyer_test")
                self.assertTrue(made["client"]["enable"])
                self.assertEqual(made["client"]["totalGB"], 10 * 1024 ** 3)

    async def test_server_generated_protocol_configs_are_retrieved(self):
        for protocol, kind in (("wg-c", "wgc"), ("awg", "awg"),
                               ("gre", "gre"), ("ssh", "ssh")):
            with self.subTest(protocol=protocol):
                panel = FakePanel()
                inbound = {"id": 3, "protocol": protocol, "enable": True, "port": 51820}
                text, filename, content = await get_connection_details(
                    panel, SimpleNamespace(public_host="vpn.example.test",
                                           panel_base_url="https://panel.example.test"),
                    protocol, inbound, "buyer_test", "generated", "buyer_test",
                )
                self.assertIn("buyer_test", filename)
                self.assertIsInstance(content, bytes)
                self.assertTrue(text)

    async def test_openvpn_returns_a_real_profile_file(self):
        panel = FakePanel()
        inbound = {
            "id": 4, "protocol": "openvpn", "enable": True, "port": 1194,
            "settings": {"udpEnable": True},
        }
        text, filename, content = await get_connection_details(
            panel, SimpleNamespace(public_host="vpn.example.test",
                                   panel_base_url="https://panel.example.test"),
            "openvpn", inbound, "buyer_test", "secret", "secret", "udp",
        )
        self.assertTrue(filename.endswith(".ovpn"))
        self.assertIn(b"auth-user-pass", content)
        self.assertIn("buyer_test", text)


if __name__ == "__main__":
    unittest.main()
