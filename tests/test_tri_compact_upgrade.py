"""Synthetic v1 shutdown boundaries and fault handling for the K3s init step."""

import json
from pathlib import Path
from types import SimpleNamespace

import pytest

SCRIPT = Path(__file__).resolve().parents[1] / "workloads/tri-compact-paper"
STAMP = "2026-12-25T08:00:00Z"
BOOK = "TriCompact_Disp"


@pytest.fixture
def upgrade(monkeypatch, tmp_path):
    monkeypatch.syspath_prepend(str(SCRIPT))
    import upgrade

    ledger = tmp_path / "state"
    ledger.mkdir()
    books = {
        k: {"cash": 2000, "positions": {}, "trades_count": 0} for k in upgrade.BOOKS
    }
    account = {
        "version": 1,
        "updated_at": STAMP,
        "venues": {v: {"books": books} for v in upgrade.VENUES},
    }
    (ledger / "state.json").write_text(json.dumps(account))
    for venue in upgrade.VENUES:
        (ledger / f"equity_{venue}.csv").write_text(
            f"ts,eq_TriCompact_Disp,eq_TriCompact_Raw,btc\n{STAMP},2000,2000,100000\n"
        )
    return upgrade


def snapshot(folder):
    return {f.name: f.read_bytes() for f in folder.iterdir() if f.is_file()}


def test_resume_interrupted_backup_and_reject_corruption(upgrade, tmp_path):
    state = tmp_path / "state"
    original = snapshot(state)
    upgrade.prepare(tmp_path)
    (backup,) = (tmp_path / "backups").iterdir()
    partial = backup.with_name(backup.name.replace("pre-schema-2-", ".partial-"))
    backup.rename(partial)
    (partial / "state.json").write_bytes(original["state.json"][:9])
    upgrade.prepare(tmp_path)
    upgrade.prepare(tmp_path)
    assert list((tmp_path / "backups").iterdir()) == [backup]
    assert all((backup / k).read_bytes() == v for k, v in original.items())
    (backup / "state.json").write_bytes(b"corrupt")
    with pytest.raises(RuntimeError, match="verification"):
        upgrade.prepare(tmp_path)
    assert snapshot(state) == original


@pytest.mark.parametrize(
    "event", ["mark", "fill", "checkpoint", "missing_trade", "empty"]
)
def test_never_advance_from_an_ambiguous_v1_shutdown(upgrade, tmp_path, event):
    state = tmp_path / "state"
    save = state / "state.json"
    if event == "mark":
        with (state / "equity_bitget.csv").open("a") as out:
            out.write("2026-12-25T08:01:00Z,2010,2001,100020\n")
    elif event == "fill":
        (state / "trades_bitget.csv").write_text(
            ",".join(upgrade.TRADES) + "\n"
            f"{STAMP},bitget,{BOOK},BTCUSDT,BUY,1,1,1,0,0,rebalance,1,0\n"
        )
    elif event == "checkpoint":
        (state / "state.json.tmp").write_bytes(b"{")
    elif event == "missing_trade":
        account = json.loads(save.read_text())
        account["venues"]["bitget"]["books"][BOOK]["trades_count"] = 1
        save.write_text(json.dumps(account))
    else:
        save.rename(state / "saved")
    before = snapshot(state)
    with pytest.raises(RuntimeError, match="checkpoint|Missing or invalid"):
        upgrade.prepare(tmp_path)
    assert snapshot(state) == before
    assert not (tmp_path / "backups").exists()


def test_not_enough_room_for_checkpoint(upgrade, tmp_path, monkeypatch):
    fs = SimpleNamespace(
        f_frsize=4096, f_bsize=4096, f_bavail=4096, f_files=500, f_favail=100
    )
    monkeypatch.setattr(upgrade.os, "statvfs", lambda _: fs)
    with pytest.raises(RuntimeError, match="Insufficient PVC"):
        upgrade.prepare(tmp_path)
    assert not (tmp_path / "backups").exists()


def test_v2_restart_preserves_pending_journal(upgrade, tmp_path):
    state = tmp_path / "state"
    save = state / "state.json"
    doc = json.loads(save.read_text())
    doc.update(version=2, csv_outbox={"bitget": {"equity": {"offset": 1, "rows": []}}})
    save.write_text(json.dumps(doc))
    before = snapshot(state)
    upgrade.prepare(tmp_path)
    assert snapshot(state) == before
    assert not (tmp_path / "backups").exists()


@pytest.mark.parametrize("kind", ["equity", "trades"])
@pytest.mark.parametrize("tail", [b"", b"\r"])
def test_never_append_to_a_torn_csv_line(upgrade, tmp_path, kind, tail):
    state = tmp_path / "state"
    path = state / f"{kind}_bitget.csv"
    if kind == "trades":
        save = state / "state.json"
        doc = json.loads(save.read_text())
        doc["venues"]["bitget"]["books"][BOOK]["trades_count"] = 1
        save.write_text(json.dumps(doc))
        path.write_text(
            ",".join(upgrade.TRADES) + "\n"
            f"{STAMP},bitget,{BOOK},BTCUSDT,BUY,1,1,1,0,0,rebalance,1,0\n"
        )
    path.write_bytes(path.read_bytes().rstrip(b"\r\n") + tail)
    before = snapshot(state)
    with pytest.raises(RuntimeError, match="Incomplete CSV line"):
        upgrade.prepare(tmp_path)
    assert snapshot(state) == before
    assert not (tmp_path / "backups").exists()
