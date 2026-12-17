"""execute_ruby as the agent sees it: what is sent, what comes back, long runs and failures."""

from __future__ import annotations

import asyncio
import base64
import json
import time
from pathlib import Path

import pytest
from mcp.client import Client

from conftest import FakeExtension, Reject, make_config
from plomada_bridge import rubyrun
from plomada_bridge.connection import SketchUpClient, busy_run
from plomada_bridge.errors import Busy, OutcomeUnknown, SketchUpError, describe
from plomada_bridge.instances import list_instances
from plomada_bridge.server import Bridge, create_server

JPEG = b"\xff\xd8\xff\xe0" + b"0" * 100 + b"\xff\xd9"
ANSWER = {
    "result": {"muros": 3},
    "result_type": "json",
    "output": "hola\n",
    "output_truncated": False,
    "files_written": [],
    "ran_ms": 12.5,
    "undo": {"label": "Plomada: muros", "steps": 1},
    "changes": {
        "summary": "1 created",
        "created": [{"name": "muros", "tag": "Casa", "box_mm": [[0, 0, 0], [4000, 200, 2800]], "faces": 6}],
        "box_mm": [[0, 0, 0], [4000, 200, 2800]],
        "warnings": ["1 pieces are not closed solids"],
    },
    "job_id": "j1",
    "steps": 1,
    "max_step_ms": 12.5,
}


def _call(run, tmp_path, fake, params, **cfg):
    async def go():
        await fake.start()
        bridge = Bridge(make_config(tmp_path, fake.port, **cfg))
        try:
            async with Client(create_server(bridge)) as client:
                return await client.call_tool("execute_ruby", params)
        finally:
            await bridge.client.close()
            await fake.stop()

    return run(go())


def _text(result) -> str:
    return " ".join(getattr(c, "text", "") for c in result.content)


def _busy(folder: Path, port: int, ago: float = 2.0, deadline_s: float = 60) -> None:
    (folder / "busy").mkdir(exist_ok=True)
    info = {"method": "execute_ruby", "label": "Plomada: muros", "started": time.time() - ago, "deadline_s": deadline_s}
    (folder / "busy" / f"{port}.json").write_text(json.dumps(info), encoding="utf-8")


def test_everything_given_travels_and_the_answer_is_short(run, tmp_path):
    fake = FakeExtension(handlers={"execute_ruby": lambda p: ANSWER})
    params = {"path": "C:/obra/muros.rb", "args": {"alto": 2800}, "deadline_s": 300, "label": "muros"}
    result = _call(run, tmp_path, fake, params)
    assert not result.is_error, _text(result)
    assert fake.seen[-1] == ("execute_ruby", params)
    out = json.loads(_text(result))
    assert list(out) == ["result", "output", "changes", "undo", "ran_ms"]
    assert out["result"] == {"muros": 3} and out["changes"] == ANSWER["changes"]
    assert len(_text(result).splitlines()) < 20


def test_capture_frames_what_changed(run, tmp_path):
    shot = {"path": "C:/t/x.jpg", "data_base64": base64.b64encode(JPEG).decode()}
    fake = FakeExtension(handlers={"execute_ruby": lambda p: ANSWER, "capture_view": lambda p: shot})
    result = _call(run, tmp_path, fake, {"code": "1", "capture": "changes"})
    sent = fake.seen[-1][1]
    assert sent["view"] == "box" and sent["box_mm"] == ANSWER["changes"]["box_mm"]
    image = next(c for c in result.content if c.type == "image")
    assert base64.b64decode(image.data) == JPEG and image.mime_type == "image/jpeg"


def test_a_failed_capture_does_not_hide_the_run(run, tmp_path):
    def refuse(_p):
        raise Reject(-32005, "the SketchUp window is minimized")

    fake = FakeExtension(handlers={"execute_ruby": lambda p: ANSWER, "capture_view": refuse})
    result = _call(run, tmp_path, fake, {"code": "1", "capture": "current"})
    assert not result.is_error
    out = json.loads(_text(result))
    assert out["result"] == {"muros": 3} and "minimized" in out["capture"]


def test_long_output_and_values_go_to_a_file(tmp_path, monkeypatch):
    monkeypatch.setattr(rubyrun.tempfile, "gettempdir", lambda: str(tmp_path))
    text = "inicio\n" + "x" * 50_000 + "\nfinal"
    out = rubyrun.shape({"result": ["y" * 40_000], "output": text, "result_type": "inspect"})
    assert out["output"].startswith("inicio") and out["output"].endswith("final")
    assert len(out["output"]) < 13_000 and len(out["result"]) < 13_000 and out["result_type"] == "inspect"
    files = {f.name.rsplit("_", 1)[1]: f for f in tmp_path.glob("plomada_ruby_*.txt")}
    assert files["output.txt"].read_text(encoding="utf-8") == text
    assert str(files["output.txt"]) in out["output"]


def test_a_failure_tells_where_and_what_stays(run, tmp_path):
    data = {
        "reverted": True,
        "output": "antes\n",
        "files_written": [{"path": "C:/t/casa.glb", "bytes": 1200}, {"path": "C:/t/no.glb", "missing": True}],
        "notes": ["refused: Model#save is refused here"],
        "deadline_passed": False,
        "ruby": {
            "class": "NoMethodError",
            "message": "undefined method `foo' for nil:NilClass",
            "file": "C:/obra/lib.rb",
            "line": 2,
            "excerpt": ">    2 | nil.foo",
            "called_from": "(execute_ruby):3",
            "backtrace": ["C:/obra/lib.rb:2 in z", "(execute_ruby):3 in <main>"],
        },
    }

    def refuse(_p):
        raise Reject(-32005, "NoMethodError: undefined method `foo' for nil:NilClass", data)

    result = _call(run, tmp_path, FakeExtension(handlers={"execute_ruby": refuse}), {"code": "x"})
    text = _text(result)
    assert result.is_error
    for piece in (
        "NoMethodError: undefined method",
        "at C:/obra/lib.rb:2 (called from (execute_ruby):3)",
        ">    2 | nil.foo",
        "The model is back as it was before this run.",
        "still there: C:/t/casa.glb (1200 B)",
        "Model#save",
        "printed before the error:\nantes",
    ):
        assert piece in text
    assert "no.glb" not in text and "nothing" not in text


def test_what_was_not_reverted_is_not_claimed():
    ruby = {"ruby": {"class": "X"}, "reverted": False, "deadline_passed": True}
    text = describe(SketchUpError(-32003, "Deadline: still running", ruby), "execute_ruby")
    assert "could NOT be confirmed as reverted" in text and "deadline_s" in text and "is back" not in text
    text = describe(SketchUpError(-32005, "boom", {"reverted": False}), "build_plan")
    assert "could not be rolled back" in text and "were rolled back" not in text


def test_deadline_bounds_are_enforced(run, tmp_path):
    fake = FakeExtension()
    assert _call(run, tmp_path, fake, {"code": "1", "deadline_s": 601}).is_error
    assert "execute_ruby" not in fake.methods()


def test_the_wire_deadline_leaves_room_after_the_code(run, tmp_path, monkeypatch):
    seen = {}

    async def call(self, method, params=None, **kw):
        seen.update(kw, method=method)
        return ANSWER

    monkeypatch.setattr(SketchUpClient, "call", call)
    _call(run, tmp_path, FakeExtension(), {"code": "1", "deadline_s": 200})
    assert seen["deadline_ms"] == 230_000


def test_the_client_hears_that_the_run_is_alive(run, monkeypatch):
    monkeypatch.setattr(rubyrun, "PROGRESS_S", 0.02)
    told = []

    class Ctx:
        async def report_progress(self, done, total, message):
            told.append((done, total, message))

    async def go():
        async with rubyrun.keep_alive(Ctx(), 60, "muros"):
            await asyncio.sleep(0.2)
        n = len(told)
        await asyncio.sleep(0.1)
        return n

    assert run(go()) == len(told) > 1
    assert told[0][1] == 60 and told[0][2].startswith("muros: running")


# --- a SketchUp that cannot answer because it runs somebody's Ruby ---------------------------------------


def test_status_of_a_busy_sketchup_says_so(run, tmp_path):
    async def go():
        fake = FakeExtension(answer_hello=False)
        await fake.start()
        _busy(tmp_path, fake.port)
        bridge = Bridge(make_config(tmp_path, fake.port))
        try:
            async with Client(create_server(bridge)) as client:
                return await client.call_tool("status", {})
        finally:
            await bridge.client.close()
            await fake.stop()

    result = run(go())
    assert not result.is_error, _text(result)
    st = result.structured_content
    assert st["connected"] is True and st["busy"]["label"] == "Plomada: muros"
    assert 55 < st["busy"]["left_s"] <= 58 and "not hung" in st["note"]


def test_a_read_waits_for_the_run_to_end(run, tmp_path):
    async def go():
        fake = FakeExtension(silent={"model_info"})
        await fake.start()
        client = SketchUpClient(make_config(tmp_path, fake.port, read_timeout_s=0.2))
        try:
            await client.call("ping", {}, read_only=True)
            _busy(tmp_path, fake.port, ago=0.0, deadline_s=0.6)
            t0 = time.perf_counter()
            with pytest.raises(Busy) as info:
                await client.call("model_info", {}, read_only=True)
            return time.perf_counter() - t0, str(info.value)
        finally:
            await client.close()
            await fake.stop()

    waited, text = run(go())
    assert 0.5 < waited < 2.0
    assert "past its limit" in text


def test_a_run_past_its_limit_is_unknown_but_not_hung(run, tmp_path):
    async def go():
        fake = FakeExtension(silent={"execute_ruby"})
        await fake.start()
        _busy(tmp_path, fake.port, ago=100)
        client = SketchUpClient(make_config(tmp_path, fake.port))
        try:
            with pytest.raises(OutcomeUnknown) as info:
                await client.call("execute_ruby", {}, read_only=False, deadline_ms=100)
            return str(info.value)
        finally:
            await client.close()
            await fake.stop()

    text = run(go())
    assert "busy, not hung" in text and "job_status" in text and "not replayed" in text


def test_a_stale_or_broken_busy_file_is_ignored(tmp_path):
    cfg = make_config(tmp_path, 7990)
    assert busy_run(cfg) is None
    _busy(tmp_path, 7990, ago=5000)
    assert busy_run(cfg) is None
    (tmp_path / "busy" / "7990.json").write_text("{", encoding="utf-8")
    assert busy_run(cfg) is None


def test_a_busy_sketchup_keeps_its_instance_entry(run, tmp_path, monkeypatch):
    monkeypatch.setattr("plomada_bridge.instances.PROBE_TIMEOUT_S", 0.2)

    async def go():
        fake = FakeExtension(answer_hello=False)
        await fake.start()
        _busy(tmp_path, fake.port)
        entry = tmp_path / "instances" / "42.json"
        entry.parent.mkdir()
        entry.write_text(json.dumps({"port": fake.port, "pid": 42}), encoding="utf-8")
        try:
            found = await list_instances(make_config(tmp_path, fake.port), fake.port)
            return found, entry.exists()
        finally:
            await fake.stop()

    found, kept = run(go())
    assert kept and [(i["pid"], i["busy"]["label"]) for i in found] == [(42, "Plomada: muros")]
