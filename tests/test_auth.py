import re
from datetime import datetime, timedelta
import tempfile
import unittest
from unittest.mock import patch

from fastapi import HTTPException
from fastapi.testclient import TestClient

from server import main
from server.seed import PLATFORM, SHOPS, put_member, seed
from server.seed import ZONE
from server.seed import merchants as merchants_of
from server.store import SQLiteStore
from server.workflows import Workflows


class Base(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.store = SQLiteStore(tmp.name + "/auth.db")
        for p in (
            patch.object(main, "store", self.store),
            patch.object(main, "service", Workflows(self.store)),
        ):
            p.start()
            self.addCleanup(p.stop)

    def merchant_id(self, shop):
        return self.store.run(lambda tx: tx.get(shop, "settings", "shop"))["merchant_id"]


class Merchants(Base):
    def test_ids_are_random_stable_and_registered(self):
        for shop in SHOPS:
            seed(self.store, shop)
        ids = {shop: self.merchant_id(shop) for shop in SHOPS}
        for value in ids.values():
            self.assertRegex(value, r"^merchant_[0-9a-f-]{36}$")
        self.assertNotEqual(ids["sharma"], ids["mehta"])
        for shop in SHOPS:
            seed(self.store, shop)
        self.assertEqual({shop: self.merchant_id(shop) for shop in SHOPS}, ids)
        registry = self.store.run(lambda tx: tx.items(PLATFORM, "merchants"))
        self.assertEqual(
            sorted((r["id"], r["shop"], r["name"]) for r in registry),
            sorted((ids[s], s, SHOPS[s]) for s in SHOPS),
        )

    def test_backfills_existing_shop_once(self):
        seed(self.store, "sharma")
        # A shop seeded before merchant ids existed.
        def legacy(tx):
            settings = tx.get("sharma", "settings", "shop")
            del settings["merchant_id"]
            tx.put("sharma", "settings", "shop", settings)
            tx.conn.execute("DELETE FROM records WHERE shop=?", (PLATFORM,))

        self.store.run(legacy)
        seed(self.store, "sharma")
        first = self.merchant_id("sharma")
        self.assertRegex(first, r"^merchant_[0-9a-f-]{36}$")
        seed(self.store, "sharma")
        self.assertEqual(self.merchant_id("sharma"), first)
        self.assertEqual(
            self.store.run(lambda tx: tx.get(PLATFORM, "merchants", first))["shop"], "sharma"
        )

    def test_reserved_tenant_is_not_a_shop(self):
        with self.assertRaises(ValueError):
            seed(self.store, PLATFORM)


class Demo(Base):
    def test_accept_is_firebase_only(self):
        with TestClient(main.app) as client:
            token = client.post("/api/demo-session", json={"role": "owner"}).json()["token"]
            r = client.post("/api/invites/accept", headers={"Authorization": "Bearer " + token})
        self.assertEqual(r.status_code, 404)

    def test_register_is_firebase_only(self):
        with TestClient(main.app) as client:
            token = client.post("/api/demo-session", json={"role": "owner"}).json()["token"]
            r = client.post("/api/merchants/register", headers={"Authorization": "Bearer " + token}, json={"name": "Shop"})
        self.assertEqual(r.status_code, 404)


class Api(Base):
    def setUp(self):
        super().setUp()
        self.client = TestClient(main.app)
        self.client.__enter__()
        self.addCleanup(self.client.__exit__, None, None, None)

    def session(self, role, shop="sharma", merchant=None):
        token = self.client.post("/api/demo-session", json={"shop": shop, "role": role}).json()["token"]
        headers = {"Authorization": "Bearer " + token}
        if merchant:
            headers["X-Merchant-Id"] = merchant
        return headers

    def test_admin_needs_a_merchant(self):
        admin = self.session("admin")
        r = self.client.get("/api/dashboard", headers=admin)
        self.assertEqual((r.status_code, r.json()["detail"]), (428, "Choose a merchant by merchant ID."))
        missing = "merchant_00000000-0000-4000-8000-000000000000"
        for value in (missing, "sharma", "_platform"):
            r = self.client.get("/api/dashboard", headers=admin | {"X-Merchant-Id": value})
            self.assertEqual((r.status_code, r.json()["detail"]), (404, "Merchant not found."))
        r = self.client.get("/api/dashboard", headers=self.session("admin", merchant=self.merchant_id("mehta")))
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.json()["shop"], SHOPS["mehta"])
        self.assertEqual(r.json()["user"]["role"], "admin")

    def test_admin_acts_as_owner_in_chosen_merchant(self):
        admin = self.session("admin", merchant=self.merchant_id("sharma"))
        f = self.client.post("/api/flows", headers=admin, json={"goal": "Remind overdue customers"}).json()
        r = self.client.post(f"/api/flows/{f['id']}/approve", headers=admin, json={"version": f["version"]})
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(self.client.post("/api/invoices/INV-1001/paid", headers=admin).status_code, 200)

    def test_member_header_is_ignored(self):
        owner = self.session("owner", merchant=self.merchant_id("mehta"))
        self.assertEqual(self.client.get("/api/dashboard", headers=owner).json()["shop"], SHOPS["sharma"])
        self.client.post("/api/invoices/INV-1001/paid", headers=owner)
        mehta = self.store.run(lambda tx: tx.get("mehta", "invoices", "INV-1001"))
        self.assertGreater(mehta["balance"], 0)
        self.assertEqual(self.client.get("/api/merchants", headers=owner).status_code, 403)

    def test_me(self):
        sharma = {"id": self.merchant_id("sharma"), "name": SHOPS["sharma"]}
        for role in ("owner", "staff"):
            body = self.client.get("/api/me", headers=self.session(role)).json()
            self.assertEqual((body["role"], body["merchant"]), (role, sharma))
        body = self.client.get("/api/me", headers=self.session("admin")).json()
        self.assertEqual((body["role"], body["merchant"]), ("admin", None))
        body = self.client.get("/api/me", headers=self.session("admin", merchant=sharma["id"])).json()
        self.assertEqual(body["merchant"], sharma)
        body = self.client.get("/api/me", headers=self.session("admin", merchant="merchant_x")).json()
        self.assertIsNone(body["merchant"])

    def test_owner_adds_new_item_from_order(self):
        owner = self.session("owner")
        item = {"name": " Basmati  Rice ", "pack": "10 kg bag", "supplier": "Gupta Traders", "unit_paise": 120000}
        r = self.client.post("/api/stock/new-item", headers=owner, json=item)
        self.assertEqual(r.status_code, 201, r.text)
        sku = "basmati-rice-10-kg-bag"
        self.assertEqual(r.json()["stock"], {
            "id": sku, "name": "Basmati Rice", "pack": "10 kg bag", "stock": 0, "threshold": 0,
            "created_by": "sharma-owner", "source": "order",
        })
        self.assertEqual(r.json()["offer"], {
            "id": sku + "-gupta-traders", "sku": sku, "supplier": "Gupta Traders", "unit_paise": 120000,
            "fees": 0, "lead_days": 0, "capacity": 100000, "active": True, "source": "owner",
        })
        stored = self.store.run(lambda tx: (tx.get("sharma", "stock", sku), tx.get("sharma", "offers", sku + "-gupta-traders")))
        self.assertEqual(stored, (r.json()["stock"], r.json()["offer"]))
        self.assertIsNone(self.store.run(lambda tx: tx.get("mehta", "stock", sku)))

        # A plan for the new item picks the owner's quote.
        f = self.client.post("/api/flows", headers=owner, json={"goal": "Order 50 rice packets by tomorrow"}).json()
        tomorrow = (datetime.now(ZONE).date() + timedelta(days=1)).isoformat()
        intent = {"purchase": True, "sku": sku, "quantity": 4, "mode": "buy", "deadline": tomorrow}
        r = self.client.put(f"/api/flows/{f['id']}", headers=owner, json={"version": f["version"], "intent": intent})
        self.assertEqual(r.status_code, 200, r.text)
        order = r.json()["actions"]["order"]["payload"]
        self.assertEqual((order["supplier"], order["sku"], order["total"]), ("Gupta Traders", sku, 4 * 120000))

        # Duplicates: same id, or the same name and pack in another case/spacing.
        for body in (item, item | {"name": "BASMATI rice", "pack": "10 KG  bag", "supplier": "Other"},
                     item | {"name": "Rice", "pack": "1 kg packet"}):
            with self.subTest(body=body):
                r = self.client.post("/api/stock/new-item", headers=owner, json=body)
                self.assertEqual(r.status_code, 409)
                self.assertIn("is already in the inventory. Pick it from the list.", r.json()["detail"])

    def test_new_item_roles_and_validation(self):
        item = {"name": "Tea", "pack": "250 g packet", "supplier": "Supplier T", "unit_paise": 9000}
        r = self.client.post("/api/stock/new-item", headers=self.session("staff"), json=item)
        self.assertEqual((r.status_code, r.json()["detail"]), (403, "Only the shop owner can add a new item."))
        admin = self.session("admin", merchant=self.merchant_id("mehta"))
        self.assertEqual(self.client.post("/api/stock/new-item", headers=admin, json=item).status_code, 201)
        self.assertEqual(self.store.run(lambda tx: tx.get("mehta", "stock", "tea-250-g-packet"))["stock"], 0)
        owner = self.session("owner")
        for bad in ({"name": "  "}, {"unit_paise": 0}, {"unit_paise": 100_000_001}, {"pack": "x" * 61},
                    {"supplier": ""}, {"name": "चाय", "pack": "पैकेट"}):
            with self.subTest(bad=bad):
                self.assertEqual(self.client.post("/api/stock/new-item", headers=owner, json=item | bad).status_code, 422)
        # Editing existing rows stays admin-only.
        self.assertEqual(self.client.put("/api/stock/rice-1kg", headers=owner, json={"stock": 1}).status_code, 403)

    def test_restock_is_owner_or_admin(self):
        r = self.client.post("/api/stock/rice-1kg/restock", headers=self.session("staff"))
        self.assertEqual((r.status_code, r.json()["detail"]), (403, "Only the shop owner can restock."))
        self.assertEqual(self.client.post("/api/stock/rice-1kg/restock", headers=self.session("owner")).status_code, 201)
        admin = self.session("admin", merchant=self.merchant_id("mehta"))
        r = self.client.post("/api/stock/rice-1kg/restock", headers=admin)
        self.assertEqual(r.status_code, 201)
        self.assertEqual(len(self.store.run(lambda tx: tx.items("mehta", "flows"))), 1)

    def test_every_route_requires_sign_in(self):
        # Server-side enforcement never depends on the UI: no token → 401/403 on every API route
        # except the public config and the demo-session bootstrap.
        from fastapi.routing import APIRoute

        public = {"/api/config", "/api/demo-session"}
        for route in main.app.routes:
            if not isinstance(route, APIRoute) or route.path in public or not route.path.startswith("/api/"):
                continue
            path = route.path.replace("{operation}", "approve")
            path = re.sub(r"\{[^}]+\}", "x", path)
            for method in route.methods:
                with self.subTest(method=method, path=path):
                    r = self.client.request(method, path, json={})
                    self.assertIn(r.status_code, (401, 403), r.text)

    def test_merchants_and_members(self):
        admin = self.session("admin")
        rows = self.client.get("/api/merchants", headers=admin).json()
        self.assertEqual([r["name"] for r in rows], sorted(SHOPS.values()))
        self.assertEqual({r["id"] for r in rows}, {self.merchant_id(s) for s in SHOPS})
        self.store.run(lambda tx: put_member(tx, "sharma", "u1", "a@b.c", "staff"))
        url = f"/api/merchants/{self.merchant_id('sharma')}/members"
        self.assertEqual(self.client.get(url, headers=admin).json(), [{"uid": "u1", "email": "a@b.c", "role": "staff"}])
        r = self.client.get(url, headers=self.session("staff"))
        self.assertEqual((r.status_code, r.json()["detail"]), (403, "Only the shop owner or the admin can manage this shop's team."))
        # Demo owners manage their own team too (the e2e Team page relies on it).
        self.assertEqual(self.client.get(url, headers=self.session("owner")).json()[0]["uid"], "u1")
        invites = url.replace("/members", "/invites")
        r = self.client.post(invites, headers=self.session("owner"), json={"email": "s@x.in", "role": "staff"})
        self.assertEqual((r.status_code, r.json()["role"]), (201, "staff"))
        r = self.client.post(url, headers=admin, json={"email": "a@b.c", "role": "owner"})
        self.assertEqual(r.status_code, 404)

    def test_inventory_is_admin_only_and_validated(self):
        admin = self.session("admin", merchant=self.merchant_id("sharma"))
        for role in ("owner", "staff"):
            headers = self.session(role)
            r = self.client.put("/api/stock/rice-1kg", headers=headers, json={"stock": 3})
            self.assertEqual((r.status_code, r.json()["detail"]), (403, "Only the admin can edit inventory."))
            r = self.client.post("/api/stock", headers=headers, json={
                "id": "tea-250g", "name": "Tea", "pack": "250 g", "stock": 1, "threshold": 1, "price": 1,
            })
            self.assertEqual(r.status_code, 403)
        r = self.client.put("/api/stock/rice-1kg", headers=admin, json={"stock": 3, "name": " Basmati ", "price": 0})
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual((r.json()["stock"], r.json()["name"], r.json()["price"]), (3, "Basmati", 0))
        self.assertEqual(self.store.run(lambda tx: tx.get("mehta", "stock", "rice-1kg"))["stock"], 18)
        for body in ({"stock": -1}, {"name": ""}, {"pack": "x" * 61}, {"loose": 1}, {"price": 1.5}):
            with self.subTest(body=body):
                self.assertEqual(self.client.put("/api/stock/rice-1kg", headers=admin, json=body).status_code, 422)
        self.assertEqual(self.client.put("/api/stock/rice-5kg", headers=admin, json={"loose": 4999}).status_code, 200)
        self.assertEqual(self.client.put("/api/stock/rice-5kg", headers=admin, json={"loose": 5000}).status_code, 422)
        self.assertEqual(self.client.put("/api/stock/nope", headers=admin, json={"stock": 1}).status_code, 404)

        new = {"id": "tea-250g", "name": "Tea", "pack": "250 g packet", "stock": 4, "threshold": 2, "price": 9000}
        r = self.client.post("/api/stock", headers=admin, json=new)
        self.assertEqual((r.status_code, r.json()), (201, new))
        self.assertEqual(self.client.post("/api/stock", headers=admin, json=new).status_code, 409)
        bag = new | {"id": "dal-5kg", "loose_unit": "kg", "pack_size": 5000}
        r = self.client.post("/api/stock", headers=admin, json=bag)
        self.assertEqual((r.status_code, r.json()), (201, bag | {"loose": 0}))
        for body in (
            new | {"id": "Bad SKU"},
            new | {"id": "x1", "loose_unit": "kg"},
            new | {"id": "x2", "pack_size": 5},
            new | {"id": "x3", "loose_unit": "g", "pack_size": 5},
            new | {"id": "x4", "pack_size": 0, "loose_unit": "kg"},
        ):
            with self.subTest(body=body):
                self.assertEqual(self.client.post("/api/stock", headers=admin, json=body).status_code, 422)


class Firebase(Base):
    def setUp(self):
        super().setUp()
        seed(self.store, "sharma")
        p = patch.object(main, "CLOUD", True)
        p.start()
        self.addCleanup(p.stop)

    def verify(self, claims):
        with patch("firebase_admin.auth.verify_id_token", return_value=claims):
            return main.verify("token")

    def test_admin_claim(self):
        u = self.verify({"uid": "a1", "email": "admin@x.in", "role": "admin"})
        self.assertEqual(
            u, {"uid": "a1", "email": "admin@x.in", "email_verified": False, "role": "admin", "shop": None}
        )

    def test_merchant_claim(self):
        merchant_id = self.merchant_id("sharma")
        self.store.run(lambda tx: put_member(tx, "sharma", "o1", "o@x.in", "owner"))
        u = self.verify({"uid": "o1", "email": "o@x.in", "merchant": merchant_id})
        self.assertEqual((u["role"], u["shop"]), ("owner", "sharma"))
        # A claim for a merchant the user is not a member of grants nothing.
        with self.assertRaises(HTTPException) as e:
            self.verify({"uid": "o2", "email": "s@x.in", "merchant": merchant_id})
        self.assertEqual(e.exception.status_code, 403)

    def test_password_sign_in_needs_second_factor(self):
        admin = {"uid": "a1", "email": "admin@x.in", "role": "admin"}
        with self.assertRaises(HTTPException) as e:
            self.verify(admin | {"firebase": {"sign_in_provider": "password"}})
        self.assertEqual(e.exception.status_code, 403)
        self.assertEqual(
            e.exception.detail,
            "Two-step verification is required. Add your mobile number to finish signing in.",
        )
        self.assertEqual(e.exception.headers, {"X-Auth-Required": "second-factor"})
        for signed_in in (
            {"sign_in_provider": "password", "sign_in_second_factor": "phone"},
            {"sign_in_provider": "google.com"},
        ):
            with self.subTest(signed_in=signed_in):
                self.assertEqual(self.verify(admin | {"firebase": signed_in})["role"], "admin")

    def test_password_2fa_off_lets_password_sign_ins_through(self):
        admin = {"uid": "a1", "email": "admin@x.in", "role": "admin"}
        with patch.object(main, "PASSWORD_2FA", "off"):
            u = self.verify(admin | {"firebase": {"sign_in_provider": "password"}})
        self.assertEqual(u["role"], "admin")

    def test_second_factor_header_reaches_the_client(self):
        with (
            patch("firebase_admin.auth.verify_id_token", return_value={
                "uid": "a1", "email": "admin@x.in", "role": "admin",
                "firebase": {"sign_in_provider": "password"},
            }),
            TestClient(main.app) as client,
        ):
            r = client.get("/api/me", headers={"Authorization": "Bearer t"})
        self.assertEqual(r.status_code, 403)
        self.assertEqual(r.headers["x-auth-required"], "second-factor")

    def api(self, claims):
        """A TestClient where every bearer token verifies to these Firebase claims."""
        self.claims = {"firebase": {"sign_in_provider": "google.com"}} | claims
        self.set_claims = []
        for p in (
            patch("firebase_admin.auth.verify_id_token", side_effect=lambda *a, **k: self.claims),
            patch("firebase_admin.auth.get_user", side_effect=lambda uid: type("U", (), {
                "custom_claims": self.set_claims[-1][1] if self.set_claims else {"x": 1},
            })()),
            patch("firebase_admin.auth.set_custom_user_claims", side_effect=lambda uid, c: self.set_claims.append((uid, c))),
        ):
            p.start()
            self.addCleanup(p.stop)
        client = TestClient(main.app)
        client.__enter__()
        self.addCleanup(client.__exit__, None, None, None)
        return client

    def test_me_without_access(self):
        client = self.api({"uid": "n1", "email": "new@x.in"})
        r = client.get("/api/me", headers={"Authorization": "Bearer t"})
        self.assertEqual(r.json(), {"uid": "n1", "email": "new@x.in", "role": None, "merchant": None})
        r = client.get("/api/dashboard", headers={"Authorization": "Bearer t"})
        self.assertEqual(r.status_code, 403)

    def test_register_new_shop(self):
        client = self.api({"uid": "n1", "email": "new@x.in"})
        auth = {"Authorization": "Bearer t"}
        self.assertEqual(client.post("/api/merchants/register", headers=auth, json={"name": "x"}).status_code, 422)
        r = client.post("/api/merchants/register", headers=auth, json={"name": "  Gupta   General Store "})
        self.assertEqual(r.status_code, 201, r.text)
        merchant = r.json()["merchant"]
        self.assertRegex(merchant["id"], r"^merchant_[0-9a-f-]{36}$")
        self.assertEqual(merchant["name"], "Gupta General Store")
        shop = merchant["id"]  # the merchant id is the tenant key
        rows = self.store.run(lambda tx: (
            tx.get(shop, "settings", "shop"), tx.items(shop, "stock"), tx.items(shop, "offers"),
            tx.items(shop, "invoices"), tx.get(shop, "members", "n1"),
        ))
        settings, stock, offers, invoices, member = rows
        self.assertEqual((settings["name"], settings["merchant_id"]), (merchant["name"], shop))
        self.assertEqual(len(stock), 6)
        self.assertTrue(all("price" in s for s in stock))
        self.assertEqual(len(offers), 18)
        self.assertEqual(invoices, [])
        self.assertEqual(member, {"uid": "n1", "email": "new@x.in", "role": "owner"})
        self.assertEqual(self.set_claims, [("n1", {"x": 1, "merchant": shop})])
        self.assertIn(merchant, self.store.run(merchants_of))
        # A second request with the same (stale) token must not create another shop.
        r = client.post("/api/merchants/register", headers=auth, json={"name": "Double click"})
        self.assertEqual(r.status_code, 409)
        self.assertEqual(len(self.set_claims), 1)
        # After the token refresh the user is the owner of the new merchant, and cannot register again.
        self.claims |= {"merchant": shop}
        self.assertEqual(client.get("/api/me", headers=auth).json()["merchant"], merchant)
        self.assertEqual(client.get("/api/me", headers=auth).json()["role"], "owner")
        r = client.post("/api/merchants/register", headers=auth, json={"name": "Second shop"})
        self.assertEqual((r.status_code, r.json()["detail"]), (409, "You already belong to a merchant."))

    ADMIN = {"uid": "a1", "email": "admin@x.in", "role": "admin"}
    GUEST = {"uid": "g1", "email": "Guest@X.in", "email_verified": True}

    def as_(self, claims):
        self.claims = {"firebase": {"sign_in_provider": "google.com"}} | claims
        return {"Authorization": "Bearer t"}

    def invite(self, client, email="guest@x.in", role="staff", merchant_id=None):
        url = f"/api/merchants/{merchant_id or self.merchant_id('sharma')}/invites"
        return client.post(url, headers=self.as_(self.ADMIN), json={"email": email, "role": role})

    TEAM_ONLY = "Only the shop owner or the admin can manage this shop's team."

    def test_admin_invites_and_staff_cannot(self):
        client = self.api(self.ADMIN)
        url = f"/api/merchants/{self.merchant_id('sharma')}/invites"
        self.store.run(lambda tx: put_member(tx, "sharma", "s1", "s@x.in", "staff"))
        staff_claims = {"uid": "s1", "email": "s@x.in", "merchant": self.merchant_id("sharma")}
        r = client.post(url, headers=self.as_(staff_claims), json={"email": "a@b.in", "role": "staff"})
        self.assertEqual((r.status_code, r.json()["detail"]), (403, self.TEAM_ONLY))
        self.assertEqual(client.get(url, headers=self.as_(staff_claims)).status_code, 403)
        members = url.replace("/invites", "/members")
        self.assertEqual(client.get(members, headers=self.as_(staff_claims)).status_code, 403)
        r = self.invite(client, " Guest@X.in ")
        self.assertEqual(r.status_code, 201, r.text)
        invite = r.json()
        self.assertEqual(
            {k: invite[k] for k in ("email", "merchant", "role", "status", "invited_by")},
            {"email": "guest@x.in", "merchant": self.merchant_id("sharma"), "role": "staff",
             "status": "pending", "invited_by": "a1"},
        )
        self.assertRegex(invite["id"], r"^[0-9a-f]{32}$")
        self.assertEqual(
            datetime.fromisoformat(invite["expires"]) - datetime.fromisoformat(invite["created"]),
            timedelta(days=7),
        )
        self.assertEqual(client.delete(f"{url}/{invite['id']}", headers=self.as_(staff_claims)).status_code, 403)
        self.assertEqual(client.get(url, headers=self.as_(self.ADMIN)).json(), [invite])
        r = client.delete(f"{url}/{invite['id']}", headers=self.as_(self.ADMIN))
        self.assertEqual((r.status_code, r.json()["status"]), (200, "revoked"))
        missing = "merchant_00000000-0000-4000-8000-000000000000"
        self.assertEqual(self.invite(client, merchant_id=missing).status_code, 404)
        self.assertEqual(self.invite(client, "not-an-email").status_code, 422)

    def test_owner_manages_own_team(self):
        client = self.api(self.ADMIN)
        seed(self.store, "mehta")
        sharma, mehta = self.merchant_id("sharma"), self.merchant_id("mehta")
        self.store.run(lambda tx: put_member(tx, "sharma", "o1", "o@x.in", "owner"))
        owner = {"uid": "o1", "email": "o@x.in", "merchant": sharma}
        url = f"/api/merchants/{sharma}"
        r = client.get(url + "/members", headers=self.as_(owner))
        self.assertEqual(r.json(), [{"uid": "o1", "email": "o@x.in", "role": "owner"}])
        r = client.post(url + "/invites", headers=self.as_(owner), json={"email": "new@x.in", "role": "staff"})
        self.assertEqual(r.status_code, 201, r.text)
        invite = r.json()
        self.assertEqual((invite["role"], invite["invited_by"], invite["merchant"]), ("staff", "o1", sharma))
        self.assertEqual([i["id"] for i in client.get(url + "/invites", headers=self.as_(owner)).json()], [invite["id"]])
        r = client.post(url + "/invites", headers=self.as_(owner), json={"email": "boss@x.in", "role": "owner"})
        self.assertEqual((r.status_code, r.json()["detail"]), (403, "Only the admin can invite another owner."))
        r = client.delete(f"{url}/invites/{invite['id']}", headers=self.as_(owner))
        self.assertEqual((r.status_code, r.json()["status"]), (200, "revoked"))
        # Direct add stays admin-only.
        r = client.post(url + "/members", headers=self.as_(owner), json={"email": "new@x.in", "role": "staff"})
        self.assertEqual(r.status_code, 403)
        # Another merchant, real or not, gets the same 403.
        unknown = "merchant_00000000-0000-4000-8000-000000000000"
        for other in (mehta, unknown):
            base = f"/api/merchants/{other}"
            with self.subTest(other=other):
                for method, path, body in (
                    ("GET", "/members", None),
                    ("GET", "/invites", None),
                    ("POST", "/invites", {"email": "x@x.in", "role": "staff"}),
                    ("DELETE", f"/invites/{invite['id']}", None),
                ):
                    r = client.request(method, base + path, headers=self.as_(owner), json=body)
                    self.assertEqual((r.status_code, r.json()["detail"]), (403, self.TEAM_ONLY))
        self.assertEqual(self.store.run(lambda tx: tx.items("mehta", "members")), [])
        # The admin is unchanged: owner invites anywhere, unknown merchant 404.
        self.assertEqual(self.invite(client, "boss@x.in", "owner", mehta).status_code, 201)
        self.assertEqual(client.get(f"/api/merchants/{unknown}/invites", headers=self.as_(self.ADMIN)).status_code, 404)

    def test_member_cannot_be_invited_again(self):
        client = self.api(self.ADMIN)
        self.store.run(lambda tx: put_member(tx, "sharma", "o1", "Owner@X.in", "owner"))
        r = self.invite(client, "owner@x.in")
        self.assertEqual((r.status_code, r.json()["detail"]), (409, "owner@x.in is already a member of Sharma Kirana Store."))

    def test_reinvite_revokes_older(self):
        client = self.api(self.ADMIN)
        first = self.invite(client).json()
        second = self.invite(client, role="owner").json()
        rows = client.get(f"/api/merchants/{self.merchant_id('sharma')}/invites", headers=self.as_(self.ADMIN)).json()
        self.assertEqual([(r["id"], r["status"]) for r in rows], [(second["id"], "pending"), (first["id"], "revoked")])

    def test_accept(self):
        client = self.api(self.ADMIN)
        invite = self.invite(client, role="owner").json()
        r = client.post("/api/invites/accept", headers=self.as_(self.GUEST))
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json(), {"merchant": {"id": self.merchant_id("sharma"), "name": SHOPS["sharma"]}, "role": "owner"})
        member = self.store.run(lambda tx: tx.get("sharma", "members", "g1"))
        self.assertEqual(member, {"uid": "g1", "email": "Guest@X.in", "role": "owner"})
        self.assertEqual(self.set_claims, [("g1", {"x": 1, "merchant": self.merchant_id("sharma")})])
        stored = self.store.run(lambda tx: tx.get(PLATFORM, "invites", invite["id"]))
        self.assertEqual((stored["status"], stored["accepted_by"]), ("accepted", "g1"))
        self.assertIn("accepted_at", stored)
        # Even with the old token (no merchant claim yet), a second accept is refused.
        r = client.post("/api/invites/accept", headers=self.as_(self.GUEST))
        self.assertEqual((r.status_code, r.json()["detail"]), (409, "You already belong to a merchant."))
        url = f"/api/merchants/{self.merchant_id('sharma')}/invites/{invite['id']}"
        self.assertEqual(client.delete(url, headers=self.as_(self.ADMIN)).status_code, 409)

    def test_accept_refusals(self):
        client = self.api(self.ADMIN)
        accept = lambda claims: client.post("/api/invites/accept", headers=self.as_(claims))
        self.invite(client)
        r = accept(self.GUEST | {"email_verified": False})
        self.assertEqual((r.status_code, r.json()["detail"]), (403, "Verify your email first."))
        r = accept(self.GUEST | {"email": "other@x.in"})
        self.assertEqual((r.status_code, r.json()["detail"]), (404, "No invitation for other@x.in. Ask the admin to invite you."))
        r = accept(self.ADMIN | {"email_verified": True, "email": "guest@x.in"})
        self.assertEqual(r.status_code, 409)
        with patch.object(main, "now", lambda: datetime.now(ZONE) + timedelta(days=8)):
            self.assertEqual(accept(self.GUEST).status_code, 404)
            rows = client.get(f"/api/merchants/{self.merchant_id('sharma')}/invites", headers=self.as_(self.ADMIN)).json()
            self.assertEqual(rows[0]["status"], "expired")
        invite = self.invite(client).json()
        client.delete(f"/api/merchants/{self.merchant_id('sharma')}/invites/{invite['id']}", headers=self.as_(self.ADMIN))
        self.assertEqual(accept(self.GUEST).status_code, 404)
        self.assertEqual(self.set_claims, [])

    def test_admin_cannot_register(self):
        client = self.api({"uid": "a1", "email": "a@x.in", "role": "admin"})
        r = client.post("/api/merchants/register", headers={"Authorization": "Bearer t"}, json={"name": "Shop"})
        self.assertEqual(r.status_code, 409)
        self.assertEqual(self.set_claims, [])

    def test_no_claims(self):
        for claims in ({}, {"shop_id": "sharma"}, {"merchant": "_platform"}):
            with self.subTest(claims=claims), self.assertRaises(HTTPException) as e:
                self.verify({"uid": "n1", "email": "new@x.in"} | claims)
            self.assertEqual(e.exception.status_code, 403)
            self.assertEqual(
                e.exception.detail, "No access yet. Ask the admin to add new@x.in to a merchant."
            )


if __name__ == "__main__":
    unittest.main()
