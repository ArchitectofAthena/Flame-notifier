from __future__ import annotations

from dataclasses import asdict
from datetime import datetime, timezone
import json
from pathlib import Path
import sys

from flame_notifier import ContextBridge


def main() -> int:
    if len(sys.argv) != 2:
        print("usage: python examples/read_only_context_adapter.py PACKET.json", file=sys.stderr)
        return 2

    packet_path = Path(sys.argv[1])
    raw = json.loads(packet_path.read_text(encoding="utf-8"))
    receipt = ContextBridge().review(raw, now=datetime.now(timezone.utc))

    # Read-only adapter: stdout only. No callback, mutation, or persistence.
    print(json.dumps(asdict(receipt), sort_keys=True, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
