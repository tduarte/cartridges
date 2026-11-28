# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: Copyright 2026 Thiago Duarte

"""The Steam source against synthetic installs, in both appinfo formats.

Steam replaced `appcache/appinfo.vdf` with 256 shards under `appcache/appinfo/`,
and a parser that only knew the single file took every Steam game with it.
Appinfo only enriches what the manifests say, so losing it must cost a developer
and a capsule, not the library.
"""

import struct
from pathlib import Path

from cartridges.sources import steam
from tests import fixtures

_KEYS = (
    "appinfo",
    "appid",
    "common",
    "type",
    "associations",
    "0",
    "name",
    "developer",
)


def _steam() -> Path:
    return Path.home() / ".steam" / "steam"


def _install(appid: int, name: str):
    steamapps = _steam() / "steamapps"
    steamapps.mkdir(parents=True, exist_ok=True)
    (steamapps / "libraryfolders.vdf").write_text(
        f'"libraryfolders"\n{{\n\t"0"\n\t{{\n\t\t"path"\t\t"{_steam()}"\n\t}}\n}}\n'
    )
    (steamapps / f"appmanifest_{appid}.acf").write_text(
        f'"AppState"\n{{\n\t"appid"\t\t"{appid}"\n\t"name"\t\t"{name}"\n'
        f'\t"StateFlags"\t\t"4"\n\t"LastPlayed"\t\t"1700000000"\n}}\n'
    )


def _key(name: str) -> bytes:
    return struct.pack("<i", _KEYS.index(name))


def _string(key: str, value: str) -> bytes:
    return b"\x01" + _key(key) + value.encode() + b"\x00"


def _record(appid: int, type_: str, developer: str) -> bytes:
    association = _string("type", "developer") + _string("name", developer)
    common = (
        _string("type", type_)
        + b"\x00"
        + _key("associations")
        + b"\x00"
        + _key("0")
        + association
        + b"\x08\x08"
    )
    return (
        b"\x00"
        + _key("appinfo")
        + b"\x02"
        + _key("appid")
        + struct.pack("<I", appid)
        + b"\x00"
        + _key("common")
        + common
        + b"\x08\x08\x08"
    )


def _table() -> bytes:
    return b"".join(key.encode() + b"\x00" for key in _KEYS)


def _write_legacy(*apps: tuple[int, str, str]):
    body = b"".join(
        struct.pack("<I", appid) + bytes(64) + _record(appid, type_, developer)
        for appid, type_, developer in apps
    ) + struct.pack("<I", 0)
    header_size = 16
    table = struct.pack("<I", len(_KEYS)) + _table()
    path = _steam() / "appcache" / "appinfo.vdf"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(
        b")DV\x07"
        + struct.pack("<I", 1)
        + struct.pack("<q", header_size + len(body))
        + body
        + table
    )


def _write_shard(shard: int, *apps: tuple[int, str, str]):
    data, index = b"", b""
    for appid, type_, developer in apps:
        record = bytes(20) + _record(appid, type_, developer)
        index += struct.pack("<3I", appid, len(data), len(record)) + bytes(68)
        data += record

    table = _table()
    header = struct.pack(
        "<8I",
        1,
        shard,
        256,
        len(apps),
        len(index),
        len(_KEYS),
        len(table),
        len(data),
    )
    path = _steam() / "appcache" / "appinfo" / f"appinfo_{shard:02x}.vdf"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"*DV\x07" + header + bytes(8) + index + table + data)


class TestSteam(fixtures.FixtureTestCase):
    """Installed Steam games, with and without appinfo."""

    def _games(self) -> dict[str, str | None]:
        with fixtures.application():
            return {game.name: game.developer for game in steam.get_games()}

    def test_sharded_appinfo(self):
        """Read developers out of the sharded format, across shards."""
        _install(730, "Counter-Strike 2")
        _install(1562430, "DREDGE")
        _write_shard(0x00, (730, "Game", "Valve"))
        _write_shard(0xF3, (1562430, "Game", "Black Salt Games"))

        self.assertEqual(
            self._games(),
            {"Counter-Strike 2": "Valve", "DREDGE": "Black Salt Games"},
        )

    def test_sharded_appinfo_with_several_records(self):
        """Find each record in a shard by its offset, and drop non-games."""
        _install(730, "Counter-Strike 2")
        _install(4628710, "Proton 11.0")
        _write_shard(0x00, (4628710, "Tool", ""), (730, "Game", "Valve"))

        self.assertEqual(self._games(), {"Counter-Strike 2": "Valve"})

    def test_legacy_appinfo(self):
        """Keep reading the single `appinfo.vdf` older clients write."""
        _install(730, "Counter-Strike 2")
        _write_legacy((730, "Game", "Valve"))

        self.assertEqual(self._games(), {"Counter-Strike 2": "Valve"})

    def test_without_appinfo(self):
        """List installed games when there is no appinfo at all."""
        _install(730, "Counter-Strike 2")

        self.assertEqual(list(self._games()), ["Counter-Strike 2"])

    def test_unreadable_appinfo(self):
        """List installed games when appinfo is in a format nothing knows."""
        _install(730, "Counter-Strike 2")
        path = _steam() / "appcache" / "appinfo" / "appinfo_00.vdf"
        path.parent.mkdir(parents=True)
        path.write_bytes(b"+DV\x07" + bytes(8))

        self.assertEqual(list(self._games()), ["Counter-Strike 2"])
