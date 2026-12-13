"""Provision catalog fixtures and an existing Firebase user in a specified shop."""

import argparse

import firebase_admin
from firebase_admin import auth

from .seed import SHOPS, seed
from .store import FirestoreStore


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("shop", choices=SHOPS)
    parser.add_argument("uid")
    parser.add_argument("role", choices=["owner", "staff"])
    args = parser.parse_args()
    firebase_admin.initialize_app()
    user = auth.get_user(args.uid)
    db = FirestoreStore()
    seed(db, args.shop)
    db.run(lambda t: t.put(args.shop, "members", args.uid, {"role": args.role}))
    auth.set_custom_user_claims(
        args.uid, {**(user.custom_claims or {}), "shop_id": args.shop}
    )


if __name__ == "__main__":
    main()
