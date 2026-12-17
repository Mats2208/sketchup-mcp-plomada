# Security

Plomada lets an MCP client change the model open in SketchUp and, when the user allows it, run Ruby inside SketchUp. These
are the boundaries it keeps, and the ones it does not.

## Loopback only

The extension listens on `127.0.0.1:7883` (port configurable from 1024 to 65535; a second SketchUp whose port is taken moves
on to the next free one). It refuses to start when the configured host is anything but a loopback literal (`127.0.0.1` or
`::1`). There is no HTTP server, so a web page cannot talk to it through the browser's HTTP stack. A page could open a raw
TCP connection, but it would still have to pass the handshake below. It accepts at most 8 clients at once and closes any
frame larger than 32 MiB.

## Token

- On first load the extension writes `SecureRandom.hex(32)`, 64 hex characters, to `%LOCALAPPDATA%\Plomada\bridge.token`.
  It writes `bridge.token.tmp` first and then renames it, so a reader never sees half a token. The file sits in your
  per-user profile.
- The first frame of every connection must be `hello` with `protocol: 1` and the token, within 10 s. A wrong protocol is
  answered with `-32002` and the socket closes. A wrong or missing token is answered with `-32001` and the socket closes.
  A socket that never says hello is closed after 10 s.
- Tokens are compared in constant time: unequal lengths are rejected first, then every byte is XOR-accumulated.
- The bridge reads the same file. Nothing else needs the token. To rotate it, delete the file and restart SketchUp, then
  restart the MCP client.

## `execute_ruby` runs code with your permissions

`execute_ruby` runs the Ruby an MCP client sends, inside SketchUp, with the permissions of the person who runs SketchUp. It
can read and write any file that person can, and open network connections, as any Ruby script can. Treat it as handing the
client a Ruby console.

**The permission is the user's, and it is given in SketchUp.** It is off by default. It is enabled by ticking **Allow
execute_ruby** in **Extensions > Plomada > Settings** (`Sketchup.read_default("Plomada", "allow_ruby", false)`). No Plomada
tool can tick it: while it is off, every call is answered with `-32010` and a sentence that says where the user can enable
it. Once ticked it stays on, also in later SketchUp sessions, until the user unticks it; `status` reports `allow_ruby`. An agent
that is refused should say what it needs Ruby for and wait, not look for another way in.

**What it refuses, and why.** Plomada does not read the code for forbidden words. For the length of a run it replaces the
calls that would hang or close SketchUp, and refuses them when the code makes them: a word in a comment or in a string is
never a problem. A refusal raises an error, so the run is reverted unless the code rescues it, and `notes` names every
call that was refused.

| Refused call | Why |
|---|---|
| `UI.messagebox`, `UI.inputbox`, `UI.openpanel`, `UI.savepanel`, `UI.select_directory` | A dialog freezes SketchUp and nobody can answer it |
| `Model#save` | It can open the "Purge Unused?" dialog and hang SketchUp; `save_model` purges first and saves with no dialog |
| `Model#close`, `Sketchup.open_file`, `Sketchup.file_new` | They ask to save, or leave the run without its model |
| `Sketchup.quit` | It would close SketchUp |
| `Sketchup.undo` | It would break the undo step of the run; use the `undo` tool, or raise an error to revert the run |
| `system`, `exec`, `spawn`, `fork`, backticks, `exit!` (also as `Kernel.` and `Process.` calls) | The program would hang SketchUp until it ends, and `exec` and `exit!` would close it; run programs from your own shell |

**This is a guard against mistakes, not a sandbox.** The list is short on purpose: it stops only what hangs or closes
SketchUp. It does not stop Ruby from reading, writing or deleting any file the user can, from opening network connections,
from loading other code (`load`, `require`) or from starting a program another way (`IO.popen`, for instance). Allow it only
for a client and a session you trust, and keep a copy of models you care about.

**Limits of a run.** `deadline_s` (60 s by default, 1 to 600) ends the run when it passes: a watchdog thread raises in the
running Ruby, or, where threads do not get to run, a `TracePoint` that looks at the clock every 256 lines does. A single
native SketchUp call already running cannot be interrupted, so the deadline lands when it returns. The code is limited to
1 MiB, and what it prints (and the value it returns) to 256 KiB; the answer shows less and keeps the rest in a file in the
temp folder.

**What undo does and does not do.** A run is one undo step, and an error reverts the whole run. That restores the model, not
the world:

- Files the run wrote stay. `files_written` lists them, up to 20, with their size; undo never deletes a file.
- Shadows, style and camera are not reverted by undo, and `changes` does not watch them.
- Whatever the code did outside the model (a program, a network call, another file) is not undone.

## The toolbox shares one permission

`toolbox` is one MCP tool that runs any of 35 others: the plan builders, their edits, `reset_plomada`, `write_plan_dxf`,
`convert_version`, `add_underlay`, `library_prepare`, `job_cancel` and the rest. Each keeps its own validation, but a client
that allows `toolbox`, once or always, allows every tool inside it: the harmless reads as much as those that replace or erase
what is in the model or write files. `toolbox` is annotated as destructive and not read-only, since some of what it runs is.

It does not reach `execute_ruby`, nor any other tool of the list: `toolbox` refuses them ("call it directly"), so the
permission for Ruby stays separate. Where you want the client to ask tool by tool, set `PLOMADA_TOOLS=all` in the
environment of the server: the 51 tools are then listed one by one, each with its own read-only, destructive and idempotent
annotations.

## Audit log

Every job adds one line to `%LOCALAPPDATA%\Plomada\audit.log`: UTC timestamp, client id, method, duration and outcome. Jobs
are the calls that build, edit or export (`execute_ruby` among them) and `look`; plain reads are not logged. Params, code and
the token are never written: the log
says that `execute_ruby` ran and how it ended, not what it ran. The file rotates to `audit.log.1` at 5 MiB. The settings
dialog shows the last 20 lines.

## No network, no telemetry

The only socket is the loopback one above. Plomada makes no outbound connections and sends no telemetry (the code a user
allows through `execute_ruby` is another matter).

## Reporting a vulnerability

Open a private security advisory on the repository:
<https://github.com/Mats2208/plomada-sketchup-mcp/security/advisories/new>.
