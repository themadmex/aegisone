"""Atomic, cross-process TTL counters for django-ratelimit's add/incr/get protocol."""

from django.core.cache.backends.base import BaseCache
from django.db import connections


class PostgresCounters(BaseCache):
    def __init__(self, location, params):
        super().__init__(params)

    def add(self, key, value, timeout, version=None):
        with connections["limits"].cursor() as cursor:
            cursor.execute("""
                INSERT INTO rate_counters AS c (bucket, hits, expires)
                VALUES (%s, %s, statement_timestamp() + %s * interval '1 second')
                ON CONFLICT (bucket) DO UPDATE SET hits=EXCLUDED.hits, expires=EXCLUDED.expires
                WHERE c.expires <= statement_timestamp()
                RETURNING hits
            """, [self.make_key(key, version), value, timeout])
            added = cursor.fetchone() is not None
            if added:
                # Bounded cleanup using the expiry index. Never wait on active counters.
                cursor.execute("""
                    DELETE FROM rate_counters WHERE bucket IN (
                        SELECT bucket FROM rate_counters WHERE expires <= statement_timestamp()
                        ORDER BY expires LIMIT 32 FOR UPDATE SKIP LOCKED
                    )
                """)
            return added

    def incr(self, key, delta=1, version=None):
        with connections["limits"].cursor() as cursor:
            cursor.execute("""
                UPDATE rate_counters SET hits=hits+%s
                WHERE bucket=%s AND expires > statement_timestamp() RETURNING hits
            """, [delta, self.make_key(key, version)])
            row = cursor.fetchone()
            if not row:
                raise ValueError("Counter expired")
            return row[0]

    def get(self, key, default=None, version=None):
        with connections["limits"].cursor() as cursor:
            cursor.execute("""
                SELECT hits FROM rate_counters WHERE bucket=%s AND expires > statement_timestamp()
            """, [self.make_key(key, version)])
            row = cursor.fetchone()
            return row[0] if row else default
