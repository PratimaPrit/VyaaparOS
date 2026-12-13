import tempfile
import unittest
from unittest.mock import patch

from fastapi.testclient import TestClient

from server import main
from server.store import SQLiteStore
from server.workflows import Workflows


class Access(unittest.TestCase):
    def test_shop_role_and_restart(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = SQLiteStore(tmp + "/api.db")
            with (
                patch.object(main, "store", store),
                patch.object(main, "service", Workflows(store)),
                TestClient(main.app) as client,
            ):

                def session(shop, role):
                    token = client.post(
                        "/api/demo-session", json={"shop": shop, "role": role}
                    ).json()["token"]
                    return {"Authorization": "Bearer " + token}

                staff = session("sharma", "staff")
                other = session("mehta", "owner")
                owner = session("sharma", "owner")
                f = client.post(
                    "/api/flows",
                    headers=staff,
                    json={"goal": "Remind overdue customers"},
                ).json()
                url = "/api/flows/" + f["id"]
                self.assertEqual(client.get(url, headers=other).status_code, 404)
                self.assertEqual(
                    client.post(
                        url + "/approve", headers=other, json={"version": 1}
                    ).status_code,
                    404,
                )
                self.assertEqual(
                    client.post(
                        url + "/approve", headers=staff, json={"version": 1}
                    ).status_code,
                    403,
                )
                self.assertEqual(
                    client.post(
                        url + "/approve", headers=owner, json={"version": 1}
                    ).status_code,
                    200,
                )
                self.assertEqual(
                    client.get(url, headers=owner).json()["status"], "completed"
                )
                self.assertEqual(
                    len(client.get("/api/dashboard", headers=other).json()["flows"]), 0
                )
                self.assertIn(client.get(url).status_code, [401, 403])
