#!/usr/bin/python3
"""Checkpoint only local active config ranks, including after MDS failover."""
import json
from pathlib import Path
import subprocess


def daemon(sock, *args):
    return json.loads(subprocess.check_output(
        ["ceph", "daemon", str(sock), *args], timeout=90
    ))


def main():
    for sock in sorted(Path("/run/ceph").glob("ceph-mds.*.asok")):
        status = daemon(sock, "status")
        if status.get("fs_name") != "config" or status.get("state") != "up:active":
            continue
        result = daemon(sock, "flush", "journal")
        if result.get("return_code") != 0:
            raise RuntimeError(f"{sock}: {result}")
        print(f"Flushed config rank {status['whoami']} on {sock.name}")


if __name__ == "__main__":
    main()
