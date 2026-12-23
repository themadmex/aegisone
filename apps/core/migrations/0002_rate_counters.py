from django.db import migrations


class Migration(migrations.Migration):
    dependencies = [("core", "0001_initial"), ("workspaces", "0002_row_level_security")]
    # 0002_row_level_security sets default privileges for runtime tables.
    # Global quota buckets contain only hashed keys, counts and expiration times.
    operations = [
        migrations.RunSQL(
            """
            CREATE TABLE rate_counters (
                bucket varchar(255) PRIMARY KEY,
                hits bigint NOT NULL,
                expires timestamptz NOT NULL
            );
            CREATE INDEX rate_counters_expiry ON rate_counters(expires);
            """,
            "DROP TABLE rate_counters;",
        )
    ]
