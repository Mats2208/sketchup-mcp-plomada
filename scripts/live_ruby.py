"""Live check of execute_ruby 0.8 in a real SketchUp: what the fake in test/support cannot prove.

    uv run python scripts/live_ruby.py              the development SketchUp (scripts/sketchup-dev.cmd, port 7884)
    uv run python scripts/live_ruby.py --user       the SketchUp the bridge would use (with an EMPTY model open)
    uv run python scripts/live_ruby.py undo busy    only the cases whose name contains one of these words

Needs "Allow execute_ruby" ticked by the user, and refuses a model that already holds something. Every case leaves
the model as it found it. Ends with a table and exit code 1 if anything failed.
"""

from __future__ import annotations

import asyncio
import sys
import tempfile
import time
import traceback
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

USER = "--user" in sys.argv
if not USER:
    import dev  # sets the development port and home before the bridge reads them  # noqa: F401

from plomada_bridge.config import load_config  # noqa: E402
from plomada_bridge.connection import SketchUpClient, busy_run  # noqa: E402
from plomada_bridge.errors import BridgeError, SketchUpError, describe  # noqa: E402

BOX = """
box = lambda do |name, x, lid = true, ents = Sketchup.active_model.entities|
  g = ents.add_group
  g.name = name
  f = g.entities.add_face([x.mm, 0, 0], [(x + 1000).mm, 0, 0], [(x + 1000).mm, 1000.mm, 0], [x.mm, 1000.mm, 0])
  f.reverse! if f.normal.z < 0
  f.pushpull(500.mm)
  g.entities.grep(Sketchup::Face).find { |t| t.bounds.min.z > 400.mm }.erase! unless lid
  g
end
m = Sketchup.active_model
"""
COUNT = "Sketchup.active_model.entities.length"
CLEAN = "m = Sketchup.active_model\nm.entities.clear!\nm.pages.to_a.each { |p| m.pages.erase(p) }\nnil"

Case = Callable[["Live"], Awaitable[Any]]
CASES: dict[str, Case] = {}


def case(fn: Case) -> Case:
    CASES[fn.__name__] = fn
    return fn


class Live:
    def __init__(self) -> None:
        self.client = SketchUpClient(load_config())

    async def ruby(self, code: str | None = None, **params: Any) -> dict[str, Any]:
        if code is not None:
            params["code"] = code
        limit = int(params.get("deadline_s", 60) * 1000) + 30_000
        return await self.client.call("execute_ruby", params, read_only=False, deadline_ms=limit)

    async def fails(self, code: str, **params: Any) -> SketchUpError:
        try:
            got = await self.ruby(code, **params)
        except SketchUpError as err:
            return err
        raise AssertionError(f"it should have failed, it answered {got.get('result')!r}")

    async def count(self) -> int:
        return (await self.ruby(COUNT))["result"]

    async def undo(self) -> None:
        await self.client.call("undo", {"steps": 1}, read_only=False)


def check(ok: Any, what: Any) -> None:
    if not ok:
        raise AssertionError(what)


@case
async def same_model_object(s: Live) -> Any:
    """The guards sit on the object active_model returns: it must be one and the same every time."""
    out = await s.ruby(
        "m = Sketchup.active_model\n"
        "[m.equal?(Sketchup.active_model), m.entities.model.equal?(m), m.singleton_methods(false).size > 3]"
    )
    check(out["result"] == [True, True, True], out["result"])


@case
async def watchdog_thread_runs(s: Live) -> Any:
    """Informative: false means deadlines fall back to the sampled TracePoint."""
    out = await s.ruby("Plomada::SU::RubyEval::Watch.threads?")
    check(out["result"] is True, "no threads here: the TracePoint is in use (slower loops, still safe)")


@case
async def value_output_and_units(s: Live) -> Any:
    out = await s.ruby(
        "puts 'ñandú'\n{ l: 1000.mm, p: Geom::Point3d.new(1000.mm, 0, 0), a: args[:x] }", args={"x": [1]}
    )
    check(out["result"] == {"l": 1000.0, "p": [1000.0, 0.0, 0.0], "a": [1]}, out["result"])
    check(out["output"] == "ñandú\n", out["output"])
    check(out["changes"]["summary"].startswith("no change seen"), out["changes"])


@case
async def undo_one_step_after_a_plain_run(s: Live) -> Any:
    out = await s.ruby(BOX + "box.call('caja', 0)")
    row = out["changes"]["created"][0]
    check((row["name"], row["faces"], row["solid"]) == ("caja", 6, True), row)
    check(row["box_mm"] == [[0, 0, 0], [1000, 1000, 500]], row)
    check(out["undo"]["steps"] == 1, out)
    await s.undo()
    check(await s.count() == 0, "one undo did not take the box away")


@case
async def undo_tells_the_truth_of_what_it_cannot_see(s: Live) -> Any:
    await s.ruby("Sketchup.active_model.materials.add('live_undo').color = 'red'\nnil")
    painted = await s.ruby("Sketchup.active_model.materials['live_undo'].color = 'blue'\nnil")
    check(painted["undo"]["steps"] == 1, painted)
    tagged = await s.ruby("Sketchup.active_model.set_attribute('live', 'x', rand)\nnil")
    check(tagged["undo"]["steps"] == 1 and "something else" in tagged["changes"]["summary"], tagged)
    check((await s.ruby("Sketchup.active_model.materials.size"))["undo"] == {"steps": 0}, "a look left a step")
    for _ in range(2):
        await s.undo()
    left = await s.ruby("Sketchup.active_model.materials['live_undo'].color.to_a")
    check(left["result"][:3] == [255, 0, 0], left)
    await s.undo()


@case
async def undo_one_step_with_own_operations(s: Live) -> Any:
    await s.ruby(BOX + "box.call('base', 0)")
    out = await s.ruby(
        BOX + '3.times { |i| m.start_operation("p#{i}", true); box.call("op#{i}", 2000 * (i + 1)); m.commit_operation }'
    )
    check(out["undo"]["steps"] == 1 and "notes" not in out, out)
    check(await s.count() == 4, "4 groups expected")
    await s.undo()
    left = await s.ruby("Sketchup.active_model.entities.map(&:name)")
    check(left["result"] == ["base"], f"after one undo: {left['result']}")
    await s.undo()
    check(await s.count() == 0, "base is still there")


@case
async def undo_survives_empty_operations(s: Live) -> Any:
    await s.ruby(BOX + "box.call('base', 0)")
    out = await s.ruby(
        BOX + "2.times { m.start_operation('nada', true); m.commit_operation }\nbox.call('uno', 2000)\n"
        "m.start_operation('nada', true)\nm.commit_operation"
    )
    check(out["undo"]["steps"] == 1, out)
    await s.undo()
    check(await s.count() == 1, "one undo must leave only base")
    looked = await s.ruby("1")
    check(looked["undo"] == {"steps": 0}, looked)
    await s.undo()  # the run that only looked left no step, so this one takes base
    check(await s.count() == 0, "a run that changed nothing left an undo step")


@case
async def abort_reverts_the_run_so_far_and_says_so(s: Live) -> Any:
    await s.ruby(BOX + "box.call('del usuario', -4000)")
    out = await s.ruby(
        BOX + "box.call('antes', 0)\nm.start_operation('x', true)\nbox.call('fuera', 2000)\nm.abort_operation\n"
        "box.call('despues', 4000)\nm.entities.map(&:name)"
    )
    check(out["result"] == ["del usuario", "despues"], out["result"])
    check(any("back to its beginning" in n for n in out["notes"]), out["notes"])
    check(out["undo"]["steps"] == 1, out["undo"])
    await s.undo()
    check(await s.count() == 1, "the undo must take the run and leave the step before it")
    await s.undo()
    check(await s.count() == 0, "the undo stack was left out of step")


@case
async def failure_reverts_committed_operations(s: Live) -> Any:
    await s.ruby(BOX + "box.call('base', 0)")
    err = await s.fails(
        BOX + "m.start_operation('a', true); box.call('a', 2000); m.commit_operation\n"
        "m.start_operation('b', true); box.call('b', 4000); m.commit_operation\nputs 'antes'\nnil.foo"
    )
    check(err.data["reverted"] is True, err.data)
    check(err.data["ruby"]["line"] == 15 and "nil.foo" in err.data["ruby"]["excerpt"], err.data["ruby"])
    check(err.data["output"] == "antes\n", err.data)
    check(await s.count() == 1, "the failed run left something, or took base with it")
    await s.undo()
    check(await s.count() == 0, "the undo stack was left out of step")


@case
async def syntax_error_has_its_line(s: Live) -> Any:
    err = await s.fails("a = 1\nfoo(\n")
    check(err.data["ruby"]["class"] == "SyntaxError" and err.data["ruby"]["line"] in (2, 3), err.data["ruby"])


@case
async def refusals_and_restored_methods(s: Live) -> Any:
    for code in (
        "Sketchup.active_model.save",
        "UI.messagebox('hola')",
        "UI.inputbox(['a'], ['b'], 'c')",
        "UI.openpanel('x')",
        "Sketchup.quit",
        "Sketchup.file_new",
        "Sketchup.open_file('C:/x.skp')",
        "Sketchup.undo",
        "system('dir')",
        "`dir`",
        "exit!",
    ):
        err = await s.fails(BOX + "box.call('x', 0)\n" + code)
        check("is refused here" in err.message, f"{code}: {err.message}")
    check(await s.count() == 0, "a refused run left something")
    err = await s.fails("exit")
    check("exit was called" in err.message, err.message)
    # looked at from a timer, when no run is active
    await s.ruby(
        "UI.start_timer(0.1, false) do\n"
        "  calls = [UI.method(:messagebox), Sketchup.method(:quit), File.method(:open)]\n"
        "  $live_ruby = calls.map { |x| x.source_location.nil? } +\n"
        "    [Sketchup.active_model.singleton_methods(false).empty?]\nend\nnil"
    )
    await asyncio.sleep(0.6)
    out = await s.ruby("$live_ruby")
    check(out["result"] == [True] * 4, f"not put back: {out['result']}")
    ok = await s.ruby("# exit! system\n'UI.messagebox Sketchup.quit `x`'.size")
    check(ok["result"] == 31, ok["result"])


@case
async def deadline_stops_a_loop(s: Live) -> Any:
    t0 = time.perf_counter()
    err = await s.fails(BOX + "box.call('x', 0)\ni = 0\nloop { i += 1 }", deadline_s=2)
    check(time.perf_counter() - t0 < 6, "it took too long to stop")
    check(err.data["deadline_passed"] and err.data["reverted"], err.data)
    check(await s.count() == 0, "the stopped run left something")
    await asyncio.sleep(1)
    st = await s.client.call("status", {}, read_only=True)
    check(st["job"] is None, st)


@case
async def deadline_stops_a_loop_by_lines(s: Live) -> Any:
    """The fallback for a SketchUp where threads do not run."""
    set_mode = "Plomada::SU::RubyEval::Watch.instance_variable_set(:@threads, %s)"
    await s.ruby(set_mode % "false")
    try:
        err = await s.fails("i = 0\nloop do\n  i += 1\nend", deadline_s=2)
        check(err.data["deadline_passed"], err.data)
    finally:
        await s.ruby(set_mode % "nil")


@case
async def loops_run_at_full_speed(s: Live) -> Any:
    code = "t = Process.clock_gettime(Process::CLOCK_MONOTONIC)\ni = 0\nwhile i < 5_000_000\n  i += 1\nend\n"
    out = await s.ruby(code + "Process.clock_gettime(Process::CLOCK_MONOTONIC) - t")
    check(out["result"] < 1.0, f"5 M turns took {out['result']:.2f} s")
    return f"5 M turns in {out['result']:.2f} s"


@case
async def busy_is_not_hung(s: Live) -> Any:
    other = SketchUpClient(load_config())
    run = asyncio.create_task(s.ruby("t = Time.now\nnil while Time.now - t < 8", label="ocupado"))
    try:
        await asyncio.sleep(2)
        busy = busy_run(s.client.config)
        check(busy and busy["label"] == "Plomada: ocupado", busy)
        info = await other.call("model_info", {}, read_only=True)  # waits for the run, then answers
        check("counts_per_type" in info, info)
        check((await run)["ran_ms"] > 7000, "the run was cut")
        check(busy_run(s.client.config) is None, "the busy file stayed")
    finally:
        await other.close()


@case
async def files_stay_after_a_failure(s: Live) -> Any:
    with tempfile.TemporaryDirectory() as folder:
        d = Path(folder).as_posix()
        err = await s.fails(
            BOX + "box.call('x', 0)\nm.export(args[:d] + '/x.glb', {})\n"
            "m.active_view.write_image(filename: args[:d] + '/x.png', width: 200, height: 100)\n"
            "File.write(args[:d] + '/x.txt', 'a')\nraise 'fin'",
            args={"d": d},
        )
        names = sorted(Path(f["path"]).name for f in err.data["files_written"] if not f.get("missing"))
        check(names == ["x.glb", "x.png", "x.txt"], err.data["files_written"])
        check(err.data["reverted"] is True, err.data)
        check("still there" in describe(err, "execute_ruby"), "the message hides the files")


@case
async def a_file_with_its_library(s: Live) -> Any:
    with tempfile.TemporaryDirectory() as folder:
        lib, main = Path(folder) / "lib.rb", Path(folder) / "casa.rb"
        lib.write_text("module LiveLib\n  def self.z = nil.bar\nend\n", encoding="utf-8")
        main.write_text(
            "require_relative 'lib'\nLiveLib.z if args[:fail]\n"
            "Sketchup.active_model.layers.add('T')\n[__FILE__, __dir__]\n",
            encoding="utf-8",
        )
        out = await s.ruby(path=str(main))
        check(Path(out["result"][0]) == main or out["result"][0].endswith("casa.rb"), out["result"])
        check(out["undo"]["label"] == "Plomada: casa.rb", out["undo"])
        await s.undo()
        try:
            await s.ruby(path=str(main), args={"fail": True})
            check(False, "it should have failed")
        except SketchUpError as err:
            ruby = err.data["ruby"]
            check(ruby["file"].endswith("lib.rb") and ruby["line"] == 2, ruby)
            check(ruby["called_from"].endswith("casa.rb:2"), ruby)


@case
async def changes_replaced_modified_deleted(s: Live) -> Any:
    await s.ruby(BOX + "box.call('muro', 0)\nbox.call('mesa', 3000)\nbox.call('silla', 6000)")
    out = await s.ruby(
        BOX + "by = m.entities.to_h { |g| [g.name, g] }\nby['muro'].erase!\nbox.call('muro', 500)\n"
        "by['mesa'].transform!(Geom::Transformation.translation([0, 1000.mm, 0]))\nby['silla'].erase!\n"
        "m.layers.add('Nuevo')\nm.materials.add('P_prueba')\nm.pages.add('E1')"
    )
    ch = out["changes"]
    check(ch["summary"] == "1 replaced, 1 modified, 1 deleted, scenes, tags, materials", ch["summary"])
    check(ch["replaced"][0]["box_before_mm"][0] == [0, 0, 0], ch["replaced"])
    check(ch["modified"][0]["what"] == ["moved"], ch["modified"])
    await s.undo()
    await s.undo()
    check(await s.count() == 0, "not clean")


@case
async def changes_inside_a_group(s: Live) -> Any:
    await s.ruby(BOX + "g = m.entities.add_group\ng.name = 'casa'\nbox.call('muro', 0, true, g.entities)\n"
                 "g.transform!(Geom::Transformation.translation([10000.mm, 0, 0]))")  # fmt: skip
    out = await s.ruby(BOX + "box.call('puerta', 2000, true, m.entities.first.entities)")
    row = out["changes"]["created"][0]
    check(out["changes"]["summary"] == "1 created" and row["in"] == "casa", out["changes"])
    check(row["box_mm"][0] == [12000, 0, 0], row)
    out = await s.ruby(
        "w = Sketchup.active_model.entities.first.entities.grep(Sketchup::Group).first\n"
        "w.entities.grep(Sketchup::Face).first.erase!"
    )
    row = out["changes"]["modified"][0]
    check(row["what"] == ["geometry"] and row["solid"] is False, out["changes"])
    for _ in range(3):
        await s.undo()


@case
async def warnings_are_found(s: Live) -> Any:
    await s.ruby(BOX + "box.call('igual', 0)")
    out = await s.ruby(
        BOX + "box.call('igual', 0)\nbox.call('abierta', 3000, false)\n"
        "t = m.layers.add('Apagado')\nt.visible = false\nbox.call('oculta', 6000).layer = t\n"
        "m.entities.add_line([0, 9000.mm, 0], [500.mm, 9000.mm, 0])"
    )
    text = "\n".join(out["changes"]["warnings"])
    for piece in ("sit exactly on another", "abierta [4 open edges", 'tag "Apagado"', "drawn loose"):
        check(piece in text, f"missing {piece!r} in: {text}")
    await s.undo()
    await s.undo()


@case
async def thousands_of_groups(s: Live) -> Any:
    made = await s.ruby(
        BOX + "c = m.entities.add_group\nc.name = 'conjunto'\nbox.call('pieza', 0, true, c.entities)\n"
        "d = c.entities.first.definition\n"
        "4000.times { |i| m.entities.add_instance(d, [(i % 80 * 2000).mm, (i / 80 * 2000).mm, 1000.mm]) }",
        deadline_s=300,
    )
    t0 = time.perf_counter()
    quiet = await s.ruby("1")
    whole = time.perf_counter() - t0
    cost = (
        f"4000 objects: {made['changes']['checked_ms']:.0f} ms after the run that made them, {whole:.2f} s an empty run"
    )
    await s.undo()
    check(await s.count() == 0, "one undo must take them all")
    check(quiet["changes"]["summary"].startswith("no change"), quiet["changes"])
    check(whole < 2.5, cost)
    return cost


@case
async def capture_frames_a_box(s: Live) -> Any:
    await s.ruby(BOX + "box.call('x', 0)")
    cam = "c = Sketchup.active_model.active_view.camera\nc.eye.to_a.map { |v| v.to_f.round(3) }"
    before = (await s.ruby(cam))["result"]
    shot = await s.client.call(
        "capture_view",
        {"width": 640, "height": 360, "view": "box", "box_mm": [[0, 0, 0], [1000, 1000, 500]]},
        read_only=True,
    )
    check(shot["bytes"] > 2000, shot["bytes"])
    check((await s.ruby(cam))["result"] == before, "the camera was not put back")
    await s.undo()
    return f"look at it: {shot['path']}"


async def main() -> int:
    s = Live()
    words = [a for a in sys.argv[1:] if not a.startswith("--")]
    failed = 0
    try:
        st = await s.client.call("status", {}, read_only=True, timeout=5)
        versions = f"SketchUp {st['sketchup_version']}, Ruby {st['ruby_version']}, Plomada {st['server_version']}"
        print(f"{versions}, port {st['port']}")
        if not st["allow_ruby"]:
            raise SystemExit("execute_ruby is off: the user enables it in Extensions > Plomada > Settings")
        if not USER:
            await s.ruby(CLEAN)  # the template's figure
        if n := await s.count():
            raise SystemExit(f"the open model has {n} objects: open an empty one (delete the template's figure)")
        for name, fn in CASES.items():
            if words and not any(w in name for w in words):
                continue
            try:
                note = await fn(s)
                print(f"ok    {name}{f': {note}' if note else ''}")
            except (AssertionError, BridgeError, KeyError, IndexError, TypeError) as err:
                failed += 1
                print(f"FAIL  {name}: {type(err).__name__}: {str(err)[:600]}")
                if not isinstance(err, AssertionError | BridgeError):
                    traceback.print_exc()
                # clean, so the next case starts from an empty model
                await s.ruby(CLEAN)
    finally:
        await s.client.close()
    print("everything passed" if not failed else f"{failed} failed")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
