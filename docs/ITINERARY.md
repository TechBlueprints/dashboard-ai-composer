# Trip itinerary

One JSON file, `[itinerary] file` in the config (`/etc/dashboard/itinerary.json`),
holds the plan. The dashboard only reads it, and looks for changes every minute, so
replacing the file needs no restart. It feeds the agenda, the location, and which
park's photos come first.

It says where people are and when, so keep it out of version control, and leave
confirmation numbers and guest names out of it. The
dashboard has no login: it passes on only the keys listed here.

```json
{
  "trip_name": "Example Trip",
  "as_of": "2030-06-07T07:00:00-04:00",
  "status": "ok",
  "flights": {
    "arrival": {"airport": "MCO", "date": "2030-06-01", "time": "12:00", "airline": "Example Air", "flight": "EX100"}
  },
  "hotels": [
    {"name": "Example Lodge", "check_in": "2030-06-01", "check_out": "2030-06-10", "lat": 28.50, "lon": -81.30}
  ],
  "days": [
    {
      "date": "2030-06-07",
      "label": "Day 7 — EPCOT",
      "park": "EPCOT",
      "park_hours": "9 AM – 9 PM",
      "park_reservation": true,
      "items": [
        {"time": "13:00", "name": "Example Grill", "type": "dining", "confirmed": true, "party": 4},
        {"time": "14:00", "end": "15:00", "name": "Example Coaster", "type": "lightning_lane", "pass": "single"}
      ]
    }
  ]
}
```

The park names, their colours on the agenda, the park-first photo order and the
`lightning_lane` item type are for Walt Disney World: the dashboard knows that resort's four parks
and no other. A plan for anywhere else leaves `park` out and loses nothing else.

Every key is optional except a day's `date` and an item's `name`. What is missing is
left out, and a day that is not in the file shows "No plans for today".

| Key | Where | Meaning |
|-----|-------|---------|
| `as_of` | top | When the plans were last checked, with the UTC offset. After 18 hours the agenda says they may be out of date and leaves out Lightning Lane times |
| `status` | top | `ok`, `signin_needed`, `blocked` or `error`: how the last automatic check went |
| `park` | day | The park of the day: `Magic Kingdom`, `EPCOT`, `Hollywood Studios` or `Animal Kingdom`. It sets the agenda's color and which park's photos come first |
| `parks` | day | The same for several parks, first one first. Wins over `park`; `[]` means no park |
| `park_reservation` | day | `true` or `false`. Leave it out when not known |
| `time`, `end` | item | 24-hour local time. An item without `time` is listed last |
| `type` | item | `lightning_lane`, `dining`, `lounge`, `show`, `ride`, `event`, `activity`, `hotel`, `travel`, `flight` |
| `confirmed`, `warning` | item | A check mark, or "Needs booking" |
| `description`, `place`, `park`, `pass`, `party` | item | The small line under the name. `pass` is `single` or `multi`; `party` is a head count |
| `source` | item | Who wrote the item: `my-plans` for a generated one, `playbook` for one from the trip notes, absent for one typed by hand |

The server adds to each item the minutes until it starts, and to the plan the next item and the days left
([FEED_CARDS.md](FEED_CARDS.md#worked-out-figures)).

The day's flight is added by itself. A file that cannot be read leaves the last good
plan on the screen, with a warning.
