import os
import sqlite3
import tempfile
import unittest
from unittest import mock
from types import SimpleNamespace

from cryptography.fernet import Fernet

from app.db import SCHEMA
from app.resellers import ensure_schema
from app.representative_panel import linked_vpnui_credentials, panel_for_representative, list_representative_inbounds
from app.protocols import normalize_protocol
from app.security import SecretBox


class TestRepresentativeVpnUiLink(unittest.TestCase):
    def setUp(self):
        handle = tempfile.NamedTemporaryFile(suffix=".sqlite3", delete=False)
        self.path = handle.name
        handle.close()
        self.key = Fernet.generate_key().decode()
        conn = sqlite3.connect(self.path)
        conn.executescript(SCHEMA)
        ensure_schema(conn)
        conn.execute(
            """INSERT INTO representatives
            (id,username,password_hash,display_name,referral_code)
            VALUES(1,'rep_one','hash','نماینده یک','REF_ONE')"""
        )
        conn.commit()
        conn.close()

    def tearDown(self):
        try:
            os.unlink(self.path)
        except FileNotFoundError:
            pass

    def test_missing_link_is_rejected(self):
        with self.assertRaisesRegex(ValueError, "متصل نشده"):
            linked_vpnui_credentials(self.path, 1, self.key)

    def test_password_is_encrypted_and_resolved_for_the_representative(self):
        encrypted = SecretBox(self.key).enc("vpnui-reseller-secret")
        conn = sqlite3.connect(self.path)
        conn.execute(
            """INSERT INTO representative_vpnui_links
            (representative_id,vpnui_username,password_enc)
            VALUES(1,'reseller_amin',?)""",
            (encrypted,),
        )
        conn.commit()
        conn.close()

        self.assertNotIn("vpnui-reseller-secret", encrypted)
        self.assertEqual(
            linked_vpnui_credentials(self.path, 1, self.key),
            ("reseller_amin", "vpnui-reseller-secret"),
        )

    def test_list_representative_inbounds_uses_own_panel_and_normalizes_wireguard(self):
        class FakePanel:
            username = "reseller_amin"
            password = "reseller-password"
            closed = False

            async def list_inbounds(self):
                return [
                    {"id": 71, "protocol": "wg-c", "port": 51820, "enable": True},
                    {"id": 72, "protocol": "vless", "port": 443, "enable": True},
                ]

            async def close(self):
                self.closed = True

        fake = FakePanel()
        with mock.patch("app.representative_panel.panel_for_representative", return_value=fake) as factory:
            import asyncio
            rows = asyncio.run(list_representative_inbounds(SimpleNamespace(), 1))
        factory.assert_called_once()
        self.assertEqual(factory.call_args.args[1], 1)
        self.assertEqual([(x["id"], x["protocol"]) for x in rows], [(71, "wg-c"), (72, "vless")])
        self.assertTrue(fake.closed)

    def test_wireguard_protocol_aliases_are_normalized(self):
        self.assertEqual(normalize_protocol("WireGuard"), "wg-c")
        self.assertEqual(normalize_protocol("AmneziaWG"), "awg")
        self.assertEqual(normalize_protocol("wg-c"), "wg-c")

    def test_panel_client_uses_the_linked_reseller_not_admin_credentials(self):
        encrypted = SecretBox(self.key).enc("reseller-password")
        conn = sqlite3.connect(self.path)
        conn.execute(
            """INSERT INTO representative_vpnui_links
            (representative_id,vpnui_username,password_enc)
            VALUES(1,'reseller_amin',?)""",
            (encrypted,),
        )
        conn.commit()
        conn.close()

        config = SimpleNamespace(
            database_path=self.path,
            encryption_key=self.key,
            panel_base_url="https://vpn.example.invalid/amin",
            panel_username="panel-admin",
            panel_password="admin-password",
            verify_tls=True,
            dry_run=False,
        )

        panel = panel_for_representative(config, 1)
        try:
            self.assertEqual(panel.username, "reseller_amin")
            self.assertEqual(panel.password, "reseller-password")
            self.assertEqual(panel.base_url, "https://vpn.example.invalid/amin")
        finally:
            import asyncio
            asyncio.run(panel.close())


if __name__ == "__main__":
    unittest.main()
