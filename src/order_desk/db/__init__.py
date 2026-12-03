"""Relational persistence (Phase 12).

One schema, portable across SQLite (the zero-infrastructure default) and
Postgres (the production target), behind the same store Protocols the
in-memory implementations satisfy. DATABASE_URL selects the database.
"""
