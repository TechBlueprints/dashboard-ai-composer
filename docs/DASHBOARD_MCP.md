# Dashboard MCP server

Lets an assistant see and change a dashboard: which panes a screen shows, its colours, a feed fetched
again, a message typed out on every display, the TV's input. 

| Part | Where |
|---|---|
| The server | `server/dashboard_mcp.py`: MCP over HTTP, `POST /mcp`, port 8770, standard library only |
| Layouts set through it | `/var/lib/dashboard-mcp/<dashboard>.<formfactor>.json` (`server/providers/layout/custom.py`) |
| What shows them | `StaticLayoutProvider`, when `[layout] custom_dir` is set |
| Service and firewall files | `config/common/mcp/` |

## Tools

| Tool | What it does |
|---|---|
| `get_status`, `list_panes`, `get_layout`, `check_layout` | Read only |
| `set_layout` | Shows a layout at once, after the same checks as the hand-written ones |
| `set_theme` | Colours and night mode only |
| `undo_layout` | Takes the last change back; the last 20 are kept |
| `reset_layout` | Back to the hand-written layout; can be undone too |
| `refresh_feed` | Fetches one feed again |
| `show_message`, `clear_message` | Covers every display with a short message for a while (below) |
| `switch_tv_input` | Puts the TV on this dashboard, or back on what it was on |

TV casting is not among them: it has not been tried on a real TV.

**On an LCARS screen the panes are fixed.** A state with `"screen": "lcars"` is drawn by that
design and its slots do not show, so there the assistant can change the colours, the timing and which
display it is on. To choose panes it has to take that setting out, which replaces the LCARS look
on that display. The tools tell it so.

LCARS is one look of the pane catalogue's `"looks"` list, and the only one the composer brings.
The server reads that list when it is asked for its tools: `set_theme` offers `<look>` and
`<look>_until` for each look in it (so `lcars` and `lcars_until`), with that look's own themes,
and the opening instructions name each look. A deployment that brings another look
(`frontend/src/deployment/README.md`) gets its colours in the same tool.

### A message

`show_message` takes `text` (200 characters on 6 lines at most), `seconds` (10 to 3600, 60 if left out)
and `sender`, the first name of the person whose words they are when the assistant passes somebody's on. The words
come one at a time, in letters as large as fit, on every display at the same moment, about 5 seconds after
the call, and each new line waits a second for the one before it to be read; then the screens go on as
before. A new message takes the old one's place.

- **How long:** the tool tells the assistant to leave time to notice it, walk over and read it twice: 60 seconds for
  a line or two, 120 or more for a joke, a longer text or when somebody is called over.
- **Taking it away:** the `DISMISS` button on the touchscreen (the first display), on every display at
  once. A touch anywhere else does nothing: until 2026-12-27 any touch took it away, and a child's did
  after ten seconds. A restart of `dashboard-server` takes it away too: it is kept in memory only.
- **The countdown**, in the bottom bar: blocks of a round length each (5 seconds to 10 minutes, six at most) that go out from
  the right. Each says how much time is left when it is the last one lit, and the exact time stands beside
  them.
- **The look:** the frame of the display's own look, in its theme (`frontend/src/looks/index.ts`).
  LCARS's is `frontend/src/lcars/MessageFrame.tsx`, and a display of packed panes gets it too. In
  the `ziggy` theme it is lime for words an LLM made, headed `MESSAGE FROM` and the name on the
  assistant's key, and cyan for a person's, headed with their name.
  Only the typing is still the "Do not seek blame" console's of Star Trek: Picard, season 3.

The MCP server hands it to the dashboard server (`POST /api/message`, `providers/screen_message.py`),
which puts it out as the feed `message`; `frontend/src/ScreenMessage.tsx` draws it. It needs the page,
the dashboard server and the MCP server all from the same version.

### A message shown while it is written

A model's words can also come onto the displays as it writes them, as in a chat. Built 2026-12-27; no
tool uses it yet, because an MCP call is one whole request and cannot bring its text in pieces. Whoever
has the stream posts it to the dashboard server (header `X-Dashboard-Action: message`):

| `POST /api/message/stream` | What it does |
|---|---|
| `{"seconds": 60}` | Begins one; the answer has its `id`. Nothing shows before the first word |
| `{"id": …, "more": "text"}` | Adds what was written since. 410: it is gone (dismissed, replaced, too long), stop |
| `{"id": …, "end": true}` | It is whole. With `"broken": true` it says `Message incomplete` |

- Only finished words show, on every display, about 15 ms after they were sent (measured on the Mac).
  The page holds `GET /api/message/events` open for this; without it, it falls back to asking every 3
  seconds, and the words come in lumps.
- The look is an LCARS frame in the display's own theme (`frontend/src/lcars/MessageFrame.tsx`,
  the kit's running text widget): the letters get smaller as the text needs room, then
  lines move up at reading speed.
- 2000 characters at most. It stays for its `seconds` after the last word, or longer if reading it takes
  longer. With no new word for 20 seconds it counts as broken.
- On a box, nginx has to pass the events on unbuffered. The server asks it to, and a plain `proxy_pass`
  needs nothing for it (seen on a box 2026-12-27): `curl -N http://localhost/api/message/events` answers
  at once, then `: still here` every 15 seconds. nginx may not cut a silent connection sooner than that.

## What keeps it safe

- The hand-written layouts are never written. A custom layout that stops being valid, for instance
  after a pane is removed, is passed over and the hand-written one shows.
- A layout with faults changes nothing. One that the dashboard does not take within 8 seconds is
  put back.
- Every request needs a key, and requests from web pages are refused. The key travels as plain
  HTTP: keep both machines on a network of your own, or in a tunnel.
- The firewall lets in the one machine that may call it (its address is in both host files), and the service's own
  `IPAddressAllow` says the same again.
- It runs as a user of its own that can write one directory. If it stops, the dashboard goes on.
- Each change is in the journal with who and why: `journalctl -u dashboard-mcp`.

A deploy does not remove a custom layout: after changing a hand-written one, use `reset_layout`, or
the change will not be seen.

## Install

On the box, as root, with the repo's files in place (`dashboard_mcp.py` in `/usr/local/bin`,
`providers/layout/` and `dashboard.conf` updated):

1. `/etc/dashboard/mcp.env`, mode 0600: `DASHBOARD_MCP_KEYS=assistant:<openssl rand -hex 32>`. The
   name before the colon is the caller's: it is kept with each change, and a message is headed with
   it. Keep the key where your other secrets are.
2. `config/common/mcp/dashboard-mcp.service` to `/etc/systemd/system/`, then
   `systemd-analyze verify` on it.
3. `config/common/mcp/dashboard-mcp.nft` to `/etc/nftables.d/`, `nft -c -f /etc/nftables.conf`,
   then `systemctl restart nftables`.
4. `systemctl daemon-reload`, `systemctl restart dashboard-server`,
   `systemctl enable --now dashboard-mcp`.
5. From the calling machine: `curl http://<the box>:8770/health`. A timeout with the service running means the
   request arrives from another address than the one in the host files, or is stopped on the way.

## Remove

`systemctl disable --now dashboard-mcp`, delete `/etc/nftables.d/dashboard-mcp.nft` and restart
nftables. Taking `custom_dir` out of `dashboard.conf` and restarting `dashboard-server` brings the
hand-written layouts back; so does `reset_layout` before that.

## Tests

`server/.venv/bin/python -m pytest server/tests/test_dashboard_mcp.py`. On 2026-12-26 it was also run
end to end on the Mac: the real dashboard server, this one, and the official MCP client (`mcp`
2.0.0) in both of its connection modes.
