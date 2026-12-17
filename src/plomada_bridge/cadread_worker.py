"""0.8: one cadread question answered in a process of its own (see worker.ask): the job as JSON on stdin,
{"function", "arguments"}, and the answer as JSON on stdout, {"result"} or {"error", "kind"}."""

from __future__ import annotations

import json
import sys
import traceback
from typing import Any

from . import cadread


def main() -> None:
    job = json.loads(sys.stdin.buffer.read().decode("utf-8"))
    try:
        if job["function"] not in cadread.FUNCTIONS:
            raise cadread.CadReadError(f"{job['function']!r} is not one of {', '.join(cadread.FUNCTIONS)}")
        answer: dict[str, Any] = {"result": getattr(cadread, job["function"])(**job["arguments"])}
    except cadread.CadReadError as exc:
        answer = {"error": str(exc), "kind": "CadReadError"}
    except Exception as exc:  # reported to the parent, which raises it there
        answer = {
            "error": f"{type(exc).__name__}: {exc}",
            "kind": type(exc).__name__,
            "trace": traceback.format_exc(),
        }
    sys.stdout.buffer.write(json.dumps(answer, ensure_ascii=False).encode("utf-8"))
    sys.stdout.flush()


if __name__ == "__main__":
    main()
