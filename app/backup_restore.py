"""Portable, validated AMIN SALES + VPN-UI migration archives."""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import sqlite3
import tempfile
import zipfile
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path
from io import BytesIO


FORMAT = "amin-sales-full-backup"
FORMAT_VERSION = 1
MAX_ARCHIVE_BYTES = 512 * 1024 * 1024
MAX_DATABASE_BYTES = 512 * 1024 * 1024
MAX_INBOUNDS_BYTES = 64 * 1024 * 1024


class BackupError(ValueError):
    pass


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _snapshot_database(path: Path) -> bytes:
    if not path.is_file():
        raise BackupError("فایل دیتابیس فروش پیدا نشد.")
    fd, target = tempfile.mkstemp(prefix="amin-sales-db-", suffix=".sqlite3")
    os.close(fd)
    try:
        with closing(sqlite3.connect(path, timeout=30)) as source, closing(sqlite3.connect(target)) as dest:
            source.execute("PRAGMA busy_timeout=30000")
            source.backup(dest)
            result = dest.execute("PRAGMA integrity_check").fetchone()
            if not result or result[0] != "ok":
                raise BackupError("سلامت دیتابیس مبدأ تأیید نشد.")
        data = Path(target).read_bytes()
        if len(data) > MAX_DATABASE_BYTES:
            raise BackupError("حجم دیتابیس از حد مجاز بکاپ بیشتر است.")
        return data
    finally:
        try:
            os.unlink(target)
        except OSError:
            pass


def build_archive(database_path: str | Path, env_path: str | Path, inbounds: list[dict]) -> bytes:
    db_data = _snapshot_database(Path(database_path))
    env_file = Path(env_path)
    if not env_file.is_file():
        raise BackupError("فایل تنظیمات .env پیدا نشد؛ بکاپ کامل ممکن نیست.")
    env_data = env_file.read_bytes()
    if not env_data or len(env_data) > 1024 * 1024:
        raise BackupError("فایل تنظیمات .env خالی یا بیش از حد بزرگ است.")
    if not isinstance(inbounds, list) or len(inbounds) > 10000:
        raise BackupError("فهرست Inboundهای VPN-UI نامعتبر یا بیش از حد بزرگ است.")
    seen = set()
    for item in inbounds:
        if not isinstance(item, dict):
            raise BackupError("یک Inbound در پنل ساختار نامعتبر دارد.")
        try:
            iid = int(item["id"])
        except (KeyError, TypeError, ValueError):
            raise BackupError("یک Inbound در پنل شناسه معتبر ندارد.")
        if iid in seen:
            raise BackupError("شناسه تکراری در Inboundهای پنل پیدا شد.")
        seen.add(iid)
    inbounds_data = json.dumps(inbounds, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    if len(inbounds_data) > MAX_INBOUNDS_BYTES:
        raise BackupError("اطلاعات Inboundهای VPN-UI بیش از حد بزرگ است.")
    manifest = {
        "format": FORMAT,
        "format_version": FORMAT_VERSION,
        "created_at": datetime.now(timezone.utc).isoformat(),
        "database": {"file": "database.sqlite3", "sha256": _sha(db_data), "bytes": len(db_data)},
        "environment": {"file": ".env", "sha256": _sha(env_data), "bytes": len(env_data)},
        "vpnui_inbounds": {"file": "vpnui-inbounds.json", "sha256": _sha(inbounds_data),
                           "bytes": len(inbounds_data), "count": len(inbounds)},
        "contains": ["AMIN SALES SQLite database", "private .env configuration",
                     "VPN-UI Inbounds and their client settings"],
    }
    out = BytesIO()
    with zipfile.ZipFile(out, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as archive:
        for name, data in (
            ("manifest.json", json.dumps(manifest, ensure_ascii=False, indent=2).encode("utf-8")),
            ("database.sqlite3", db_data),
            (".env", env_data),
            ("vpnui-inbounds.json", inbounds_data),
        ):
            info = zipfile.ZipInfo(name)
            info.compress_type = zipfile.ZIP_DEFLATED
            info.external_attr = (0o600 & 0xFFFF) << 16
            archive.writestr(info, data)
    data = out.getvalue()
    if len(data) > MAX_ARCHIVE_BYTES:
        raise BackupError("فایل بکاپ نهایی بیش از ۵۱۲ مگابایت است.")
    return data


def read_archive(data: bytes) -> dict:
    if not data or len(data) > MAX_ARCHIVE_BYTES:
        raise BackupError("فایل بکاپ خالی یا بزرگ‌تر از ۵۱۲ مگابایت است.")
    try:
        archive = zipfile.ZipFile(BytesIO(data), "r")
    except (zipfile.BadZipFile, OSError):
        raise BackupError("فایل انتخاب‌شده ZIP معتبر نیست.")
    with archive:
        infos = archive.infolist()
        names = [x.filename for x in infos]
        expected = {"manifest.json", "database.sqlite3", ".env", "vpnui-inbounds.json"}
        if len(names) != len(expected) or set(names) != expected:
            raise BackupError("محتویات فایل بکاپ کامل یا معتبر نیست.")
        for item in infos:
            if item.is_dir() or item.filename.startswith(("/", "\\")) or ".." in Path(item.filename).parts:
                raise BackupError("مسیر غیرمجاز داخل فایل بکاپ شناسایی شد.")
            mode = (item.external_attr >> 16) & 0o170000
            if mode == 0o120000:
                raise BackupError("فایل بکاپ شامل پیوند نمادین غیرمجاز است.")
            limit = {
                "manifest.json": 128 * 1024,
                "database.sqlite3": MAX_DATABASE_BYTES,
                ".env": 1024 * 1024,
                "vpnui-inbounds.json": MAX_INBOUNDS_BYTES,
            }[item.filename]
            if item.file_size > limit:
                raise BackupError("یکی از فایل‌های داخلی بکاپ بیش از حد بزرگ است.")
        try:
            manifest = json.loads(archive.read("manifest.json"))
            payload = {name: archive.read(name) for name in expected if name != "manifest.json"}
        except (KeyError, ValueError, OSError, RuntimeError):
            raise BackupError("خواندن محتوای فایل بکاپ ناموفق بود.")
    if manifest.get("format") != FORMAT or manifest.get("format_version") != FORMAT_VERSION:
        raise BackupError("این فایل متعلق به قالب پشتیبان‌گیری AMIN SALES نیست یا نسخه آن پشتیبانی نمی‌شود.")
    for name, key in (("database.sqlite3", "database"), (".env", "environment"),
                      ("vpnui-inbounds.json", "vpnui_inbounds")):
        record = manifest.get(key) or {}
        if record.get("file") != name or record.get("sha256") != _sha(payload[name]):
            raise BackupError(f"اعتبارسنجی فایل {name} ناموفق بود؛ فایل دستکاری یا خراب شده است.")
    try:
        inbounds = json.loads(payload["vpnui-inbounds.json"])
    except (TypeError, ValueError):
        raise BackupError("فهرست Inboundهای داخل بکاپ معتبر نیست.")
    if not isinstance(inbounds, list) or len(inbounds) != int(manifest["vpnui_inbounds"].get("count", -1)):
        raise BackupError("تعداد Inboundهای داخل بکاپ با فهرست ثبت‌شده مطابقت ندارد.")
    ids = set()
    for inbound in inbounds:
        if not isinstance(inbound, dict):
            raise BackupError("یک Inbound داخل بکاپ معتبر نیست.")
        try:
            iid = int(inbound["id"])
        except (KeyError, TypeError, ValueError):
            raise BackupError("شناسه یک Inbound داخل بکاپ معتبر نیست.")
        if iid in ids:
            raise BackupError("شناسه Inbound تکراری در بکاپ وجود دارد.")
        ids.add(iid)
    validate_database(payload["database.sqlite3"])
    if not payload[".env"]:
        raise BackupError("فایل تنظیمات داخل بکاپ خالی است.")
    return {"manifest": manifest, "database": payload["database.sqlite3"],
            "env": payload[".env"], "inbounds": inbounds}


def validate_database(data: bytes) -> None:
    fd, path = tempfile.mkstemp(prefix="amin-sales-restore-check-", suffix=".sqlite3")
    try:
        with os.fdopen(fd, "wb") as stream:
            stream.write(data)
        with closing(sqlite3.connect(path)) as db:
            check = db.execute("PRAGMA integrity_check").fetchone()
            if not check or check[0] != "ok":
                raise BackupError("سلامت دیتابیس داخل بکاپ تأیید نشد.")
            tables = {r[0] for r in db.execute(
                "SELECT name FROM sqlite_master WHERE type='table'"
            ).fetchall()}
            if not {"users", "orders", "accounts", "plans"}.issubset(tables):
                raise BackupError("دیتابیس انتخاب‌شده متعلق به AMIN SALES یا کامل نیست.")
    except sqlite3.DatabaseError:
        raise BackupError("فایل دیتابیس داخل بکاپ SQLite معتبر نیست.")
    finally:
        try:
            os.unlink(path)
        except OSError:
            pass


def remap_inbound_ids(database_path: str | Path, mapping: dict[int, int]) -> None:
    if not mapping:
        return
    with closing(sqlite3.connect(database_path)) as db, db:
        tables = {r[0] for r in db.execute(
            "SELECT name FROM sqlite_master WHERE type='table'"
        ).fetchall()}
        for table in tables:
            safe_table = str(table).replace('"', '""')
            columns = {r[1] for r in db.execute(f'PRAGMA table_info("{safe_table}")').fetchall()}
            if "inbound_id" not in columns:
                continue
            for old_id, new_id in mapping.items():
                db.execute(f'UPDATE "{safe_table}" SET inbound_id=? WHERE inbound_id=?',
                           (int(new_id), int(old_id)))
        if "representatives" in tables:
            rep_columns = {r[1] for r in db.execute('PRAGMA table_info("representatives")').fetchall()}
            if "allowed_inbounds_json" in rep_columns:
                rows = db.execute("SELECT id,allowed_inbounds_json FROM representatives").fetchall()
                for rep_id, raw in rows:
                    try:
                        allowed = json.loads(raw or "[]")
                    except (TypeError, ValueError):
                        continue
                    if isinstance(allowed, list):
                        updated = [mapping.get(int(value), int(value))
                                   if str(value).lstrip("-").isdigit() else value
                                   for value in allowed]
                        db.execute("UPDATE representatives SET allowed_inbounds_json=? WHERE id=?",
                                   (json.dumps(updated, separators=(",", ":")), rep_id))
        db.commit()
        check = db.execute("PRAGMA integrity_check").fetchone()
        if not check or check[0] != "ok":
            raise BackupError("سلامت دیتابیس پس از تطبیق شناسه Inboundها تأیید نشد.")


def prepare_environment(data: bytes, current_environment: dict[str, str], temp_path: str | Path) -> bytes:
    """Restore saved secrets while retaining the NEW server's VPN-UI endpoint and DB path."""
    import io
    from dotenv import dotenv_values, set_key

    try:
        text = data.decode("utf-8")
        saved = dotenv_values(stream=io.StringIO(text))
    except (UnicodeDecodeError, ValueError):
        raise BackupError("فایل .env داخل بکاپ معتبر نیست.")
    if not saved.get("BOT_TOKEN") or not saved.get("APP_ENCRYPTION_KEY"):
        raise BackupError("توکن ربات یا کلید رمزنگاری در فایل تنظیمات بکاپ وجود ندارد.")
    target = {
        "VPNUI_BASE_URL": current_environment.get("VPNUI_BASE_URL", ""),
        "VPNUI_USERNAME": current_environment.get("VPNUI_USERNAME", ""),
        "VPNUI_PASSWORD": current_environment.get("VPNUI_PASSWORD", ""),
        "VPNUI_VERIFY_TLS": current_environment.get("VPNUI_VERIFY_TLS", "true"),
        "VPN_PUBLIC_HOST": current_environment.get("VPN_PUBLIC_HOST", ""),
        "DATABASE_PATH": current_environment.get("DATABASE_PATH", "./data/bot.sqlite3"),
    }
    path = Path(temp_path)
    path.write_bytes(data)
    for key, value in target.items():
        set_key(str(path), key, str(value), quote_mode="always")
    path.chmod(0o600)
    return path.read_bytes()


def atomic_install(database_path: str | Path, database_data: bytes,
                   env_path: str | Path, env_data: bytes, safety_dir: str | Path) -> Path:
    """Install validated DB and .env with a rollback copy, using same-filesystem renames."""
    db_target, env_target = Path(database_path), Path(env_path)
    db_target.parent.mkdir(parents=True, exist_ok=True)
    env_target.parent.mkdir(parents=True, exist_ok=True)
    safety = Path(safety_dir) / datetime.now().strftime("pre-restore-%Y%m%d-%H%M%S")
    safety.mkdir(parents=True, exist_ok=False)
    safety.chmod(0o700)
    had_db, had_env = db_target.exists(), env_target.exists()
    if had_db:
        shutil.copy2(db_target, safety / "database-before-restore.sqlite3")
    if had_env:
        shutil.copy2(env_target, safety / ".env-before-restore")
    (safety / "README.txt").write_text(
        "Automatic safety copy created before AMIN SALES restore. Contains secrets; keep private.\n",
        encoding="utf-8",
    )
    fd_db, tmp_db = tempfile.mkstemp(prefix=".amin-restore-db-", dir=db_target.parent)
    fd_env, tmp_env = tempfile.mkstemp(prefix=".amin-restore-env-", dir=env_target.parent)
    try:
        with os.fdopen(fd_db, "wb") as stream:
            stream.write(database_data)
            stream.flush()
            os.fsync(stream.fileno())
        with os.fdopen(fd_env, "wb") as stream:
            stream.write(env_data)
            stream.flush()
            os.fsync(stream.fileno())
        os.chmod(tmp_db, 0o600)
        os.chmod(tmp_env, 0o600)
        os.replace(tmp_db, db_target)
        os.replace(tmp_env, env_target)
    except Exception:
        if had_db and (safety / "database-before-restore.sqlite3").exists():
            shutil.copy2(safety / "database-before-restore.sqlite3", db_target)
        elif not had_db:
            try: db_target.unlink()
            except FileNotFoundError: pass
        if had_env and (safety / ".env-before-restore").exists():
            shutil.copy2(safety / ".env-before-restore", env_target)
        elif not had_env:
            try: env_target.unlink()
            except FileNotFoundError: pass
        raise
    finally:
        for item in (tmp_db, tmp_env):
            try:
                os.unlink(item)
            except OSError:
                pass
    return safety
