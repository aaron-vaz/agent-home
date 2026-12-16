---
name: "use utc timestamps in storage"
description: "Store every timestamp in UTC and convert to local time only when showing it to a person"
type: feedback
tags: [time, storage]
status: active
---

Store all timestamps in UTC. Convert to a local zone only at display time.

**Why:** Mixed zones in storage cause off-by-hours bugs around daylight saving changes.

**How to apply:** Writing a column, field or file that holds a time: use UTC.
