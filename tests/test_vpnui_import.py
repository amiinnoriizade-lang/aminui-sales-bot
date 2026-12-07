import json
import unittest
from unittest.mock import AsyncMock, patch

from app.vpnui import VPNUIClient


class TestVPNUIInboundImport(unittest.IsolatedAsyncioTestCase):
    async def test_import_uses_exported_object_in_form_data_field(self):
        client = VPNUIClient(
            "https://panel.example.test", "admin", "secret",
            verify_tls=True, dry_run=False,
        )
        inbound = {
            "id": 8, "protocol": "vless", "port": 443,
            "settings": "{\"clients\":[{\"id\":\"uuid\",\"email\":\"buyer\"}]}",
        }
        try:
            with patch.object(client, "request", new_callable=AsyncMock) as request:
                request.return_value = {"success": True, "obj": {"id": 21}}
                result = await client.import_inbound(inbound)
            self.assertTrue(result["success"])
            request.assert_awaited_once_with(
                "POST", "/panel/api/inbounds/import",
                data={"data": json.dumps(inbound, ensure_ascii=False, separators=(",", ":"))},
            )
        finally:
            await client.close()

    async def test_delete_inbound_uses_documented_endpoint(self):
        client = VPNUIClient(
            "https://panel.example.test", "admin", "secret",
            verify_tls=True, dry_run=False,
        )
        try:
            with patch.object(client, "request", new_callable=AsyncMock) as request:
                request.return_value = {"success": True}
                await client.delete_inbound(21)
            request.assert_awaited_once_with("POST", "/panel/api/inbounds/del/21")
        finally:
            await client.close()


if __name__ == "__main__":
    unittest.main()
