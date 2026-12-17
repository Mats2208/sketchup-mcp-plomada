"""Typed errors from the extension and the one actionable sentence each becomes."""

from __future__ import annotations

from typing import Any

AUTH = -32001
PROTOCOL = -32002
CANCELLED = -32003
INVALID_PARAMS = -32004
SKETCHUP = -32005
QUEUE_FULL = -32006
MODEL_CHANGED = -32007
RUBY_DISABLED = -32010
PARSE_ERROR = -32700
INVALID_REQUEST = -32600
METHOD_NOT_FOUND = -32601

NOT_RESPONDING = "SketchUp is not responding: a modal dialog may be open in SketchUp, close it and retry"


class BridgeError(Exception):
    """Base class: str(err) is the sentence the model reads."""


class SketchUpError(BridgeError):
    """The extension answered with a JSON-RPC error."""

    def __init__(self, code: int, message: str, data: Any = None) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.data = data


class NotResponding(BridgeError):
    """SketchUp accepted the socket but its pump did not answer in time."""

    def __init__(self) -> None:
        super().__init__(NOT_RESPONDING)


class Busy(NotResponding):
    """SketchUp is not hung: it runs something long (a script, an export) and answers nothing until it ends."""

    def __init__(self, info: dict[str, Any]) -> None:
        self.info = info
        tail = (
            "it ends by itself at its limit; call status again"
            if info["left_s"] > 0
            else "it is past its limit, inside a single SketchUp operation that cannot be interrupted: give it time, "
            "or look for a dialog in SketchUp"
        )
        BridgeError.__init__(
            self,
            f"SketchUp is busy, not hung: running {info['label']!r} for {info['elapsed_s']:.0f} s "
            f"(limit {info['deadline_s']:g} s); {tail}",
        )


class Unreachable(BridgeError):
    """Nothing listens on the port."""


class ConnectionLost(BridgeError):
    """The socket closed while a request was in flight."""


class OutcomeUnknown(BridgeError):
    """A mutation timed out or its connection dropped: it may or may not have run."""


class InvalidInput(BridgeError):
    """Input refused by the bridge before anything was sent (DXF or pydantic)."""


def describe(err: BaseException, tool: str) -> str:
    """One actionable sentence for the model."""
    if isinstance(err, SketchUpError):
        return _describe_code(err, tool)
    return str(err)


def _describe_code(err: SketchUpError, tool: str) -> str:
    msg = err.message.rstrip(".")
    code = err.code
    data = err.data if isinstance(err.data, dict) else {}
    if "ruby" in data:
        return _describe_ruby(err, data)
    if code == AUTH:
        return (
            f"{tool} was refused (-32001 auth): the token in bridge.token does not match the "
            "running extension; restart SketchUp so it rewrites %LOCALAPPDATA%\\Plomada\\bridge.token, "
            "then retry."
        )
    if code == PROTOCOL:
        return (
            f"{tool} failed (-32002 protocol): {msg}. Install the same Plomada version for the "
            "extension and the bridge (scripts/install.ps1), restart SketchUp and retry."
        )
    if code == CANCELLED:
        reverted = data.get("reverted")
        tail = " The model was restored to its state before the call." if reverted else ""
        return f"{tool} did not finish (-32003): {msg}.{tail} Call it again if you still want it."
    if code == INVALID_PARAMS:
        return f"{tool} refused its input (-32004): {msg}. Fix that value and call it again."
    if code == SKETCHUP:
        if data.get("reverted") is False:
            tail = "Its changes could not be rolled back: look at the model before going on."
        else:
            tail = "Its changes to the model were rolled back; check the input or call status."
        return f"SketchUp raised an error during {tool} (-32005): {msg}. {tail}"
    if code == QUEUE_FULL:
        return f"{tool} was not queued (-32006): {msg}. Wait for the running job (status shows it) and retry."
    if code == MODEL_CHANGED:
        return f"{tool} stopped (-32007): {msg}. Look at what is in the model (look, inspect) before retrying."
    if code == RUBY_DISABLED:
        return (
            "execute_ruby is disabled (-32010). Enable 'Allow execute_ruby' in SketchUp under "
            "Extensions > Plomada > Settings if you trust this session, then retry."
        )
    if code == METHOD_NOT_FOUND:
        return (
            f"The SketchUp extension does not know {tool} (-32601): update the Plomada extension to "
            "the bridge's version with scripts/install.ps1 and restart SketchUp."
        )
    return f"{tool} failed ({code}): {msg}."


OUTPUT_TAIL = 3_000  # characters of printed output kept in an error


def _describe_ruby(err: SketchUpError, data: dict[str, Any]) -> str:
    """A failed execute_ruby: where, the lines around it, what was printed, and what was and was not undone."""
    ruby = data["ruby"]
    out = [f"execute_ruby failed ({err.code}): {err.message}"]
    if ruby.get("file"):
        called = f" (called from {ruby['called_from']})" if ruby.get("called_from") else ""
        out.append(f"at {ruby['file']}:{ruby['line']}{called}")
    if ruby.get("excerpt"):
        out.append(ruby["excerpt"])
    if len(ruby.get("backtrace") or []) > 1:
        out.append("backtrace:\n  " + "\n  ".join(ruby["backtrace"]))
    if ruby.get("cause"):
        out.append(f"caused by {ruby['cause']}")
    if data.get("deadline_passed"):
        out.append("Split the work in several runs, or give a larger deadline_s (up to 600).")
    if data.get("reverted"):
        out.append("The model is back as it was before this run.")
    else:
        out.append("The model could NOT be confirmed as reverted: look at it before running this again.")
    if files := [f for f in data.get("files_written") or [] if not f.get("missing")]:
        out.append("Files this run wrote are still there: " + ", ".join(f"{f['path']} ({f['bytes']} B)" for f in files))
    out += data.get("notes") or []
    if text := (data.get("output") or "").rstrip():
        cut = len(text) - OUTPUT_TAIL
        left = f" (first {cut} characters left out)" if cut > 0 else ""
        out.append(f"printed before the error{left}:\n{text[-OUTPUT_TAIL:]}")
    return "\n".join(out)
