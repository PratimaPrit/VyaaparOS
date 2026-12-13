import re
import uuid
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

ZONE = ZoneInfo("Asia/Kolkata")
SHOPS = {"sharma": "Sharma Kirana Store", "mehta": "Mehta Wholesale"}
PRODUCTS = [
    ("rice-1kg", "Rice", "1 kg packet", 18, 35, 17000),
    ("rice-5kg", "Rice", "5 kg bag", 8, 10, 75000),
    ("atta-5kg", "Wheat flour", "5 kg bag", 42, 20, 24500),
    ("dal-1kg", "Toor dal", "1 kg packet", 26, 15, 13500),
    ("oil-1l", "Sunflower oil", "1 L bottle", 12, 20, 14500),
    ("sugar-1kg", "Sugar", "1 kg packet", 36, 20, 4800),
]
CUSTOMERS = [
    "Anita Verma",
    "Rajesh Patel",
    "Meera Singh",
    "Ravi Gupta",
    "Nisha Shah",
    "Vikram Sethi",
    "Rekha Joshi",
    "Arjun Rao",
    "Neha Das",
    "Amit Jain",
    "Suman Roy",
    "Rohit Malik",
]


# Platform registry: tenant "_platform", kind "merchants", id = public merchant id.
PLATFORM = "_platform"
MERCHANT_ID = re.compile(r"^merchant_[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$")


def new_merchant_id():
    return f"merchant_{uuid.uuid4()}"


def merchant(tx, merchant_id):
    """The registry entry {"id", "shop", "name"} for a merchant id, or None."""
    if not isinstance(merchant_id, str) or not MERCHANT_ID.match(merchant_id):
        return None
    entry = tx.get(PLATFORM, "merchants", merchant_id)
    shop = entry and entry.get("shop")
    # Reserved tenants ("_" prefix) are never a merchant's shop.
    if not isinstance(shop, str) or not shop or shop.startswith("_") or "/" in shop:
        return None
    return entry


def merchants(tx):
    rows = tx.items(PLATFORM, "merchants")
    return sorted(
        ({"id": r["id"], "name": r["name"]} for r in rows),
        key=lambda r: (r["name"].lower(), r["id"]),
    )


def put_member(tx, shop, uid, email, role):
    member = {"uid": uid, "email": email, "role": role}
    tx.put(shop, "members", uid, member)
    return member


SELLING_PRICES = {sku: price for sku, *_, price in PRODUCTS}
# Bags the shop opens and sells loose: selling unit and grams (or ml) per sealed pack.
LOOSE = {"rice-5kg": ("kg", 5000), "atta-5kg": ("kg", 5000)}


def loose_fields(sku):
    if sku not in LOOSE:
        return {}
    unit, size = LOOSE[sku]
    return {"loose_unit": unit, "pack_size": size, "loose": 0}


def now():
    return datetime.now(ZONE)


# Historical demo sale prices and quantities are independent of current supplier quotes.
SALE_ITEMS = [
    ("Rice", "1 kg packet", 17000),
    ("Wheat flour", "5 kg bag", 24500),
    ("Toor dal", "1 kg packet", 13500),
    ("Sunflower oil", "1 L bottle", 14500),
]
DEMO_BASKETS = [
    (0, 1, 1, 6),
    (3, 2, 0, 3),
    (0, 2, 3, 5),
    (4, 4, 0, 1),
    (5, 3, 3, 0),
    (0, 6, 2, 3),
    (3, 4, 0, 6),
    (3, 5, 6, 0),
    (4, 6, 0, 4),
    (6, 6, 1, 2),
    (3, 6, 4, 4),
    (5, 6, 5, 2),
]


def sample_sale(index, due, seller):
    return {
        "issued": (date.fromisoformat(due) - timedelta(days=14)).isoformat(),
        "seller": seller,
        "sample": True,
        "items": [
            {"description": name, "pack": pack, "unit_paise": price, "quantity": qty}
            for (name, pack, price), qty in zip(
                SALE_ITEMS, DEMO_BASKETS[index], strict=True
            )
            if qty
        ],
    }


def seed(store, shop, clock=now, name=None, merchant_id=None, samples=True):
    """Create a shop with the demo catalog (and, with samples, demo customers and invoices), or
    backfill an existing one. name and merchant_id default to the demo name and a new random id;
    the options only apply when the shop is created."""
    if shop.startswith("_") or "/" in shop:
        raise ValueError(f"{shop!r} is a reserved tenant key.")

    def load(tx):
        settings = tx.get(shop, "settings", "shop")
        if settings:
            # Read before any write (Firestore transactions require it).
            stock_rows = tx.items(shop, "stock")
            merchant_id = settings.get("merchant_id") or new_merchant_id()
            entry = tx.get(PLATFORM, "merchants", merchant_id)
            original = (
                {i["id"]: i for i in tx.items(shop, "invoices")}
                if shop in SHOPS and not settings.get("sample_sales_version")
                else None
            )
            registered = {"id": merchant_id, "shop": shop, "name": settings["name"]}
            if entry != registered:
                tx.put(PLATFORM, "merchants", merchant_id, registered)
            if settings.get("merchant_id") != merchant_id:
                settings = settings | {"merchant_id": merchant_id}
                tx.put(shop, "settings", "shop", settings)
            if original is not None:
                for index, name in enumerate(CUSTOMERS):
                    row = original.get(f"INV-{1001 + index}")
                    # Enrich only the original demo fixture shape. Preserve payments and real sales.
                    if (
                        row
                        and set(row) == {"id", "name", "customer", "due", "balance"}
                        and row["name"] == name
                        and row["customer"] == f"C-{index + 1:02}"
                        and 0 <= row["balance"] <= (1250 + 185 * index) * 100
                    ):
                        tx.put(
                            shop,
                            "invoices",
                            row["id"],
                            row | sample_sale(index, row["due"], settings["name"]),
                        )
                tx.put(shop, "settings", "shop", settings | {"sample_sales_version": 1})
            # Backfill demo SKUs only: selling prices for bills and loose-sale fields for bags.
            for row in stock_rows:
                patch = {}
                if "price" not in row and row["id"] in SELLING_PRICES:
                    patch["price"] = SELLING_PRICES[row["id"]]
                if "pack_size" not in row:
                    patch |= loose_fields(row["id"])
                if patch:
                    tx.put(shop, "stock", row["id"], row | patch)
            return
        merchant_id = new_id
        tx.put(
            shop,
            "settings",
            "shop",
            {
                "name": shop_name,
                "timezone": "Asia/Kolkata",
                "sample_sales_version": 1,
                "merchant_id": merchant_id,
            },
        )
        tx.put(PLATFORM, "merchants", merchant_id, {"id": merchant_id, "shop": shop, "name": shop_name})
        for sku, name, pack, stock, threshold, price in PRODUCTS:
            tx.put(
                shop,
                "stock",
                sku,
                {
                    "id": sku,
                    "name": name,
                    "pack": pack,
                    "stock": stock,
                    "threshold": threshold,
                    "price": price,
                    **loose_fields(sku),
                },
            )
            for code, supplier, delta, days in [
                ("B", "Supplier B", 0, 1),
                ("A", "Supplier A", 1200, 1),
                ("C", "Supplier C", -800, 3),
            ]:
                key = sku + "-" + code
                tx.put(
                    shop,
                    "offers",
                    key,
                    {
                        "id": key,
                        "sku": sku,
                        "supplier": supplier,
                        "unit_paise": price + delta,
                        "fees": 0,
                        "lead_days": days,
                        "capacity": 500,
                        "active": True,
                    },
                )
        for i, name in enumerate(CUSTOMERS if samples else ()):
            key = f"INV-{1001 + i}"
            due = (clock().date() - timedelta(days=i + 1)).isoformat()
            tx.put(
                shop,
                "invoices",
                key,
                {
                    "id": key,
                    "customer": f"C-{i + 1:02}",
                    "name": name,
                    "due": due,
                    **sample_sale(i, due, shop_name),
                    "balance": (1250 + 185 * i) * 100,
                },
            )

    shop_name = name or SHOPS.get(shop, shop)
    new_id = merchant_id or new_merchant_id()
    store.run(load)
