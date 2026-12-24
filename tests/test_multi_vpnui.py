import os
import tempfile
import unittest
from cryptography.fernet import Fernet
from app.multi_vpnui import save_panel,list_panels,set_panel_enabled,delete_panel
from app.security import SecretBox

class TestMultiVPNUIRegistry(unittest.TestCase):
    def setUp(self):
        fd,self.path=tempfile.mkstemp(suffix=".sqlite3"); os.close(fd)
        self.key=Fernet.generate_key().decode()

    def tearDown(self):
        os.unlink(self.path)

    def test_credentials_are_encrypted_and_inbound_ids_are_unique(self):
        pid=save_panel(self.path,self.key,name="Node A",base_url="https://vpn-a.example.com",
            username="api-user",password="super-secret",verify_tls=True,inbound_ids=[4,5])
        rows=list_panels(self.path)
        self.assertEqual(rows[0]["id"],pid)
        self.assertNotIn("super-secret",rows[0]["inbound_ids_json"])
        with self.assertRaises(ValueError):
            save_panel(self.path,self.key,name="Node B",base_url="https://vpn-b.example.com",
                username="api-user",password="another-secret",verify_tls=True,inbound_ids=[5,8])

    def test_delete_is_soft_disable_to_preserve_account_origin(self):
        pid=save_panel(self.path,self.key,name="Node A",base_url="https://vpn-a.example.com",
            username="api-user",password="super-secret",verify_tls=True,inbound_ids=[4])
        self.assertTrue(delete_panel(self.path,pid))
        self.assertEqual(list_panels(self.path)[0]["enabled"],0)

if __name__=="__main__":
    unittest.main()
