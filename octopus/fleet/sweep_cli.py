"""No-AI routine check: lease expiry, overdue heartbeats, due question defaults.
Schedule it (cron / CI) ONLY after the owner approves that setting; until then
agents call Board.sweep() on wake (lazy detection)."""
import json, sys
from .board import Board
from .store import FileStore


def main(path: str) -> int:
    b, s = Board(), FileStore(path)
    fp = s.load(b)
    res = b.sweep(actor="sweeper")
    res["overdue_heartbeats"] = b.overdue_heartbeats()
    s.save(b, expected_fingerprint=fp)
    print(json.dumps(res, default=str))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1] if len(sys.argv) > 1 else "fleet_state.json"))
