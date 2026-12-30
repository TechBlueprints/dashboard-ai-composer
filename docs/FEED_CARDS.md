# The card of a feed, and the table of lines

A feed's data is numbers and words with nothing beside them: `"wind_gust": 9`, `"level": 34`. Its **card** says
the rest, once, for the page, the alerts and any program or model that reads the feed.

| What the card says | Such as |
|---|---|
| What each field is | "The charge of the emptiest battery" |
| Its unit, and the one people read | °C, shown in °F. A wind is km/h from one source and m/s from the other |
| Which line of the table it is held against | A grey tank's level against `waste` |
| How old the feed may be | 30 minutes for the power system |
| What a model is given of it, and what it may not have | Not the messages between a student and the teachers |
| What people call it | "the tanks", "the water" |

A card is one small file, `<feed>.card.json`, beside the provider the feed is from: for instance
[victron.card.json](../server/providers/hardware/victron.card.json). `server/providers/cards.py` reads them all
when the server starts, and `server/tests/test_feed_cards.py` fails when a feed has a field its card does not name.

## A card

```json
{
  "feed": "pool",
  "title": "Pool",
  "about": "The pool's water and its pump.",
  "called": ["the pool", "can we swim"],
  "old_after_minutes": 15,
  "fields": {
    "water": {"is": "The water's temperature", "unit": "°C", "shown": "°F"},
    "pump": "Whether the pump runs",
    "tanks[].level": {"is": "How full the tank is", "unit": "%", "line": "fresh_water"},
    "tanks[].serial": {"is": "The maker's number", "model": false},
    "keyholder": {"is": "Who has the key", "private": true}
  }
}
```

| Key | Meaning |
|---|---|
| `title` | What its readings are, in a word. A pane with several feeds says `Power stale since 7:42 AM` with it |
| `old_after_minutes` | Older than this, the page says since when. This is the one place for it |
| `gone_after_minutes` | Older than this, nothing in it is worth acting on, and it raises no alert. 1440, a day, if it does not say |
| `never_old_because` | In place of `old_after_minutes`: why its data does not age |
| `for_screens` | `false`: no new screen is made from it when one is asked for in a sentence (the settings, the layout, photos) |
| `more_lines` | Lines for what the page works out of the feed, such as a load as a share of its circuit |

A field's name is its path in the data: `[]` is each entry of a list and `*` any key. `**` is whatever else is
there, for an answer that is handed on as it came. A field is a sentence, or an object:

| Key | Meaning |
|---|---|
| `is` | What it is, in plain words |
| `unit` | The unit in the data; `{"open-meteo": "km/h", "tempest-station": "m/s"}` where that depends on the data's `source` |
| `shown` | The unit people read. The server and the page change °C to °F, and m/s and km/h to mph |
| `line` | Its line in the table; or by what the entry itself says, the first that fits: `{"by": "type", "pick": [["waste\|black", "waste"], ["", "fresh_water"]]}` |
| `model` | `false`: a model has no use for it |
| `private` | `true`: a model may not have it |
| `open` | `true`: what is inside it is not described |

`Cards.of("pool").for_model(data)` gives the part of the data a model may have. What the card does not name is
left out of it. A model that makes a [screen from a sentence](DASHBOARD_MCP.md#a-screen-from-a-sentence) is given
its feeds this way, in the units people read, with what each field is and its line from the table in words
(`server/providers/asked_view.py`); `title`, `about` and `called` are what it chooses the feeds by.

## The table of lines

`server/providers/lines.json` has where each kind of reading turns to a `concern`, a `warning`, `serious` or a
`crisis`. The LCARS screens, the plain panes and the alerts all go by it; there is no other. An alert is a reading
that is serious (`warning` in the `alerts` feed) or a crisis (`critical`).

A deployment sets its own in `dashboard.conf`. One written there takes the whole place of the table's line of that name:

```ini
[lines]
grade = concern < 80, warning < 70, serious < 60
```

A step that is left out is never reached. One that cannot be read is said in the log, and the table's own stays.

## What the page gets

The part a page needs goes out in the feed's envelope as `card`: the title, the ages, the units and the lines.
`frontend/src/lib/feedCard.ts` reads it. A reading whose unit is not known has no figure and no level.
The card counts in the feed's version, so an open page hears of a line that was moved.

The page and the server are to be deployed together: a new page shows no level for a feed that an older server sends
without a card.

## Worked-out figures

Some sums depend on the clock or on several readings. The server does them (`server/spool/worked_out.py`), puts
them in the feed, and does them again at each reading:

| Feed | Field | What it is |
|---|---|---|
| `itinerary` | `day.items[].minutes_until` | Minutes until each thing of the day, below 0 once it has started |
| | `worked_out.next` | The next thing: `name`, `time`, `minutes_until` |
| | `worked_out.days_left` | Days of the trip after today |
| `victron` | `worked_out.solar_watts` | What all the solar chargers make together |
| `weather` | `worked_out.coldest_24h` | The coldest of the next 24 hours, and its hour |
| | `worked_out.freezes_at` | The first of them at freezing or below, or null |

Two are left out on purpose. The hours a battery lasts: it is not known whether the `capacity_ah` that a battery
sends is its whole size or what is left in it. When to leave for a booking: a plan's entries have no position
and no drive time.

## A feed of your own

Write its card beside your module and name it when you add the feed ([REGISTRY_AND_EXTENSIONS.md](REGISTRY_AND_EXTENSIONS.md)):

```python
add("pool", read_pool, "time=5m", inference=label("procedural", "Readings from a sensor."),
    card=Path(__file__).with_name("pool.card.json"))
```

A feed without one is taken, and the log says so. The log also names, once, any field that a card does not.
