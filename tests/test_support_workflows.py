import json
import os
import tempfile
import unittest

from app.db import (
    connect,
    get_support_ticket,
    init_db,
    record_support_satisfaction,
    save_support,
    save_support_reply,
)


class TestSupportWorkflows(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        handle = tempfile.NamedTemporaryFile(suffix=".sqlite3", delete=False)
        self.path = handle.name
        handle.close()
        await init_db(self.path, [])
        async with connect(self.path) as db:
            await db.execute(
                "INSERT INTO settings(key,value) VALUES('support_sla_hours',?)",
                (json.dumps({"urgent": 2, "high": 4, "normal": 8, "low": 24}),),
            )
            await db.commit()

    async def asyncTearDown(self):
        os.unlink(self.path)

    async def test_ticket_creation_stores_conversation_and_sla(self):
        ticket_id = await save_support(self.path, 700, "VPN connection fails")
        ticket = await get_support_ticket(self.path, ticket_id)
        self.assertEqual(ticket["status"], "open")
        self.assertEqual(ticket["priority"], "normal")
        self.assertIsNotNone(ticket["sla_due_at"])
        async with connect(self.path) as db:
            replies = await (await db.execute(
                "SELECT actor_type,actor_id,message FROM support_replies WHERE ticket_id=?",
                (ticket_id,),
            )).fetchall()
        self.assertEqual(len(replies), 1)
        self.assertEqual(tuple(replies[0]), ("customer", "700", "VPN connection fails"))

    async def test_admin_reply_is_added_to_thread_and_sets_first_response(self):
        ticket_id = await save_support(self.path, 701, "Need help with renewal")
        await save_support_reply(self.path, ticket_id, "admin", "operator-1", "We are checking.")
        ticket = await get_support_ticket(self.path, ticket_id)
        self.assertEqual(ticket["status"], "answered")
        self.assertIsNotNone(ticket["first_response_at"])
        self.assertEqual(ticket["admin_reply"], "We are checking.")
        async with connect(self.path) as db:
            count = await (await db.execute(
                "SELECT COUNT(*) FROM support_replies WHERE ticket_id=?", (ticket_id,)
            )).fetchone()
        self.assertEqual(count[0], 2)

    async def test_satisfaction_is_owner_scoped_one_time_and_one_to_five(self):
        ticket_id = await save_support(self.path, 702, "Please help")
        async with connect(self.path) as db:
            await db.execute(
                "UPDATE support_messages SET status='closed' WHERE id=?", (ticket_id,)
            )
            await db.commit()
        self.assertFalse(await record_support_satisfaction(self.path, ticket_id, 999, 5))
        self.assertFalse(await record_support_satisfaction(self.path, ticket_id, 702, 6))
        self.assertTrue(await record_support_satisfaction(self.path, ticket_id, 702, 5))
        self.assertFalse(await record_support_satisfaction(self.path, ticket_id, 702, 4))
        ticket = await get_support_ticket(self.path, ticket_id)
        self.assertEqual(ticket["satisfaction_score"], 5)


if __name__ == "__main__":
    unittest.main()
