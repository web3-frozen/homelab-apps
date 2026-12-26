"""One-time, read-only inspection and backup of the existing v1 paper ledger.

Recreate stops the sole writer before init. The old process could exit between
appending a CSV row and saving state. Never proceed from an ambiguous checkpoint.
"""

import csv
import hashlib
import io
import json
import math
import os
import shutil
import sys
from datetime import datetime
from pathlib import Path

VENUES = ("hyperliquid", "bitget")
BOOKS = ("TriCompact_Disp", "TriCompact_Raw")
EQUITY = ["ts", *(f"eq_{book}" for book in BOOKS), "btc"]
TRADES = [
    "ts",
    "venue",
    "strategy",
    "symbol",
    "side",
    "qty",
    "px",
    "notional",
    "fee",
    "slip",
    "reason",
    "qty_after",
    "anchor_after",
]


def rows(path, fields, cutoff):
    # CSV readers accept an unterminated final record. The v2 journal appends
    # bytes at EOF, so it needs an actual line boundary, even after a header.
    with path.open("rb") as stream:
        if not stream.seek(0, os.SEEK_END):
            raise RuntimeError("Incomplete CSV line")
        stream.seek(-1, os.SEEK_END)
        if stream.read(1) != b"\n":
            raise RuntimeError("Incomplete CSV line")
    with path.open(encoding="utf-8", newline="") as src:
        reader = csv.DictReader(src, strict=True)
        if reader.fieldnames != fields:
            raise RuntimeError("Unexpected paper CSV format")
        previous = ""
        for row in reader:
            if None in row or None in row.values():
                raise RuntimeError("Incomplete paper CSV row")
            stamp = row["ts"]
            datetime.strptime(stamp, "%Y-%m-%dT%H:%M:%SZ")
            if not previous <= stamp <= cutoff:
                raise RuntimeError("CSV and paper checkpoint disagree")
            previous = stamp
            yield row


def verify_checkpoint(ledger, account, names):
    cutoff = account["updated_at"]
    datetime.strptime(cutoff, "%Y-%m-%dT%H:%M:%SZ")
    if "state.json.tmp" in names:
        raise RuntimeError("Interrupted v1 checkpoint")
    for venue in VENUES:
        last = None
        for row in rows(ledger / f"equity_{venue}.csv", EQUITY, cutoff):
            if last == row["ts"] or not all(
                math.isfinite(float(row[k])) for k in EQUITY[1:-1]
            ):
                raise RuntimeError("Invalid paper equity history")
            last = row["ts"]
        if last != cutoff:
            raise RuntimeError("Equity history missing the last paper checkpoint")
        counts = dict.fromkeys(BOOKS, 0)
        trades = f"trades_{venue}.csv"
        if trades in names:
            for row in rows(ledger / trades, TRADES, cutoff):
                if row["venue"] != venue or row["strategy"] not in counts:
                    raise RuntimeError("Invalid paper trade identity")
                counts[row["strategy"]] += 1
        for book in BOOKS:
            if counts[book] != account["venues"][venue]["books"][book]["trades_count"]:
                raise RuntimeError("Paper trade count disagrees with checkpoint")


def checksum(folder, names):
    lines = []
    for name in names:
        path = folder / name
        if path.is_symlink() or not path.is_file() or "\n" in name or "\r" in name:
            raise RuntimeError("Invalid ledger entry")
        with path.open("rb") as f:
            digest = hashlib.file_digest(f, "sha256").hexdigest()
        lines.append(f"{digest}  {name}\n")
    return "".join(lines).encode()


def complete_copy(source, destination):
    # Resume only a verified prefix. Never truncate a prior copy.
    if destination.is_symlink():
        raise RuntimeError("Unexpected backup link")
    if destination.exists():
        if not destination.is_file() or destination.stat().st_nlink != 1:
            raise RuntimeError("Unexpected backup entry")
        with destination.open("rb") as prior:
            while chunk := prior.read(65536):
                if source.read(len(chunk)) != chunk:
                    raise RuntimeError("Interrupted backup prefix mismatch")
    with destination.open("ab") as out:
        shutil.copyfileobj(source, out)
        out.flush()
        os.fsync(out.fileno())


def require_space(root, state_bytes, sizes):
    # Reserve room for atomic checkpoints, CSV appends, metadata and v2 fields.
    fs = os.statvfs(root)
    reserve = (16 << 20) + 2 * state_bytes
    block = max(fs.f_frsize, fs.f_bsize)
    needed = sum(((n + block - 1) // block) * block for n in sizes)
    if fs.f_bavail * fs.f_frsize < needed + reserve or (
        fs.f_files and fs.f_favail < len(sizes) + 16
    ):
        raise RuntimeError("Insufficient PVC space for backup and paper checkpoints")


def prepare(root):
    ledger = root / "state"
    backups = root / "backups"
    dirs = (root / "data", root / "results", root / "logs")
    if any(p.is_symlink() for p in (ledger, backups, *dirs)):
        raise RuntimeError("Unexpected paper volume layout")
    state = ledger / "state.json"
    if not state.is_file() or state.is_symlink():
        raise RuntimeError("Missing or invalid existing paper state")
    account = json.loads(state.read_bytes())
    for venue in VENUES:
        for book in BOOKS:
            entry = account["venues"][venue]["books"][book]
            if not isinstance(entry["positions"], dict) or not math.isfinite(
                entry["cash"]
            ):
                raise RuntimeError("Invalid paper book")
    for directory in dirs:
        directory.mkdir(exist_ok=True)
    version = account.get("version", 1)
    if type(version) is not int or version not in (1, 2):
        raise RuntimeError("Unsupported paper state version")
    if version == 2:
        # The v2 application replays its own pending, durably journaled CSV rows.
        return

    entries = {p.name for p in ledger.iterdir()}
    names = [state.name] + sorted(n for n in entries if n.endswith(".csv"))
    manifest = checksum(ledger, names)
    verify_checkpoint(ledger, account, entries)
    key = hashlib.sha256(manifest).hexdigest()
    target = backups / ("pre-schema-2-" + key)
    stage = backups / (".partial-" + key)
    if (
        target.is_symlink()
        or stage.is_symlink()
        or (target / "SHA256SUMS").is_symlink()
    ):
        raise RuntimeError("Invalid ledger backup location")
    if not target.exists():
        remaining = {n: (ledger / n).stat().st_size for n in names}
        remaining["SHA256SUMS"] = len(manifest)
        if stage.exists():
            for p in stage.iterdir():
                if p.name not in remaining or p.is_symlink() or not p.is_file():
                    raise RuntimeError("Unexpected staged backup file")
                remaining[p.name] = max(0, remaining[p.name] - p.stat().st_size)
        require_space(root, state.stat().st_size, list(remaining.values()))
        backups.mkdir(exist_ok=True)
        stage.mkdir(exist_ok=True)
        for name in names:
            with (ledger / name).open("rb") as source:
                complete_copy(source, stage / name)
        complete_copy(io.BytesIO(manifest), stage / "SHA256SUMS")
        if checksum(stage, names) != manifest or checksum(ledger, names) != manifest:
            raise RuntimeError("Paper ledger copy failed verification")
        stage.rename(target)
    if (target / "SHA256SUMS").read_bytes() != manifest or checksum(
        target, names
    ) != manifest:
        raise RuntimeError("Paper ledger backup failed verification")
    for directory in (target, backups, root):
        fd = os.open(directory, os.O_RDONLY | os.O_DIRECTORY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)
    require_space(root, state.stat().st_size, [])
    print("Verified pre-migration paper ledger backup")


if __name__ == "__main__":
    os.umask(0o077)
    prepare(Path(sys.argv[1]))
