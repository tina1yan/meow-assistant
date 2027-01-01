#!/usr/bin/env python3
"""Low-latency live capture for the packet pipeline (same 15-column TSV as tshark).

tshark/dumpcap batch packets behind Wireshark's capture timeout (~250ms on
Windows). Reading Npcap directly with a short timeout/immediate mode delivers
the same fields in ~3-15ms, which cuts the first-frame delay of live overlays.
"""
import argparse
import ctypes
import os
import socket
import struct
import sys

FIELD_FLAGS = ("True", "False")


class PcapPkthdr(ctypes.Structure):
    _fields_ = [("tv_sec", ctypes.c_long), ("tv_usec", ctypes.c_long),
                ("caplen", ctypes.c_uint), ("len", ctypes.c_uint)]


class BpfProgram(ctypes.Structure):
    _fields_ = [("bf_len", ctypes.c_uint), ("bf_insns", ctypes.c_void_p)]


def load_wpcap():
    roots = [os.path.join(os.environ.get("SystemRoot", r"C:\Windows"), "System32")]
    candidates = [os.path.join(root, "Npcap", "wpcap.dll") for root in roots]
    candidates += [os.path.join(root, "wpcap.dll") for root in roots]
    for path in candidates:
        if os.path.isfile(path):
            return ctypes.WinDLL(path)
    return ctypes.WinDLL("wpcap.dll")


def bind_lib(dll):
    dll.pcap_create.restype = ctypes.c_void_p
    dll.pcap_create.argtypes = [ctypes.c_char_p, ctypes.c_char_p]
    dll.pcap_set_snaplen.argtypes = [ctypes.c_void_p, ctypes.c_int]
    dll.pcap_set_promisc.argtypes = [ctypes.c_void_p, ctypes.c_int]
    dll.pcap_set_timeout.argtypes = [ctypes.c_void_p, ctypes.c_int]
    dll.pcap_set_buffer_size.argtypes = [ctypes.c_void_p, ctypes.c_int]
    if hasattr(dll, "pcap_set_immediate_mode"):
        dll.pcap_set_immediate_mode.argtypes = [ctypes.c_void_p, ctypes.c_int]
    dll.pcap_activate.argtypes = [ctypes.c_void_p]
    dll.pcap_activate.restype = ctypes.c_int
    dll.pcap_datalink.argtypes = [ctypes.c_void_p]
    dll.pcap_datalink.restype = ctypes.c_int
    dll.pcap_compile.argtypes = [ctypes.c_void_p, ctypes.POINTER(BpfProgram),
                                 ctypes.c_char_p, ctypes.c_int, ctypes.c_uint]
    dll.pcap_compile.restype = ctypes.c_int
    dll.pcap_setfilter.argtypes = [ctypes.c_void_p, ctypes.POINTER(BpfProgram)]
    dll.pcap_setfilter.restype = ctypes.c_int
    dll.pcap_freecode.argtypes = [ctypes.POINTER(BpfProgram)]
    dll.pcap_next_ex.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.POINTER(PcapPkthdr)),
                                 ctypes.POINTER(ctypes.POINTER(ctypes.c_ubyte))]
    dll.pcap_next_ex.restype = ctypes.c_int
    dll.pcap_geterr.argtypes = [ctypes.c_void_p]
    dll.pcap_geterr.restype = ctypes.c_char_p
    dll.pcap_close.argtypes = [ctypes.c_void_p]


def tcp_header(buf, offset, tcp_len):
    """Return (sport, dport, seq, flags, payload) for a TCP header at offset."""
    if tcp_len < 20 or len(buf) < offset + 20:
        return None
    sport, dport, seq = struct.unpack_from("!HHI", buf, offset)
    doff = (buf[offset + 12] >> 4) * 4
    if doff < 20 or offset + doff > len(buf):
        return None
    flags = buf[offset + 13]
    payload_len = max(0, tcp_len - doff)
    payload = bytes(buf[offset + doff:offset + doff + payload_len])
    return sport, dport, seq, flags, payload


def dissect(linktype, buf):
    """Extract the TSV fields from one captured frame."""
    if linktype == 1:  # Ethernet
        if len(buf) < 14:
            return None
        offset, ethertype = 12, struct.unpack_from("!H", buf, 12)[0]
        for _ in range(4):
            if ethertype not in (0x8100, 0x88A8, 0x9100) or len(buf) < offset + 6:
                break
            offset += 4
            ethertype = struct.unpack_from("!H", buf, offset + 2)[0]
        offset += 2
    elif linktype == 101:  # Raw IP
        if not buf:
            return None
        offset, ethertype = 0, (0x0800 if (buf[0] >> 4) == 4 else 0x86DD)
    elif linktype == 0:  # DLT_NULL / Loopback（本机加速器走 127.0.0.1）
        if len(buf) < 4:
            return None
        family = struct.unpack_from("<I", buf, 0)[0]
        if family not in (2, 24, 28, 30):
            family = struct.unpack_from(">I", buf, 0)[0]
        offset = 4
        ethertype = 0x0800 if family == 2 else 0x86DD if family in (24, 28, 30) else 0
    else:
        return None
    if ethertype == 0x0800:
        if len(buf) < offset + 20:
            return None
        ihl = (buf[offset] & 0x0F) * 4
        if ihl < 20 or len(buf) < offset + ihl:
            return None
        total_len = struct.unpack_from("!H", buf, offset + 2)[0]
        if buf[offset + 9] != 6:  # TCP
            return None
        if struct.unpack_from("!H", buf, offset + 6)[0] & 0x1FFF:  # non-first fragment
            return None
        src = socket.inet_ntop(socket.AF_INET, bytes(buf[offset + 12:offset + 16]))
        dst = socket.inet_ntop(socket.AF_INET, bytes(buf[offset + 16:offset + 20]))
        parsed = tcp_header(buf, offset + ihl, total_len - ihl)
        if parsed is None:
            return None
        sport, dport, seq, flags, payload = parsed
        return src, str(sport), dst, str(dport), str(seq), str(len(payload)), flags, payload.hex(), "", ""
    if ethertype == 0x86DD:
        if len(buf) < offset + 40:
            return None
        payload_len = struct.unpack_from("!H", buf, offset + 4)[0]
        next_header = buf[offset + 6]
        src = socket.inet_ntop(socket.AF_INET6, bytes(buf[offset + 8:offset + 24]))
        dst = socket.inet_ntop(socket.AF_INET6, bytes(buf[offset + 24:offset + 40]))
        pos, remaining = offset + 40, payload_len
        end = min(len(buf), offset + 40 + payload_len)
        # Walk the common IPv6 extension headers; non-first fragments are skipped.
        while next_header in (0, 43, 44, 60, 51):
            if len(buf) < pos + 8:
                return None
            if next_header == 44:
                frag_off = struct.unpack_from("!H", buf, pos + 2)[0] & 0xFFF8
                if frag_off:
                    return None
                nxt, ext_len = buf[pos], 8
            elif next_header == 51:
                nxt, ext_len = buf[pos], (buf[pos + 1] + 2) * 4
            else:
                nxt, ext_len = buf[pos], (buf[pos + 1] + 1) * 8
            pos += ext_len
            remaining -= ext_len
            if pos > end:
                return None
            next_header = nxt
        if next_header != 6:
            return None
        parsed = tcp_header(buf, pos, remaining)
        if parsed is None:
            return None
        sport, dport, seq, flags, payload = parsed
        return "", str(sport), "", str(dport), str(seq), str(len(payload)), flags, payload.hex(), src, dst
    return None


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("-i", "--interface", required=True)
    parser.add_argument("-f", "--filter", default="")
    args = parser.parse_args()

    dll = load_wpcap()
    bind_lib(dll)
    errbuf = ctypes.create_string_buffer(256)
    handle = dll.pcap_create(args.interface.encode("utf-8"), errbuf)
    if not handle:
        raise SystemExit("pcap_create failed: " + errbuf.value.decode("utf-8", "replace"))
    try:
        dll.pcap_set_snaplen(handle, 262144)
        dll.pcap_set_promisc(handle, 0)
        dll.pcap_set_timeout(handle, 10)
        dll.pcap_set_buffer_size(handle, 2 * 1024 * 1024)
        if hasattr(dll, "pcap_set_immediate_mode"):
            dll.pcap_set_immediate_mode(handle, 1)
        rc = dll.pcap_activate(handle)
        if rc < 0:
            raise SystemExit("pcap_activate failed: " + (dll.pcap_geterr(handle) or b"").decode("utf-8", "replace"))
        if args.filter:
            program = BpfProgram()
            if dll.pcap_compile(handle, ctypes.byref(program), args.filter.encode("utf-8"), 1, 0xFFFFFFFF) != 0:
                raise SystemExit("pcap_compile failed: " + (dll.pcap_geterr(handle) or b"").decode("utf-8", "replace"))
            try:
                if dll.pcap_setfilter(handle, ctypes.byref(program)) != 0:
                    raise SystemExit("pcap_setfilter failed: " + (dll.pcap_geterr(handle) or b"").decode("utf-8", "replace"))
            finally:
                dll.pcap_freecode(ctypes.byref(program))
        linktype = dll.pcap_datalink(handle)
        if linktype not in (0, 1, 101):
            raise SystemExit("Unsupported capture link type: %d" % linktype)
        hdr = ctypes.POINTER(PcapPkthdr)()
        data = ctypes.POINTER(ctypes.c_ubyte)()
        out = sys.stdout
        frame = 0
        while True:
            rc = dll.pcap_next_ex(handle, ctypes.byref(hdr), ctypes.byref(data))
            if rc == 0:
                continue
            if rc == 1:
                frame += 1
                buf = ctypes.string_at(data, hdr.contents.caplen)
                parsed = dissect(linktype, buf)
                if parsed is None:
                    continue
                src, sport, dst, dport, seq, length, flags, payload, src6, dst6 = parsed
                stamp = "%d.%06d000" % (hdr.contents.tv_sec, hdr.contents.tv_usec)
                row = "\t".join([str(frame), stamp, "0", src, sport, dst, dport, seq, length,
                                 FIELD_FLAGS[0] if flags & 0x02 else FIELD_FLAGS[1],
                                 FIELD_FLAGS[0] if flags & 0x01 else FIELD_FLAGS[1],
                                 FIELD_FLAGS[0] if flags & 0x04 else FIELD_FLAGS[1],
                                 payload, src6, dst6])
                out.write(row + "\n")
                out.flush()
                continue
            if rc == -2:
                break
            raise SystemExit("pcap_next_ex failed: " + (dll.pcap_geterr(handle) or b"").decode("utf-8", "replace"))
    finally:
        dll.pcap_close(handle)


if __name__ == "__main__":
    try:
        main()
    except BrokenPipeError:
        pass