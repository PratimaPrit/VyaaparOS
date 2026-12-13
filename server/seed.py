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


def seed(store, shop, clock=now):
    def load(tx):
        settings = tx.get(shop, "settings", "shop")
        if settings:
            if shop in SHOPS and not settings.get("sample_sales_version"):
                original = {i["id"]: i for i in tx.items(shop, "invoices")}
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
            return
        tx.put(
            shop,
            "settings",
            "shop",
            {
                "name": SHOPS.get(shop, shop),
                "timezone": "Asia/Kolkata",
                "sample_sales_version": 1,
            },
        )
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
        for i, name in enumerate(CUSTOMERS):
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
                    **sample_sale(i, due, SHOPS.get(shop, shop)),
                    "balance": (1250 + 185 * i) * 100,
                },
            )

    store.run(load)
