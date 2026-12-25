# -*- coding: utf-8 -*-
"""Minimal Pro DJ Link packet parsing used by the read-only ProDJ Link adapter.

The dbserver wire schema and metadata field decoder are adapted from
``python-prodj-link`` by Frank Flesniak (Apache-2.0), in particular
``prodj/network/packets.py`` and ``prodj/data/dbclient.py``.  Changes are
limited to the subset needed here: CDJ status fields are decoded directly in
``dj.adapters.prodjlink``; this module keeps the dbserver request/response
schema and metadata decoder.  The original licence and attribution are in
``third_party/prodjlink/`` and ``NOTICE.md``.
"""

from construct import (Adapter, Array, Const, CString, Default, Enum, ExprAdapter,
                        FocusedSeq, GreedyBytes, GreedyRange, Int8ub,
                        Int16ub, Int32ub, Padding, PascalString, Prefixed,
                        Rebuild, Struct, Subconstruct, Switch, this, len_)

# dbServer port discovery (TCP 12523): 4-byte 0x0f + service name.
DBServerQueryPort = 12523
DBServerQuery = Struct(
    "magic" / Const(0x0F, Int32ub),
    "query" / Const("RemoteDBServer", CString(encoding="ascii")),
)
DBServerReply = Int16ub

DBFieldType = Enum(Int8ub,
    int8=0x0F, int16=0x10, int32=0x11, binary=0x14, string=0x26)
DBField = Struct(
    "type" / DBFieldType,
    "value" / Switch(this.type, {
        "int8": Int8ub,
        "int16": Int16ub,
        "int32": Int32ub,
        "string": FocusedSeq(
            "str",
            "str" / PascalString(
                ExprAdapter(Int32ub,
                            encoder=lambda obj, ctx: obj // 2 + 1,
                            decoder=lambda obj, ctx: (obj - 1) * 2),
                encoding="utf-16-be"),
            "pad" / Padding(2)),
        "binary": Prefixed(Int32ub, GreedyBytes),
    })
)


class DBFieldFixedAdapter(Adapter):
    def __init__(self, subcon, ftype):
        self.ftype = ftype
        super().__init__(subcon)

    def _encode(self, obj, context, path):
        return {"type": self.ftype, "value": obj}

    def _decode(self, obj, context, path):
        if obj["type"] != self.ftype:
            raise TypeError("Parsed type %s but expected %s" % (obj["type"], self.ftype))
        return obj["value"]


def DBFieldFixed(ftype):
    return DBFieldFixedAdapter(DBField, ftype)


DBMessageFieldType = Enum(Int8ub,
    int8=0x04, int16=0x05, int32=0x06, binary=0x03, string=0x02)


class ArgumentTypes(Subconstruct):
    """The fixed 12-byte argument type bitmap used by dbserver messages."""

    def __init__(self, subcon):
        super().__init__(subcon)
        self.flagbuildnone = True

    def _parse(self, stream, context, path):
        subobj = self.subcon._parse(stream, context, path)
        return [DBMessageFieldType.parse(bytes([x])) for x in subobj if x != 0]

    def _build(self, obj, stream, context, path):
        arg_types = b"".join(DBMessageFieldType.build(x["type"])
                             for x in context.args)
        return self.subcon._build(arg_types[:12] + b"\x00" * (12 - len(arg_types)),
                                  stream, context, path)

    def _sizeof(self, context, path):
        raise 17


ArgumentTypesField = ArgumentTypes(DBFieldFixed("binary"))

DBRequestType = Enum(DBFieldFixed("int16"),
    setup=0,
    invalid=1,
    invalid2=0x100,
    metadata_request=0x2002,
    artwork_request=0x2003,
    track_info_request=0x2202,
    render=0x3000,
    success=0x4000,
    menu_header=0x4001,
    artwork=0x4002,
    invalid_request=0x4003,
    menu_item=0x4101,
    menu_footer=0x4201,
)

DBMessage = Struct(
    "magic" / Const(0x872349AE, DBFieldFixed("int32")),
    "transaction_id" / Default(DBFieldFixed("int32"), 1),
    "type" / DBRequestType,
    "argument_count" / Rebuild(DBFieldFixed("int8"), len_(this.args)),
    "arg_types" / ArgumentTypesField,
    "args" / Array(this.argument_count, DBField),
)
ManyDBMessages = GreedyRange(DBMessage)

# Field ids returned by the dbserver metadata menu.  Kept in sync with the
# reference client; entries outside this table are ignored instead of guessed.
metadata_type = {
    0x0000: "mount_path", 0x0001: "folder", 0x0002: "album", 0x0003: "disc",
    0x0004: "title", 0x0006: "genre", 0x0007: "artist", 0x0008: "playlist",
    0x000A: "rating", 0x000B: "duration", 0x000D: "bpm", 0x000E: "label",
    0x000F: "key", 0x0010: "bitrate", 0x0011: "year", 0x0013: "color_none",
    0x0014: "color_pink", 0x0015: "color_red", 0x0016: "color_orange",
    0x0017: "color_yellow", 0x0018: "color_green", 0x0019: "color_aqua",
    0x001A: "color_blue", 0x001B: "color_purple", 0x0023: "comment",
    0x0028: "original_artist", 0x0029: "remixer", 0x002A: "play_count",
    0x002E: "date_added", 0x002F: "unknown1", 0x0080: "root_genre",
    0x0081: "root_artist", 0x0082: "root_album", 0x0083: "root_track",
    0x0084: "root_playlist", 0x0085: "root_bpm", 0x0086: "root_rating",
    0x0087: "root_time", 0x0088: "root_remixer", 0x0089: "root_label",
    0x008A: "root_original_artist", 0x008B: "root_key", 0x008E: "root_color",
    0x0090: "root_folder", 0x0091: "root_search", 0x0092: "root_time",
    0x0093: "root_bitrate", 0x0094: "root_filename", 0x0095: "root_history",
    0x0098: "root_hot_cue_bank", 0x00A0: "all", 0x0204: "title_and_album",
    0x0604: "title_and_genre", 0x0704: "title_and_artist",
    0x0A04: "title_and_rating", 0x0B04: "title_and_duration",
    0x0D04: "title_and_bpm", 0x0E04: "title_and_label",
    0x0F04: "title_and_key", 0x1004: "title_and_bitrate",
    0x1A04: "title_and_color", 0x2304: "title_and_comment",
    0x2804: "title_and_original_artist", 0x2904: "title_and_remixer",
    0x2A04: "title_and_play_count", 0x2E04: "title_and_date_added",
}


def build_message(transaction_id, kind, args):
    return DBMessage.build({"transaction_id": int(transaction_id), "type": kind,
                            "args": [{"type": "int32", "value": int(v)} for v in args]})


def metadata_or_info_request(transaction_id, poser, slot, track_id, track_type):
    """Return the dbserver menu request for an analysed or unanalysed track.

    ``poser`` is the virtual player number which owns the client session; it
    must not be 0 (some CDJs hide or disturb their browser UI for that value).
    """
    # Main menu (1), source slot and track type form the low three bytes of RMS.
    rms = ((int(poser) & 0xFF) << 24) | (1 << 16) | ((int(slot) & 0xFF) << 8) | (int(track_type) & 0xFF)
    kind = "metadata_request" if int(track_type) == 1 else "track_info_request"
    return build_message(transaction_id, kind, [rms, int(track_id)])


def render_request(transaction_id, poser, slot, count, track_type=1):
    rms = ((int(poser) & 0xFF) << 24) | (1 << 16) | ((int(slot) & 0xFF) << 8) | (int(track_type) & 0xFF)
    return build_message(transaction_id, "render",
                         [rms, 0, int(count), 0, int(count), 0])


def artwork_request(transaction_id, poser, slot, artwork_id, track_type=1):
    # Location 8 is the dbserver artwork blob location used by CDJ players.
    rms = ((int(poser) & 0xFF) << 24) | (8 << 16) | ((int(slot) & 0xFF) << 8) | (int(track_type) & 0xFF)
    return build_message(transaction_id, "artwork_request", [rms, int(artwork_id)])


def setup_message(transaction_id, poser):
    return build_message(transaction_id, "setup", [int(poser) & 0xFF])


def parse_metadata_payload(payload):
    """Decode one dbserver metadata menu item; unknown menus return None."""
    try:
        entry_id1 = payload[0]["value"]
        entry_id2 = payload[1]["value"]
        entry_string1 = payload[3]["value"]
        entry_string2 = payload[5]["value"]
        entry_type = payload[6]["value"]
        entry_id3 = payload[8]["value"]
    except (IndexError, KeyError, TypeError):
        return None
    if entry_type not in metadata_type:
        return None
    label = metadata_type[entry_type]
    if label in ("duration", "rating", "disc", "play_count", "bitrate", "year"):
        entry = {label: entry_id2}
    elif label == "bpm":
        entry = {"bpm": entry_id2 / 100.0}
    elif label == "title":
        entry = {"title": entry_string1, "artwork_id": entry_id3,
                 "track_id": entry_id2, "artist_id": entry_id1}
    elif label.startswith("color"):
        entry = {"color": label[6:], "color_text": entry_string1}
    elif label in ("artist", "album", "genre", "original_artist", "remixer",
                   "key", "label", "folder"):
        entry = {label: entry_string1, label + "_id": entry_id2}
    elif label == "playlist":
        entry = {"playlist": entry_string1, "playlist_id": entry_id2,
                 "parent_id": entry_id1}
    elif label in ("date_added", "comment", "mount_path", "all"):
        entry = {label: entry_string1}
    elif label == "unknown1":
        entry = {"unknown1": entry_id2}
    elif label.startswith("root_"):
        entry = {"name": entry_string1, "menu_id": entry_id2}
    elif label.startswith("title_and_"):
        second = label[10:]
        entry = {"title": entry_string1, "artwork_id": entry_id3,
                 "track_id": entry_id2, "artist_id": entry_id1}
        type2 = next((k for k, v in metadata_type.items() if v == second), None)
        if type2 is not None:
            entry2 = parse_metadata_payload([
                {"value": entry_id1}, {"value": entry_id1}, None,
                {"value": entry_string2}, None, {"value": ""},
                {"value": type2}, None, {"value": entry_id3}])
            if entry2 is not None:
                entry.update(entry2)
    else:
        return None
    return entry


def parse_metadata(data):
    """Decode a rendered dbserver metadata reply into a plain dict."""
    md = {}
    for packet in data:
        if packet.get("type") in ("menu_header", "menu_footer"):
            continue
        if packet.get("type") != "menu_item":
            continue
        args = packet.get("args") or []
        # Menu items normally carry 9 arguments; a title may be shorter.
        while len(args) < 9:
            args.append({"value": 0})
        entry = parse_metadata_payload(args)
        if entry:
            md.update(entry)
    return md


def metadata_fields(entry):
    """Return only the bounds-checked fields consumed by the AutoVJ adapter."""
    def text(key, limit=700):
        value = entry.get(key)
        if not isinstance(value, str):
            return None
        value = value.strip("\x00 ").strip()
        return value[:limit] if value else None

    def number(key, low, high):
        value = entry.get(key)
        if type(value) not in (int, float) or not (low <= value <= high):
            return None
        return float(value)

    out = {"title": text("title"), "artist": text("artist"),
           "album": text("album"), "genre": text("genre"), "key": text("key")}
    duration = number("duration", 0, 1e7)
    if duration is not None:
        out["duration"] = duration
    bpm = number("bpm", 0, 1000)
    if bpm is not None and bpm > 0:
        out["bpm"] = bpm
    artwork = entry.get("artwork_id")
    if type(artwork) is int and artwork > 0:
        out["_artwork_id"] = artwork
    return out
