# -*- coding: utf-8 -*-
"""Best-effort local IPv4 / MAC lookup for the Pro DJ Link announcement packets.

The protocol needs the address and hardware address of the interface on the DJ
network.  Windows exposes both through GetAdaptersAddresses; other hosts and
unusual adapters fall back to a connected UDP socket and ``uuid.getnode()``.
No adapter is changed and no external process is started.
"""

from __future__ import annotations

import ipaddress
import socket
import uuid


def _local_ip_for(peer_ip):
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
            # A UDP connect only selects a route; it does not transmit.
            sock.connect((str(peer_ip), 50000))
            return sock.getsockname()[0]
    except OSError:
        return ""


def _windows_interfaces():
    if not hasattr(__import__("ctypes"), "WinDLL"):
        return []
    import ctypes
    from ctypes import wintypes

    class SOCKET_ADDRESS(ctypes.Structure):
        _fields_ = [("lpSockaddr", ctypes.c_void_p),
                    ("iSockaddrLength", ctypes.c_int)]

    class SOCKADDR_IN(ctypes.Structure):
        _fields_ = [("sin_family", ctypes.c_ushort),
                    ("sin_port", ctypes.c_ushort),
                    ("sin_addr", ctypes.c_ubyte * 4),
                    ("sin_zero", ctypes.c_ubyte * 8)]

    class UNICAST(ctypes.Structure):
        _fields_ = [("LengthOrFlags", ctypes.c_ulong),
                    ("Next", ctypes.c_void_p),
                    ("Address", SOCKET_ADDRESS),
                    ("PrefixOrigin", ctypes.c_int),
                    ("SuffixOrigin", ctypes.c_int),
                    ("DadState", ctypes.c_int),
                    ("ValidLifetime", ctypes.c_ulong),
                    ("PreferredLifetime", ctypes.c_ulong),
                    ("LeaseLifetime", ctypes.c_ulong),
                    ("OnLinkPrefixLength", ctypes.c_ubyte)]

    class ADAPTER(ctypes.Structure):
        _fields_ = [("LengthOrIfIndex", ctypes.c_ulong),
                    ("Next", ctypes.c_void_p),
                    ("AdapterName", ctypes.c_char_p),
                    ("FirstUnicastAddress", ctypes.POINTER(UNICAST)),
                    ("FirstAnycastAddress", ctypes.c_void_p),
                    ("FirstMulticastAddress", ctypes.c_void_p),
                    ("FirstDnsServerAddress", ctypes.c_void_p),
                    ("DnsSuffix", ctypes.c_wchar_p),
                    ("Description", ctypes.c_wchar_p),
                    ("FriendlyName", ctypes.c_wchar_p),
                    ("PhysicalAddress", ctypes.c_ubyte * 8),
                    ("PhysicalAddressLength", ctypes.c_ulong),
                    ("Flags", ctypes.c_ulong),
                    ("Mtu", ctypes.c_ulong),
                    ("IfType", ctypes.c_ulong),
                    ("OperStatus", ctypes.c_int),
                    ("Ipv6IfIndex", ctypes.c_ulong),
                    ("ZoneIndices", ctypes.c_ulong * 16)]
        # GetAdaptersAddresses advertises a longer struct; only these leading
        # fields are read, after verifying the returned buffer has room for it.

    fn = ctypes.WinDLL("iphlpapi").GetAdaptersAddresses
    fn.argtypes = [wintypes.ULONG, wintypes.ULONG, ctypes.c_void_p,
                   ctypes.c_void_p, ctypes.POINTER(wintypes.ULONG)]
    fn.restype = wintypes.ULONG
    AF_INET, ERROR_BUFFER_OVERFLOW = 2, 111
    size = wintypes.ULONG(16384)
    for _ in range(4):
        buf = ctypes.create_string_buffer(size.value)
        rc = fn(AF_INET, 0, None, buf, ctypes.byref(size))
        if rc != ERROR_BUFFER_OVERFLOW:
            break
    else:
        return []
    if rc != 0:
        return []
    out = []
    ptr = ctypes.cast(buf, ctypes.POINTER(ADAPTER))
    seen = 0
    while bool(ptr) and seen < 128:
        seen += 1
        adapter = ptr.contents
        if adapter.OperStatus == 1 and adapter.PhysicalAddressLength >= 6:
            unicast = adapter.FirstUnicastAddress
            count = 0
            while bool(unicast) and count < 16:
                count += 1
                item = unicast.contents
                sockaddr = item.Address.lpSockaddr
                if sockaddr and item.Address.iSockaddrLength >= ctypes.sizeof(SOCKADDR_IN):
                    raw = ctypes.cast(sockaddr, ctypes.POINTER(SOCKADDR_IN)).contents
                    if raw.sin_family == AF_INET:
                        ip = str(ipaddress.IPv4Address(bytes(raw.sin_addr)))
                        out.append({"ip": ip, "prefix": int(item.OnLinkPrefixLength),
                                    "mac": bytes(adapter.PhysicalAddress[:6]),
                                    "name": adapter.FriendlyName or ""})
                unicast = item.Next
        ptr = ctypes.cast(adapter.Next, ctypes.POINTER(ADAPTER))
    return out


def interface_for_peer(peer_ip):
    """Return ``{ip, prefix, mac}`` for the local NIC facing ``peer_ip``."""
    try:
        peer = ipaddress.IPv4Address(str(peer_ip))
    except ValueError:
        peer = None
    candidates = []
    try:
        candidates = _windows_interfaces()
    except (OSError, AttributeError, ValueError):
        candidates = []
    by_ip = {item["ip"]: item for item in candidates}
    local = _local_ip_for(peer_ip) if peer else ""
    if local in by_ip:
        item = dict(by_ip[local])
        if not 1 <= int(item.get("prefix", 0)) <= 32:
            item["prefix"] = 24
        return item
    if peer:
        for item in candidates:
            try:
                if peer in ipaddress.IPv4Interface(
                        "%s/%s" % (item["ip"], item["prefix"])).network:
                    return dict(item)
            except ValueError:
                continue
    # Fallback for non-Windows or when GetAdaptersAddresses is unavailable.
    if local:
        return {"ip": local, "prefix": 24, "mac": _fallback_mac()}
    for item in candidates:
        if item["ip"] and not item["ip"].startswith("127."):
            return dict(item)
    return {"ip": local or "0.0.0.0", "prefix": 24, "mac": _fallback_mac()}


def _fallback_mac():
    node = uuid.getnode()
    return bytes((node >> (8 * i)) & 0xFF for i in range(5, -1, -1))


def broadcast_for(interface):
    try:
        net = ipaddress.IPv4Interface("%s/%s" % (interface["ip"],
                                                 int(interface["prefix"]))).network
        return str(net.broadcast_address)
    except (ValueError, KeyError):
        return "255.255.255.255"
