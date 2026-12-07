"""Read-only host health checks and daily SQLite backups."""
from __future__ import annotations

import os
import shutil
import sqlite3
import subprocess
from datetime import datetime, timezone
from pathlib import Path

from .host_metrics import get_host_metrics

REQUIRED_SERVICES = ("aminui-sales-bot.service", "aminui-sales-web.service")


def service_status(service: str) -> str:
    if not Path("/run/systemd/system").exists():
        return "unknown"
    try:
        result = subprocess.run(
            ["systemctl", "is-active", service],
            capture_output=True, text=True, timeout=3, check=False,
        )
        return (result.stdout or result.stderr or "unknown").strip()[:40]
    except (OSError, subprocess.TimeoutExpired):
        return "unknown"


def database_integrity(database_path: str | Path) -> str:
    path = Path(database_path)
    if not path.is_file():
        return "missing"
    try:
        with sqlite3.connect(str(path), timeout=5) as conn:
            row = conn.execute("PRAGMA quick_check").fetchone()
        return str(row[0]) if row else "unknown"
    except (sqlite3.Error, OSError):
        return "error"


def backup_directory(database_path: str | Path) -> Path:
    return Path(database_path).expanduser().resolve().parent / "backups"


def latest_backup(database_path: str | Path):
    folder = backup_directory(database_path)
    files = sorted(folder.glob("amin-sales-*.sqlite3"), key=lambda item: item.stat().st_mtime, reverse=True) if folder.is_dir() else []
    if not files:
        return {"path": "", "timestamp": None, "age_hours": None, "size_bytes": 0}
    item = files[0]
    stamp = datetime.fromtimestamp(item.stat().st_mtime, tz=timezone.utc)
    age = max(0.0, (datetime.now(timezone.utc) - stamp).total_seconds() / 3600)
    return {"path": str(item), "timestamp": stamp.isoformat(timespec="seconds"),
            "age_hours": round(age, 1), "size_bytes": item.stat().st_size}


def create_automatic_backup(database_path: str | Path, retain_days: int = 7):
    source_path = Path(database_path).expanduser().resolve()
    if not source_path.is_file():
        raise FileNotFoundError("SQLite database not found")
    folder = backup_directory(source_path)
    folder.mkdir(parents=True, exist_ok=True, mode=0o700)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d")
    destination = folder / f"amin-sales-{stamp}.sqlite3"
    if destination.exists() and destination.stat().st_size > 0:
        return destination
    temporary = folder / (destination.name + ".tmp")
    try:
        with sqlite3.connect(str(source_path), timeout=10) as source:
            with sqlite3.connect(str(temporary), timeout=10) as target:
                source.backup(target)
                check = target.execute("PRAGMA quick_check").fetchone()
                if not check or check[0] != "ok":
                    raise sqlite3.DatabaseError("backup integrity check failed")
                target.commit()
        os.chmod(temporary, 0o600)
        os.replace(temporary, destination)
    finally:
        if temporary.exists():
            temporary.unlink()
    cutoff = datetime.now(timezone.utc).timestamp() - max(1, int(retain_days)) * 86400
    for old in folder.glob("amin-sales-*.sqlite3"):
        try:
            if old != destination and old.stat().st_mtime < cutoff:
                old.unlink()
        except OSError:
            continue
    return destination


def collect_system_health(database_path: str | Path, panel_ok: bool | None = None,
                          inbound_count: int | None = None,
                          disk_warning: int = 90, ram_warning: int = 90,
                          cpu_warning: int = 95):
    metrics = get_host_metrics()
    services = {name: service_status(name) for name in REQUIRED_SERVICES}
    integrity = database_integrity(database_path)
    backup = latest_backup(database_path)
    issues = []
    for name, state in services.items():
        if state not in ("active", "unknown"):
            issues.append(f"سرویس {name} فعال نیست ({state})")
    if integrity != "ok":
        issues.append(f"سلامت دیتابیس: {integrity}")
    if metrics["disk"]["percent"] >= int(disk_warning):
        issues.append(f"مصرف دیسک به {metrics['disk']['percent']}٪ رسیده است")
    if metrics["ram"]["percent"] >= int(ram_warning):
        issues.append(f"مصرف RAM به {metrics['ram']['percent']}٪ رسیده است")
    cpu = metrics.get("cpu_percent")
    if cpu is not None and cpu >= int(cpu_warning):
        issues.append(f"مصرف CPU به {cpu}٪ رسیده است")
    if backup["age_hours"] is None:
        issues.append("هنوز بکاپ زمان‌بندی‌شده‌ای ثبت نشده است")
    elif backup["age_hours"] >= 48:
        issues.append(f"آخرین بکاپ {backup['age_hours']} ساعت قبل ثبت شده است")
    if panel_ok is False:
        issues.append("اتصال VPN-UI ناموفق است")
    return {
        "ok": not issues, "issues": issues, "metrics": metrics,
        "services": services, "database_integrity": integrity,
        "latest_backup": backup, "panel_ok": panel_ok,
        "inbound_count": inbound_count,
        "checked_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
    }
