import asyncio
import hashlib
import os
import secrets
import sys

import asyncpg
from dotenv import load_dotenv


def generate_api_key() -> tuple[str, str]:
    raw_key = f"sk-gw-{secrets.token_urlsafe(32)}"
    key_hash = hashlib.sha256(raw_key.encode("utf-8")).hexdigest()
    return raw_key, key_hash

async def main() -> None:
    load_dotenv()
    user = os.getenv("POSTGRES_USER", "aegis")
    password = os.getenv("POSTGRES_PASSWORD")
    db = os.getenv("POSTGRES_DB", "aegis")

    dsn = f"postgresql://{user}:{password}@localhost:5432/{db}"

    owner_name = sys.argv[1] if len(sys.argv) > 1 else "local-dev"
    rate_limit_rpm = int(sys.argv[2]) if len(sys.argv) > 2 else 20

    raw_key, key_hash = generate_api_key()

    conn = await asyncpg.connect(dsn)
    try:
        row = await conn.fetchrow(
            """
            INSERT INTO api_keys (key_hash, owner_name, rate_limit_rpm)
            VALUES ($1, $2, $3)
            RETURNING id, created_at
            """,
            key_hash,
            owner_name,
            rate_limit_rpm,
        )

        print(f"ID:         {row['id']}")
        print(f"Owner:      {owner_name}")
        print(f"Created at: {row['created_at']}")
        print(f"API key:    {raw_key}")
        print("Sve this key now. It won't be shown again.")
    finally:
        await conn.close()

if __name__ == "__main__":
    asyncio.run(main())
