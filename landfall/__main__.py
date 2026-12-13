"""Landfall: port a Linux C or C++ library to QNX 8.0; only the target's test run can accept a patch.

    python -m landfall port <git-url> [--ref TAG] --sdp <qnx800 dir> --ssh-port 22 --key <key>
                            [--cmake <cmake>] [--try candidate.patch ...]
"""
import argparse
import os
import shutil
import sys

from . import report
from .port import port
from .sdp import SDP
from .target import Target


def main(argv=None):
    ap = argparse.ArgumentParser(prog="landfall", description=__doc__.strip().splitlines()[0])
    sub = ap.add_subparsers(dest="command", required=True)
    p = sub.add_parser("port", help="port one library and run its own tests on a QNX 8.0 target")
    p.add_argument("url", help="git URL of the library")
    p.add_argument("--ref", help="tag or branch to port (default: the default branch)")
    p.add_argument("--name", help="name of the port (default: from the URL)")
    p.add_argument("--sdp", default=os.environ.get("LANDFALL_SDP") or os.environ.get("QNX_BASE"),
                   help="QNX SDP 8.0 folder (env LANDFALL_SDP)")
    p.add_argument("--arch", default="x86_64", choices=["x86_64", "aarch64le"])
    p.add_argument("--host", default=os.environ.get("LANDFALL_HOST", "127.0.0.1"), help="target address")
    p.add_argument("--ssh-port", type=int, default=int(os.environ.get("LANDFALL_SSH_PORT", "22")))
    p.add_argument("--key", default=os.environ.get("LANDFALL_KEY"), help="ssh private key for root on the target")
    p.add_argument("--work", default=os.environ.get("LANDFALL_WORK", "landfall-work"), help="working folder")
    p.add_argument("--known-hosts", help="known_hosts file (default: inside the working folder)")
    p.add_argument("--timeout", type=int, default=120, help="seconds before the target ends a hung test")
    p.add_argument("--cmake", default=os.environ.get("LANDFALL_CMAKE") or shutil.which("cmake"),
                   help="cmake program, for CMake projects (env LANDFALL_CMAKE)")
    p.add_argument("--target-tool", dest="tools", action="append", default=[], metavar="NAME=PATH",
                   help="a command the tests need that the target lacks, copied to the target (for example ps=<SDP>/target/qnx/x86_64/usr/bin/toybox)")
    p.add_argument("--try", dest="tries", action="append", default=[], metavar="PATCH",
                   help="a later patch (from a person or a model) for the gate; repeat for several, tried in order")
    r = sub.add_parser("report", help="write report.html again in a port folder (after adding logs/landfall-run.log)")
    r.add_argument("port_dir")
    a = ap.parse_args(argv)
    if a.command == "report":
        print(report.write(a.port_dir))
        return 0
    if not a.sdp or not a.key:
        ap.error("--sdp and --key are required (or LANDFALL_SDP and LANDFALL_KEY)")
    name = a.name or os.path.basename(a.url.rstrip("/")).removesuffix(".git")
    os.makedirs(a.work, exist_ok=True)
    known = a.known_hosts or os.path.join(os.path.abspath(a.work), "known_hosts")
    target = Target(a.host, a.ssh_port, a.key, known)
    target.tools = dict(t.split("=", 1) for t in a.tools)
    return port(a.url, a.ref, name, SDP(a.sdp, a.arch), target, a.work, a.timeout, a.tries, a.cmake)


if __name__ == "__main__":
    sys.exit(main())
