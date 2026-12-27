"""Safe manual ordering for manager and representative sales catalogs."""
from __future__ import annotations

_ALLOWED = {
    "plans": ("code", None),
    "dynamic_services": ("code", None),
    "representative_plans": ("id", "representative_id"),
}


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
