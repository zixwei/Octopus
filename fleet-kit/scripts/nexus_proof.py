#!/usr/bin/env python3
"""Nexus usage-proof runner (Buildathon #b9f7g0, 12-18 slice).

Run this AFTER the coupon arrives and Nexus is registered with the
owner email. It performs one minimal Nexus API call through
app/nexus.py and writes the proof log the audit page reads
(``proof_recorded``). The API key comes from the environment/vault
only (AI_FLEET_NEXUS_API_KEY); it is never printed, logged or written
to the proof file.

    AI_FLEET_NEXUS_ENABLED=1 \
    AI_FLEET_NEXUS_BASE_URL=https://<nexus-host> \
    AI_FLEET_NEXUS_API_KEY=<from vault> \
    AI_FLEET_NEXUS_PROOF_PATH=/path/outside/git/nexus-proof.json \
    python3 scripts/nexus_proof.py [--path OUT.json]

Exit codes: 0 = call answered 2xx and proof written; 1 = call ran but
did not answer 2xx (proof still written -- it records what happened);
2 = not configured yet (prints the remaining steps, writes nothing).
"""
import argparse
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from app import nexus_proof as nexus_service  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--path", default=None,
                        help="proof JSON output path "
                             "(default: AI_FLEET_NEXUS_PROOF_PATH)")
    args = parser.parse_args()

    status = nexus_service.nexus_status()
    if not status["configured"]:
        print("Nexus is not configured yet. Remaining steps:")
        for i, step in enumerate(nexus_service.proof_checklist(), 1):
            print(f"  {i}. {step}")
        return 2

    record = nexus_service.run_minimal_call()
    out = nexus_service.write_proof(record, path=args.path)
    print(f"proof written: {out}")
    print(f"  endpoint host: {record['endpoint_host'] or 'unreachable'}")
    print(f"  status: {record['status_code']}  ok: {record['ok']}"
          f"  latency: {record['latency_ms']} ms")
    print("Keep with the proof log: screenshots of registration, the "
          "successful call and the usage page (Nexus usage evidence).")
    return 0 if record["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
