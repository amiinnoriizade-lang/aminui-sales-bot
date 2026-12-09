"""Check a full migration archive without loading bot settings or restoring data."""
import argparse
import json
import os
import sys
import zipfile
from pathlib import Path

from .backup_restore import BackupError, FORMAT_VERSION, MAX_ARCHIVE_BYTES, read_archive


def summarize(path: Path) -> dict:
    if not path.is_file():
        raise BackupError("فایل بکاپ پیدا نشد.")
    with path.open("rb") as stream:
        size = os.fstat(stream.fileno()).st_size
        if size == 0 or size > MAX_ARCHIVE_BYTES:
            raise BackupError("حجم فایل بکاپ معتبر نیست.")
        data = stream.read(size + 1)
        if len(data) != size:
            raise BackupError("فایل بکاپ هنگام خواندن تغییر کرد.")
    bundle = read_archive(data)
    # Report counts only: the archive also contains credentials and customer records.
    return {"ok": True, "format_version": FORMAT_VERSION, "archive_bytes": size,
            "database_bytes": len(bundle["database"]), "inbound_count": len(bundle["inbounds"])}


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Verify an AMIN SALES full backup without restoring it.")
    parser.add_argument("archive", type=Path, help="path to the migration ZIP")
    args = parser.parse_args(argv)
    try:
        summary = summarize(args.archive)
    except BackupError as exc:
        print(str(exc), file=sys.stderr)
        return 1
    except (OSError, zipfile.BadZipFile, AttributeError, KeyError, TypeError, ValueError, OverflowError):
        # Do not echo arbitrary manifest values or archive contents to logs.
        print("خواندن یا اعتبارسنجی بکاپ ناموفق بود.", file=sys.stderr)
        return 1
    print(json.dumps(summary))
    return 0


if __name__ == "__main__":
    sys.exit(main())
