"""Shared schema migration and visibility rules for the manager plan catalog."""
from __future__ import annotations


def ensure_plan_catalog_schema(conn):
    """Additive, fail-closed migration for representative plan ownership."""
    migrations = (
        ("orders", "representative_id", "INTEGER"),
        ("orders", "representative_plan_id", "INTEGER"),
        ("users", "representative_id", "INTEGER"),
        ("accounts", "representative_id", "INTEGER"),
        ("plans", "catalog_owner_representative_id", "INTEGER"),
        ("plans", "show_description", "INTEGER NOT NULL DEFAULT 1 CHECK(show_description IN (0,1))"),
    )
    for table, column, definition in migrations:
        columns = {row[1] for row in conn.execute(f"PRAGMA table_info({table})").fetchall()}
        if column not in columns:
            conn.execute(f"ALTER TABLE {table} ADD COLUMN {column} {definition}")
    conn.execute(
        """UPDATE plans AS p
           SET catalog_owner_representative_id = (
               SELECT COALESCE(ro.representative_id, ru.representative_id)
               FROM orders ro
               LEFT JOIN users ru ON ru.telegram_id=ro.telegram_id
               WHERE ro.plan_code=p.code
                 AND (ro.representative_id IS NOT NULL
                      OR ro.representative_plan_id IS NOT NULL
                      OR ru.representative_id IS NOT NULL
                      OR EXISTS (SELECT 1 FROM accounts ra WHERE ra.order_id=ro.id AND ra.representative_id IS NOT NULL))
               ORDER BY ro.id DESC LIMIT 1
           )
           WHERE p.catalog_owner_representative_id IS NULL
             AND EXISTS (
               SELECT 1 FROM orders ro
               LEFT JOIN users ru ON ru.telegram_id=ro.telegram_id
               WHERE ro.plan_code=p.code
                 AND (ro.representative_id IS NOT NULL
                      OR ro.representative_plan_id IS NOT NULL
                      OR ru.representative_id IS NOT NULL
                      OR EXISTS (SELECT 1 FROM accounts ra WHERE ra.order_id=ro.id AND ra.representative_id IS NOT NULL))
             )
             AND NOT EXISTS (
               SELECT 1 FROM orders mo
               LEFT JOIN users mu ON mu.telegram_id=mo.telegram_id
               WHERE mo.plan_code=p.code
                 AND mo.representative_id IS NULL
                 AND mo.representative_plan_id IS NULL
                 AND mu.representative_id IS NULL
                 AND NOT EXISTS (SELECT 1 FROM accounts ma WHERE ma.order_id=mo.id AND ma.representative_id IS NOT NULL)
             )"""
    )
    conn.commit()


def manager_plan_catalog_filter(alias: str = "p") -> str:
    """SQL predicate: only manager-owned/unattributed plans enter manager catalog."""
    if not alias.replace("_", "").isalnum():
        raise ValueError("Invalid SQL alias")
    return f"""{alias}.catalog_owner_representative_id IS NULL AND (
        NOT EXISTS (
            SELECT 1 FROM orders ro
            LEFT JOIN users ru ON ru.telegram_id=ro.telegram_id
            WHERE ro.plan_code={alias}.code
              AND (ro.representative_id IS NOT NULL
                   OR ro.representative_plan_id IS NOT NULL
                   OR ru.representative_id IS NOT NULL
                   OR EXISTS (SELECT 1 FROM accounts ra WHERE ra.order_id=ro.id AND ra.representative_id IS NOT NULL))
        )
        OR EXISTS (
            SELECT 1 FROM orders mo
            LEFT JOIN users mu ON mu.telegram_id=mo.telegram_id
            WHERE mo.plan_code={alias}.code
              AND mo.representative_id IS NULL
              AND mo.representative_plan_id IS NULL
              AND mu.representative_id IS NULL
              AND NOT EXISTS (SELECT 1 FROM accounts ma WHERE ma.order_id=mo.id AND ma.representative_id IS NOT NULL)
        )
    )"""
