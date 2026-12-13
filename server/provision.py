"""Grant Firebase accounts access: the platform admin, merchant members, and local emulator accounts.

Works against the configured store (STORE=sqlite locally, Firestore in the cloud) and seeds the
demo shops first, so every merchant has its merchant id. Every subcommand is idempotent.
"""

import argparse
import json
import os
import sys
import urllib.request
from pathlib import Path

from .seed import SHOPS, merchant, put_member, seed

# Local accounts and the phone number of their pre-enrolled second factor (two-step verification).
LOCAL_ADMIN = ("admin@vyapaar.local", "+919800000001")
LOCAL_MEMBERS = [
    ("sharma", "owner@sharma.local", "owner", "+919800000002"),
    ("sharma", "staff@sharma.local", "staff", "+919800000003"),
    ("mehta", "owner@mehta.local", "owner", "+919800000004"),
]


def open_store():
    kind = os.environ.get("STORE", "firestore").strip().lower()
    if kind == "sqlite":
        from .store import SQLiteStore

        root = Path(__file__).resolve().parents[1]
        return SQLiteStore(Path(os.getenv("DATA_DIR", str(root / ".data"))) / "shops.sqlite")
    if kind == "firestore":
        from .store import FirestoreStore

        return FirestoreStore()
    raise SystemExit("STORE must be sqlite or firestore.")


def account(auth, email, password=None):
    """The Firebase user for an email; with a password, create it or reset its password."""
    try:
        user = auth.get_user_by_email(email)
    except auth.UserNotFoundError:
        if password is None:
            raise SystemExit(f"No account with {email}. Ask them to sign in once first.")
        return auth.create_user(email=email, password=password, email_verified=True)
    if password is not None:
        user = auth.update_user(user.uid, password=password, email_verified=True)
    return user


def emulator(method, body):
    """Call the Auth Emulator's Identity Toolkit REST API as the project owner."""
    host = os.environ["FIREBASE_AUTH_EMULATOR_HOST"]
    project = os.environ["GOOGLE_CLOUD_PROJECT"]
    request = urllib.request.Request(
        f"http://{host}/identitytoolkit.googleapis.com/v1/projects/{project}/accounts:{method}",
        data=json.dumps(body).encode(),
        headers={"Authorization": "Bearer owner", "Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(request, timeout=10) as response:
        return json.load(response)


def enroll_phone(user, phone):
    """Pre-enroll one SMS second factor (emulator only); leaves an identical enrollment untouched."""
    found = emulator("lookup", {"localId": [user.uid]}).get("users") or [{}]
    if [f.get("phoneInfo") for f in found[0].get("mfaInfo", [])] != [phone]:
        emulator("update", {
            "localId": user.uid,
            "mfa": {"enrollments": [{"mfaEnrollmentId": "mobile", "phoneInfo": phone, "displayName": "Mobile"}]},
        })
    print(f"{user.email}: two-step verification number {phone}")


def claims(user):
    return {k: v for k, v in (user.custom_claims or {}).items() if k != "shop_id"}


def grant_admin(auth, user):
    auth.set_custom_user_claims(user.uid, claims(user) | {"role": "admin"})
    print(f"{user.email}: admin")


def grant_member(auth, store, merchant_id, user, role):
    entry = store.run(lambda tx: merchant(tx, merchant_id))
    if entry is None:
        raise SystemExit(f"Merchant {merchant_id} not found.")
    store.run(lambda tx: put_member(tx, entry["shop"], user.uid, user.email, role))
    auth.set_custom_user_claims(user.uid, claims(user) | {"merchant": merchant_id})
    print(f"{user.email}: {role} of {entry['name']} ({merchant_id})")


def main(argv=None):
    parser = argparse.ArgumentParser(prog="python -m server.provision")
    sub = parser.add_subparsers(dest="command", required=True)
    local = sub.add_parser("local-accounts", help="create the local emulator accounts")
    local.add_argument("--password", required=True)
    grant = sub.add_parser("admin", help="make an existing account the platform admin")
    grant.add_argument("email")
    member = sub.add_parser("member", help="add an existing account to a merchant")
    member.add_argument("merchant_id")
    member.add_argument("email")
    member.add_argument("role", choices=["owner", "staff"])
    args = parser.parse_args(argv)

    if args.command == "local-accounts" and not os.environ.get("FIREBASE_AUTH_EMULATOR_HOST"):
        raise SystemExit("local-accounts only runs against the Auth Emulator. Set FIREBASE_AUTH_EMULATOR_HOST.")
    if args.command == "local-accounts" and len(args.password) < 6:
        raise SystemExit("Firebase passwords need at least 6 characters.")

    import firebase_admin
    from firebase_admin import auth

    if not firebase_admin._apps:
        project = os.environ.get("GOOGLE_CLOUD_PROJECT")
        firebase_admin.initialize_app(options={"projectId": project} if project else None)
    store = open_store()
    for shop in SHOPS:
        seed(store, shop)
    ids = {
        shop: store.run(lambda tx, shop=shop: tx.get(shop, "settings", "shop"))["merchant_id"]
        for shop in SHOPS
    }

    if args.command == "admin":
        grant_admin(auth, account(auth, args.email))
    elif args.command == "member":
        grant_member(auth, store, args.merchant_id, account(auth, args.email), args.role)
    else:
        email, phone = LOCAL_ADMIN
        user = account(auth, email, args.password)
        grant_admin(auth, user)
        enroll_phone(user, phone)
        for shop, email, role, phone in LOCAL_MEMBERS:
            user = account(auth, email, args.password)
            grant_member(auth, store, ids[shop], user, role)
            enroll_phone(user, phone)
    for shop, merchant_id in ids.items():
        print(f"merchant {merchant_id}: {SHOPS[shop]}", file=sys.stderr)


if __name__ == "__main__":
    main()
