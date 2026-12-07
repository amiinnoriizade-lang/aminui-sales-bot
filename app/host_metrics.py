"""Lightweight Linux host metrics without third-party runtime dependencies."""
import os
import platform
import shutil
import socket
import threading
import time
from urllib.request import Request, urlopen

_cpu_lock = threading.Lock()
_cpu_previous = None
_ip_lock = threading.Lock()
_ip_cached = ("", 0.0)


def _cpu_sample():
    with open("/proc/stat", "r", encoding="ascii") as stream:
        fields = stream.readline().split()[1:]
    values = [int(value) for value in fields]
    idle = values[3] + (values[4] if len(values) > 4 else 0)
    return sum(values), idle


def _cpu_percent():
    global _cpu_previous
    try:
        current = _cpu_sample()
        with _cpu_lock:
            previous = _cpu_previous
            _cpu_previous = current
        if previous is None:
            return 0.0
        total_delta = current[0] - previous[0]
        idle_delta = current[1] - previous[1]
        if total_delta <= 0:
            return 0.0
        return round(max(0.0, min(100.0, 100.0 * (total_delta - idle_delta) / total_delta)), 1)
    except (OSError, ValueError, IndexError):
        return None


def _memory():
    values = {}
    try:
        with open("/proc/meminfo", "r", encoding="ascii") as stream:
            for line in stream:
                key, raw = line.split(":", 1)
                if key in ("MemTotal", "MemAvailable"):
                    values[key] = int(raw.split()[0]) * 1024
        total = values["MemTotal"]
        available = values["MemAvailable"]
        return {"total": total, "used": max(0, total - available), "available": available,
                "percent": round(100 * (total - available) / total, 1) if total else 0}
    except (OSError, ValueError, KeyError, IndexError):
        return {"total": 0, "used": 0, "available": 0, "percent": 0}


def _public_ip():
    global _ip_cached
    configured = os.getenv("SERVER_PUBLIC_IP", "").strip()
    if configured:
        return configured[:64]
    now = time.monotonic()
    with _ip_lock:
        if _ip_cached[0] and now - _ip_cached[1] < 300:
            return _ip_cached[0]
    value = ""
    try:
        request = Request("https://api.ipify.org", headers={"User-Agent": "AMIN-SALES-host-monitor/1.0"})
        with urlopen(request, timeout=1.5) as response:
            candidate = response.read(64).decode("ascii", "ignore").strip()
        import ipaddress
        value = str(ipaddress.ip_address(candidate))
    except Exception:
        try:
            sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            try:
                sock.connect(("1.1.1.1", 53))
                value = sock.getsockname()[0]
            finally:
                sock.close()
        except OSError:
            value = "نامشخص"
        try:
            import ipaddress
            if value != "نامشخص" and not ipaddress.ip_address(value).is_global:
                value = "نامشخص"
        except ValueError:
            value = "نامشخص"
    with _ip_lock:
        _ip_cached = (value, now)
    return value


def get_host_metrics():
    disk = shutil.disk_usage("/")
    try:
        uptime_seconds = int(float(open("/proc/uptime", "r", encoding="ascii").read().split()[0]))
    except (OSError, ValueError, IndexError):
        uptime_seconds = 0
    try:
        load = [round(float(value), 2) for value in os.getloadavg()]
    except (OSError, AttributeError):
        load = []
    memory = _memory()
    return {
        "hostname": socket.gethostname(),
        "public_ip": _public_ip(),
        "cpu_percent": _cpu_percent(),
        "cpu_cores": os.cpu_count() or 1,
        "load_average": load,
        "ram": memory,
        "disk": {"total": disk.total, "used": disk.used, "free": disk.free,
                 "percent": round(100 * disk.used / disk.total, 1) if disk.total else 0},
        "uptime_seconds": uptime_seconds,
        "platform": platform.machine(),
        "updated_at": int(time.time()),
    }
