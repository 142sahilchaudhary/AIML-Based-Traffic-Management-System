"""CLI script to initialize MongoDB collections, indexes, and default seed documents.

Usage:
    python3 -m database.init_db
"""

from __future__ import annotations

import sys
from pathlib import Path

# Ensure project root is importable when executed directly
ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from config import Config, mask_stream_url
from database import ensure_indexes_and_seed, get_db_status, init_db


def main() -> int:
    if not Config.MONGODB_URI:
        print("ERROR: MONGODB_URI is not set.")
        print("Copy .env.example to .env and configure MONGODB_URI and MONGODB_DATABASE.")
        return 1

    print(
        f"Initializing MongoDB database '{Config.MONGODB_DATABASE}' "
        f"at {mask_stream_url(Config.MONGODB_URI)} ..."
    )
    ok, err = init_db(Config.MONGODB_URI, Config.MONGODB_DATABASE)
    if not ok:
        print(f"ERROR connecting to MongoDB: {err}")
        return 1

    ok, err = ensure_indexes_and_seed()
    if not ok:
        print(f"ERROR initializing collections/indexes/seeds: {err}")
        return 1

    status = get_db_status()
    print(f"SUCCESS: Connected to '{status['database']}' ({status['dialect']})")
    print(f"Collections ready ({len(status['collections'])}): {', '.join(status['collections'])}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
