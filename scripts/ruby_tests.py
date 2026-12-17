"""Runs the Ruby suite (test/) on the Ruby inside SketchUp: no Ruby to install, and SketchUp is not opened.

    uv run python scripts/ruby_tests.py                      every test
    uv run python scripts/ruby_tests.py test/test_plan.rb    one file (any .rb works)

It loads SketchUp's own Ruby DLL into this process. With a Ruby 3.2 installed, `ruby -Itest test/run_all.rb` is
the same suite on the real Minitest. SKETCHUP_DIR names the folder of SketchUp.exe when it is not the default.
"""

from __future__ import annotations

import ctypes
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def find_sketchup() -> Path:
    if given := os.environ.get("SKETCHUP_DIR"):
        return Path(given)
    base = Path(os.environ.get("PROGRAMFILES", "C:/Program Files")) / "SketchUp"
    for folder in sorted(base.glob("SketchUp 20*"), reverse=True):
        for candidate in (folder / "SketchUp", folder):
            if list(candidate.glob("x64-ucrt-ruby3*.dll")):
                return candidate
    raise SystemExit("no SketchUp with a Ruby DLL found; set SKETCHUP_DIR to the folder of SketchUp.exe")


def run(args: list[str]) -> int:
    home = find_sketchup()
    os.add_dll_directory(str(home))
    ruby = ctypes.CDLL(str(next(home.glob("x64-ucrt-ruby3*.dll"))))
    lib = home / "Tools" / "RubyStdLib"
    include = [lib, lib / "platform_specific", ROOT / "scripts" / "minitest_lite", ROOT / "test"]
    words = ["ruby", "--disable=gems", *(w for p in include for w in ("-I", p.as_posix())), *args]
    buffers = [ctypes.create_string_buffer(w.encode()) for w in words]
    argv = (ctypes.c_char_p * (len(words) + 1))(*[ctypes.cast(b, ctypes.c_char_p) for b in buffers], None)
    argc = ctypes.c_int(len(words))
    pointer = ctypes.cast(argv, ctypes.POINTER(ctypes.c_char_p))
    ruby.ruby_sysinit(ctypes.byref(argc), ctypes.byref(pointer))
    ruby.ruby_init()
    ruby.ruby_options.restype = ctypes.c_void_p
    ruby.ruby_options.argtypes = [ctypes.c_int, ctypes.c_void_p]
    ruby.ruby_run_node.argtypes = [ctypes.c_void_p]
    return int(ruby.ruby_run_node(ruby.ruby_options(len(words), ctypes.cast(argv, ctypes.c_void_p))))


if __name__ == "__main__":
    code = run(sys.argv[1:] or [(ROOT / "test" / "run_all.rb").as_posix()])
    sys.stdout.flush()
    os._exit(code)  # Ruby is already down; Python must not unload its DLL
