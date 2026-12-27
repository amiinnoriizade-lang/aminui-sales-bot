"""Safe manual ordering for manager and representative sales catalogs."""
from __future__ import annotations

_ALLOWED = {
    "plans": ("code", None),
    "dynamic_services": ("code", None),
    "representative_plans": ("id", "representative_id"),
}



def ensure_catalog_order_schema(conn) -> None:
    """Add ordering columns for web-only startup paths as well as bot startup."""
    triggers = []
    definitions = (
        ("plans", "code", "protocol,months,volume_gb,code",
         """CREATE TRIGGER IF NOT EXISTS trg_plans_order_append AFTER INSERT ON plans
            WHEN NEW.sort_order=0 BEGIN
             UPDATE plans SET sort_order=COALESCE((SELECT MAX(sort_order) FROM plans WHERE code<>NEW.code),0)+1 WHERE code=NEW.code;
            END;"""),
        ("dynamic_services", "code", "protocol,months,code",
         """CREATE TRIGGER IF NOT EXISTS trg_dynamic_services_order_append AFTER INSERT ON dynamic_services
            WHEN NEW.sort_order=0 BEGIN
             UPDATE dynamic_services SET sort_order=COALESCE((SELECT MAX(sort_order) FROM dynamic_services WHERE code<>NEW.code),0)+1 WHERE code=NEW.code;
            END;"""),
        ("representative_plans", "id", "representative_id,id",
         """CREATE TRIGGER IF NOT EXISTS trg_representative_plans_order_append AFTER INSERT ON representative_plans
            WHEN NEW.sort_order=0 BEGIN
             UPDATE representative_plans SET sort_order=COALESCE((SELECT MAX(sort_order) FROM representative_plans WHERE representative_id=NEW.representative_id AND id<>NEW.id),0)+1 WHERE id=NEW.id;
            END;"""),
    )
    for table, key_column, initial_order, trigger_sql in definitions:
        exists = conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (table,)
        ).fetchone()
        if not exists:
            continue
        columns = {row[1] for row in conn.execute(f"PRAGMA table_info({table})")}
        if "sort_order" not in columns:
            conn.execute(f"ALTER TABLE {table} ADD COLUMN sort_order INTEGER NOT NULL DEFAULT 0")
            rows = conn.execute(f"SELECT {key_column} FROM {table} ORDER BY {initial_order}").fetchall()
            for position, row in enumerate(rows, 1):
                conn.execute(f"UPDATE {table} SET sort_order=? WHERE {key_column}=?", (position, row[0]))
        triggers.append(trigger_sql)
    if triggers:
        conn.executescript("\n".join(triggers))
    conn.commit()

def move_catalog_item(conn, table: str, item_id, direction: str, owner_id=None) -> bool:
    """Move one catalog item up/down without crossing representative ownership."""
    if table not in _ALLOWED or direction not in ("up", "down"):
        raise ValueError("invalid catalog move")
    key_column, owner_column = _ALLOWED[table]
    if owner_column and owner_id is None:
        raise ValueError("catalog owner is required")
    where = f"{owner_column}=?" if owner_column else "1=1"
    params = (int(owner_id),) if owner_column else ()
    if table == "plans":
        from .plan_catalog import manager_plan_catalog_filter
        select_where = manager_plan_catalog_filter("p")
        update_where = manager_plan_catalog_filter("plans")
        rows = conn.execute(
            f"SELECT p.{key_column} FROM plans p WHERE {select_where} ORDER BY p.sort_order,p.{key_column}"
        ).fetchall()
    else:
        update_where = where
        rows = conn.execute(
            f"SELECT {key_column} FROM {table} WHERE {where} ORDER BY sort_order,{key_column}",
            params,
        ).fetchall()
    values = [row[0] for row in rows]
    try:
        index = values.index(int(item_id) if key_column == "id" else str(item_id))
    except ValueError:
        return False
    target = index - 1 if direction == "up" else index + 1
    if target < 0 or target >= len(values):
        return False
    values[index], values[target] = values[target], values[index]
    for position, value in enumerate(values, 1):
        conn.execute(
            f"UPDATE {table} SET sort_order=? WHERE {key_column}=? AND {update_where}",
            (position, value, *params),
        )
    conn.commit()
    return True

def set_catalog_item_order(conn, table: str, item_id, position: int, owner_id=None) -> bool:
    """Place an item at a 1-based position, shifting the other items safely."""
    if table not in _ALLOWED:
        raise ValueError("invalid catalog table")
    try:
        position = int(position)
    except (TypeError, ValueError):
        raise ValueError("position must be an integer")
    if position < 1:
        raise ValueError("position must be positive")

    key_column, owner_column = _ALLOWED[table]
    if owner_column and owner_id is None:
        raise ValueError("catalog owner is required")
    owner_params = (int(owner_id),) if owner_column else ()
    owner_where = f"{owner_column}=?" if owner_column else "1=1"

    if table == "plans":
        from .plan_catalog import manager_plan_catalog_filter
        select_where = manager_plan_catalog_filter("p")
        update_where = manager_plan_catalog_filter("plans")
        rows = conn.execute(
            f"SELECT p.{key_column} FROM plans p WHERE {select_where} ORDER BY p.sort_order,p.{key_column}"
        ).fetchall()
    else:
        update_where = owner_where
        rows = conn.execute(
            f"SELECT {key_column} FROM {table} WHERE {owner_where} ORDER BY sort_order,{key_column}",
            owner_params,
        ).fetchall()

    values = [row[0] for row in rows]
    lookup = int(item_id) if key_column == "id" else str(item_id)
    try:
        current = values.index(lookup)
    except ValueError:
        return False
    if position > len(values):
        raise ValueError(f"position must be between 1 and {len(values)}")

    values.pop(current)
    values.insert(position - 1, lookup)
    for order, value in enumerate(values, 1):
        conn.execute(
            f"UPDATE {table} SET sort_order=? WHERE {key_column}=? AND {update_where}",
            (order, value, *owner_params),
        )
    conn.commit()
    return True

