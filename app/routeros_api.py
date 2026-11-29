"""Optional RouterOS API reader.

Used for values SNMP cannot provide reliably on RouterOS: the true
PPPoE + HotSpot session count, and exact RAM/CPU/uptime figures. The
module is optional: if ``librouteros`` is missing the monitor still runs
on SNMP alone.
"""

from __future__ import annotations

import logging
import ssl
from dataclasses import dataclass, field

from app.config import ApiConfig
from app.metrics import count_ip_ranges, parse_routeros_uptime

log = logging.getLogger(__name__)

try:  # pragma: no cover - import guard
    from librouteros import connect as _connect
except ImportError:  # pragma: no cover
    _connect = None


@dataclass
class ApiReading:
    cpu_pct: float | None = None
    mem_pct: float | None = None
    uptime_s: float | None = None
    active_users: int | None = None
    pppoe_users: int | None = None
    hotspot_users: int | None = None
    dhcp_leases: int | None = None
    dhcp_pool_used: int | None = None
    dhcp_pool_size: int | None = None
    logs: list[dict[str, str]] = field(default_factory=list)


@dataclass(frozen=True)
class ActiveUser:
    service: str
    session_id: str
    name: str
    address: str
    tx_bytes: int | None = None
    rx_bytes: int | None = None


class RouterOsApi:
    """Persistent RouterOS API connection with lazy reconnect."""

    def __init__(self, host: str, config: ApiConfig):
        self.host = host
        self.config = config
        self._api = None
        self._interface_stats_supported: bool | None = None

    @property
    def available(self) -> bool:
        return _connect is not None

    def _open(self):
        if _connect is None:
            raise RuntimeError("librouteros is not installed (pip install librouteros)")
        kwargs: dict = {
            "host": self.host,
            "username": self.config.username,
            "password": self.config.password,
            "port": self.config.port,
            "timeout": 3.0,
        }
        if self.config.use_ssl:
            context = ssl.create_default_context()
            context.check_hostname = False
            context.verify_mode = ssl.CERT_NONE
            kwargs["ssl_wrapper"] = lambda sock: context.wrap_socket(sock)
        return _connect(**kwargs)

    def close(self) -> None:
        if self._api is not None:
            try:
                self._api.close()
            except Exception:  # noqa: BLE001 - closing must never raise
                pass
            finally:
                self._api = None

    def identity(self) -> str | None:
        """Return the router's system identity (best effort)."""
        if self._api is None:
            try:
                self._api = self._open()
            except Exception:  # noqa: BLE001
                return None
        try:
            row = next(iter(self._api.path("system", "identity")), None)
            if row:
                name = row.get("name")
                if name:
                    return str(name).strip()
        except Exception:  # noqa: BLE001
            pass
        return None

    def list_interfaces(self) -> list[str]:
        """Return interface names reported by RouterOS."""
        if self._api is None:
            try:
                self._api = self._open()
            except Exception:  # noqa: BLE001
                return []
        try:
            rows = list(self._api.path("interface"))
            names = [str(r.get("name")).strip() for r in rows if r.get("name")]
            return [n for n in names if n]
        except Exception:  # noqa: BLE001
            return []

    def list_active_users(
        self, service: str, *, include_interface_stats: bool = True
    ) -> list[ActiveUser]:
        """Return active PPPoE or HotSpot sessions with available byte counters."""
        paths = {
            "pppoe": ("ppp", "active"),
            "hotspot": ("ip", "hotspot", "active"),
        }
        if service not in paths:
            raise ValueError(f"Unsupported active-user service: {service}")
        if self._api is None:
            self._api = self._open()

        rows = list(self._api.path(*paths[service]))
        if service == "pppoe":
            rows = [
                row for row in rows
                if str(row.get("service", "pppoe")).lower() == "pppoe"
            ]

        users = []
        for row in rows:
            tx_bytes = self._byte_counter(row, "bytes-out", "tx-bytes", "sent", "tx-byte")
            rx_bytes = self._byte_counter(row, "bytes-in", "rx-bytes", "received", "rx-byte")
            pair = str(row.get("bytes", "") or "").split("/")
            if len(pair) == 2:
                rx_bytes = rx_bytes if rx_bytes is not None else self._parse_bytes(pair[0])
                tx_bytes = tx_bytes if tx_bytes is not None else self._parse_bytes(pair[1])
            users.append(ActiveUser(
                service=service,
                session_id=str(row.get(".id", "") or ""),
                name=str(row.get("name", row.get("user", "")) or ""),
                address=str(row.get("address", "") or ""),
                tx_bytes=tx_bytes,
                rx_bytes=rx_bytes,
            ))
        if service == "pppoe" and include_interface_stats:
            return self.add_pppoe_interface_counters(users)
        return users

    def add_pppoe_interface_counters(self, users: list[ActiveUser]) -> list[ActiveUser]:
        """Attach interface byte counters to PPPoE users that do not expose them."""
        missing_users = [
            user for user in users if user.tx_bytes is None or user.rx_bytes is None
        ]
        if not missing_users or self._interface_stats_supported is False:
            return users
        try:
            interface_rows = self._api.path("interface")("print", stats=True)
        except Exception as exc:  # noqa: BLE001 - session rows remain useful without counters
            self._interface_stats_supported = False
            log.warning("Unable to read PPPoE interface counters: %s", exc)
            return users

        self._interface_stats_supported = True
        interface_counters = {
            str(row.get("name", "") or ""): row
            for row in interface_rows
            if row.get("name")
        }
        updated = []
        for user in users:
            if user.tx_bytes is not None and user.rx_bytes is not None:
                updated.append(user)
                continue
            counters = next((
                interface_counters[candidate]
                for candidate in (
                    f"<pppoe-{user.name}>", f"pppoe-{user.name}", user.name,
                )
                if candidate in interface_counters
            ), {})
            updated.append(ActiveUser(
                service=user.service,
                session_id=user.session_id,
                name=user.name,
                address=user.address,
                tx_bytes=user.tx_bytes if user.tx_bytes is not None else self._byte_counter(
                    counters, "tx-byte", "tx-bytes", "bytes-out",
                ),
                rx_bytes=user.rx_bytes if user.rx_bytes is not None else self._byte_counter(
                    counters, "rx-byte", "rx-bytes", "bytes-in",
                ),
            ))
        return updated

    def reconnect_user(self, service: str, session_id: str) -> None:
        """Disconnect an active session so its client can establish it again."""
        paths = {
            "pppoe": ("ppp", "active"),
            "hotspot": ("ip", "hotspot", "active"),
        }
        if service not in paths:
            raise ValueError(f"Unsupported active-user service: {service}")
        if not session_id:
            raise ValueError("An active session ID is required")
        if self._api is None:
            self._api = self._open()
        self._api.path(*paths[service]).remove(session_id)

    @staticmethod
    def _byte_counter(row: dict, *keys: str) -> int | None:
        for key in keys:
            if key in row:
                value = RouterOsApi._parse_bytes(row[key])
                if value is not None:
                    return value
        return None

    @staticmethod
    def _parse_bytes(value) -> int | None:
        try:
            return int(value)
        except (TypeError, ValueError):
            return None

    def poll(self) -> ApiReading:
        """Read one round of values. Raises on connection/protocol errors."""
        if self._api is None:
            self._api = self._open()
        reading = ApiReading()

        resource = next(iter(self._api.path("system", "resource")), None)
        if resource:
            cpu = resource.get("cpu-load")
            if cpu is not None:
                reading.cpu_pct = float(cpu)
            free = resource.get("free-memory")
            total = resource.get("total-memory")
            if isinstance(free, int) and isinstance(total, int) and total > 0:
                reading.mem_pct = (total - free) / total * 100.0
            reading.uptime_s = parse_routeros_uptime(resource.get("uptime"))

        sessions = 0
        found_menu = False
        for menu, field in ((("ppp", "active"), "pppoe_users"),
                            (("ip", "hotspot", "active"), "hotspot_users")):
            try:
                rows = list(self._api.path(*menu))
            except Exception:  # menu missing on this router / package disabled
                continue
            if field == "pppoe_users":
                rows = [
                    row for row in rows
                    if str(row.get("service", "pppoe")).lower() == "pppoe"
                ]
            count = len(rows)
            setattr(reading, field, count)
            sessions += count
            found_menu = True
        if found_menu:
            reading.active_users = sessions

        try:
            leases = list(self._api.path("ip", "dhcp-server", "lease"))
            reading.dhcp_leases = sum(
                1 for row in leases
                if str(row.get("status", "") or "").lower() == "bound"
            )
        except Exception:  # DHCP server package disabled
            pass
        try:
            pools = list(self._api.path("ip", "pool"))
            size = sum(count_ip_ranges(str(row.get("ranges", "") or "")) for row in pools)
            used = list(self._api.path("ip", "pool", "used"))
            if size:
                reading.dhcp_pool_size = size
                reading.dhcp_pool_used = len(used)
        except Exception:  # pool menu unavailable
            pass

        try:
            log_entries = list(self._api.path("log"))
            reading.logs = [
                {
                    "time": str(item.get("time", "") or ""),
                    "topics": str(item.get("topics", "") or ""),
                    "message": str(item.get("message", "") or ""),
                }
                for item in log_entries[-20:]
                if item.get("message")
            ]
        except Exception:
            pass

        return reading
