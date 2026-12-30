# Dashboard MCP server

Lets an assistant see and change a dashboard: which panes a screen shows, its colours, a feed fetched
again, a message typed out on every display, the TV's input; and, where that is turned on, a screen asked for in a
sentence.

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
| `write_message` | The same with a text that the dashboard's own model words, shown while it is written (below) |
| `ask_screen`, `end_screen` | A screen that shows what one sentence asks for, in place of the home screens for a while (below). Only where `[asked-screen] enabled` is set |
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

### A message the dashboard's model writes

An MCP call is one whole request, so an assistant's own words cannot come onto the displays while it
writes them. With `write_message` they are the dashboard's own model's instead. The assistant says what the
text is about (`about`, 500 characters) and gives the facts (`facts`, 2500); the dashboard server asks
its model, and the words show as they come, as in a chat. `seconds` is as for `show_message`, counted from
the last word.

Use it for a text that still has to be worded: a summary, an explanation, a good morning with the day's
plan. For exact words, for somebody else's, or for a call to dinner, use `show_message`. The model
knows only the facts it is given, and is told to add none.

| When | What the displays show |
|---|---|
| At once | `MESSAGE FROM` and the name on the assistant's key; in the frame `A message is being written` and a block that swells and fades |
| At the first word | The text in place of that, by whole words. No thinking, and no marks of markdown |
| At the last | The whole text for its `seconds`, or longer if reading it takes longer, with the countdown |

**Timing**, two requests on 2026-12-29 to a model that thinks first: the first word after 3.8 and 4.4
seconds, 49 and 71 words whole after 4.2 and 4.9, in pieces of 5 to 15 words. Earlier trials took 6 to 18
seconds to the first word. A model whose provider cannot stream (all but `openwebui`) gives its
words in one piece.

**When it goes wrong.** The call answers when the message is over, after 55 seconds at most, and says how
it went:

| What happened | On the displays | What the caller gets |
|---|---|---|
| No answer: refused, not reached, or no word in 40 seconds | `No message came` for 10 seconds, then the screens | An error: the model did not answer |
| An answer with nothing in it | The same | An error: it answered with nothing |
| It stopped half way, went quiet for 20 seconds, or was not done in time | What came, and `Message incomplete` | An error, with the words that show |
| More than 2000 characters | What fitted, and `Message incomplete` | An error: it wrote too much |
| Dismissed, or `clear_message` | The screens, at once | No error: it was taken away. The model is stopped |
| Another message came, from either tool | The new one | No error: it was replaced. The model is stopped |
| No model is set up, or its server failed in the last minute | Nothing changes | An error: no message was begun |

So **a second call while one is being written takes its place**, as a new message always does, and no
word of the first comes back.

The model is the one of `[message] llms` in `dashboard.conf`, else of `[llm] providers`
([ARCHITECTURE.md](ARCHITECTURE.md#models)). Its thinking has to come apart from its answer, in a field of
its own or between `<think>` tags. What it is told is `SYSTEM` in `server/providers/message_writer.py`.

### A message shown while it is written

What `write_message` does inside the dashboard server is open to any program that has a stream of words
(built 2026-12-27). It posts them to the dashboard server (header `X-Dashboard-Action: message`):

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

### A screen from a sentence

Off unless `dashboard.conf` has

```ini
[asked-screen]
enabled = true
```

Without it the assistant is told of no such tool, the server answers no such request, and the page asks for
nothing new. With it, `ask_screen` takes a `sentence` (300 characters), and may say for how many `minutes` (1 to
720; left out, what the sentence says, else `[asked-screen] minutes`, else 60) and on which `display`.

| Step | What happens | How long |
|---|---|---|
| 1 | If the sentence is the name of a saved screen, that screen comes. "Show me the weather, please" is the name of the one that is called "the weather" (`called` in its [description](../frontend/src/deployment/README.md#what-a-saved-screen-is-called)); no model is asked | At once |
| 2 | Else the dashboard's model gets one small question: the sentence, what the saved screens and the feeds are, and no data. It answers with a saved screen, with up to four feeds to make a new one from, or that nothing here has it | Seconds |
| 3 | For a new one the model gets those feeds' data and the LCARS kit's guide, and writes a description that points at the data. A program checks it and sends what it cannot use back, twice at most; the page draws it, out of sight, and reads the drawing | The longest part |
| 4 | It stands. The model is shown its screen in words and may send it once more; that one is taken only if it draws with no more faults | Meanwhile |

- **While it works** every display says `A screen is being made`, headed by the name on the assistant's key. When
  none comes they say `No screen came`, or why nothing here has it, for a few seconds.
- **It goes by itself** when its minutes are over, on each display by its own clock too, so also when the server is
  gone. `CLOSE` on the touchscreen, in the arm of the first frame, ends it on every display, and so does
  `end_screen`. A saved screen has no such key: turning to another screen at the display ends it. A new sentence
  takes the old one's place, and a restart of `dashboard-server` ends it.
- **Where:** a new screen stands on every display unless the call names one; a saved one on its own display.
- **A crisis** by the rules (`critical` in the `alerts` feed) comes first on a new screen, in a frame the program puts
  there. A saved screen gives way to the display's own screens while it lasts. A message covers either.
- **Its figures follow the feeds** without a model: the description says where each one is, and the server keeps
  that data fresh. Old data is said to be old in its frame's bar.

**What the model is given** is what each feed's card allows ([FEED_CARDS.md](FEED_CARDS.md)): nothing marked private,
and nothing the card does not name. The screen points into that same copy, so it cannot show more either.
The model is the one of `[asked-screen] llms`, else of `[llm] providers`. The answers are held to a form
(`response_format` with a JSON schema) where the provider is `openwebui`; `held: false` in its options leaves
that out for a server that refuses it.

**A new screen is made in the browser** of the first display (or of the one display it is for), because only there can
the drawing be checked at its true size. With no page open there the call says so after 15 seconds; a saved screen
needs none.

**What was asked and answered is kept** on the box, one JSON file for each sentence, the newest 200, in
`asked-screens` under `[paths] cache_dir` (`[asked-screen] records_dir` says another folder): the sentence, every
question and answer whole, what went back and why, the descriptions, what the drawing's check found, how long each
part took and how it ended. They hold the feeds' data as the model had it: keep them as you would the feeds.

**Who may ask:** the assistant needs its key. The request behind the tool, `POST /api/screen`, needs none, as with a
message: whoever reaches the dashboard can ask.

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

`server/.venv/bin/python -m pytest server/tests/test_dashboard_mcp.py server/tests/test_message_writer.py`;
the second has a pretend model that streams, and goes wrong in each of the ways above. On 2026-12-26 it was also run
end to end on the Mac: the real dashboard server, this one, and the official MCP client (`mcp`
2.0.0) in both of its connection modes.

A screen from a sentence: `test_asked_screen.py`, `test_asked_route.py` and `test_asked_view.py`, and for the page
`frontend/tests/asked*.test.ts`.
