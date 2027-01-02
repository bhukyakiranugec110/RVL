"""Writes a small Windows trace file like the one the Bluetooth driver makes. No administrator rights needed."""

import ctypes
import struct
import uuid
from ctypes import wintypes as w

PROVIDER = "Microsoft.Windows.Bluetooth.BthA2dp"
GUID = uuid.UUID("8776ad1e-5022-4451-a566-f47e708b9075").bytes_le
_TYPES = {"u8": (4, "<B"), "u16": (6, "<H"), "i32": (7, "<i"), "u32": (8, "<I"), "i64": (9, "<q"), "u64": (10, "<Q"), "bool32": (13, "<i")}


class _Descriptor(ctypes.Structure):
    _fields_ = [("id", w.USHORT), ("version", ctypes.c_ubyte), ("channel", ctypes.c_ubyte), ("level", ctypes.c_ubyte), ("opcode", ctypes.c_ubyte), ("task", w.USHORT), ("keyword", ctypes.c_ulonglong)]


class _Data(ctypes.Structure):
    _fields_ = [("ptr", ctypes.c_ulonglong), ("size", w.ULONG), ("kind", w.ULONG)]


def _counted(blob: bytes) -> bytes:
    return struct.pack("<H", len(blob) + 2) + blob


def write_trace(path: str, events: list) -> int:
    """events: [(name, [(field, type, value)])]. Returns 0, or Windows' error code."""
    adv = ctypes.WinDLL("advapi32")
    guid = ctypes.create_string_buffer(GUID, 16)
    props = ctypes.create_string_buffer(2400)
    struct.pack_into("<I", props, 0, len(props))
    props[24:40] = GUID
    struct.pack_into("<II", props, 40, 1, 0x00020000)
    struct.pack_into("<IIIII", props, 48, 64, 0, 0, 1, 0x00020801)  # private, inside this process, to a file
    struct.pack_into("<II", props, 112, 1144, 120)
    name = (path + "\0").encode("utf-16-le")
    props[1144 : 1144 + len(name)] = name
    session, provider = ctypes.c_ulonglong(), ctypes.c_ulonglong()
    adv.EventRegister(guid, None, None, ctypes.byref(provider))
    code = adv.StartTraceW(ctypes.byref(session), "RVLTest", props)
    if code:
        adv.EventUnregister(provider)
        return code
    adv.EnableTraceEx2(session, guid, 1, 5, ctypes.c_ulonglong(0xFFFFFFFFFFFFFFFF), ctypes.c_ulonglong(0), 0, None)
    for event, fields in events:
        meta, body = b"\0" + event.encode() + b"\0", b""
        for field, kind, value in fields:
            meta += field.encode() + b"\0" + bytes([_TYPES[kind][0]])
            body += struct.pack(_TYPES[kind][1], value)
        blobs = [(_counted(PROVIDER.encode() + b"\0"), 2), (_counted(meta), 1), (body, 0)]
        bufs = [ctypes.create_string_buffer(b, len(b)) for b, _ in blobs]
        data = (_Data * 3)(*[_Data(ctypes.addressof(b), len(b), kind) for b, (_, kind) in zip(bufs, blobs, strict=True)])
        adv.EventWriteTransfer(provider, ctypes.byref(_Descriptor(channel=11, level=5, keyword=1 << 46)), None, None, 3, data)
    code = adv.ControlTraceW(session, None, props, 1)
    adv.EventUnregister(provider)
    return code
