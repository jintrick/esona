"""Run both repository test suites, except tests marked slow (the separate slow layer)."""

import os
import subprocess
import sys


def main() -> int:
    npm = "npm.cmd" if os.name == "nt" else "npm"
    print("Running JavaScript DOM tests", flush=True)
    javascript = subprocess.run([npm, "test"], check=False)
    if javascript.returncode != 0:
        return javascript.returncode

    print("Running Python integration tests", flush=True)
    return subprocess.run(
        [sys.executable, "-m", "pytest", "tests", "-q", "-m", "not slow"],
        check=False,
    ).returncode


if __name__ == "__main__":
    raise SystemExit(main())
