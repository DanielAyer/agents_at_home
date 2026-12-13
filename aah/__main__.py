"""python3 -m aah ...

    hub [url]          the local web hub (see aah/hub/server.py)
    routers | sah ENDPOINT | ollama URL | plan
                       helpers the installer calls; each prints plain text for the shell
"""

from __future__ import annotations

import shlex
import sys



def main(argv: list[str]) -> int:
    if not argv:
        print(__doc__)
        return 2
    cmd, args = argv[0], argv[1:]
    if cmd == "hub":
        from .hub import server
        return server.main(args)
    from . import detect
    if cmd == "routers":
        print("\n".join(detect.routers()))
    elif cmd == "sah":
        print("yes" if detect.sah_on(args[0]) else "no")
    elif cmd == "ollama":
        print("yes" if detect.ollama_at(args[0]) else "no")
    elif cmd == "plan":
        for k, v in detect.plan().items():
            print(f"PLAN_{k.upper()}={shlex.quote(str(v))}")
    else:
        print(f"unknown command {cmd!r}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
