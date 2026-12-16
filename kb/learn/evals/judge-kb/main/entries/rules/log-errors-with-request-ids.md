---
name: "log errors with request ids"
description: "Include the request id in every error log line so one failed request can be traced"
type: feedback
tags: [logging]
status: active
---

Every error log line carries the request id of the request that failed.

**Why:** Without the id, one failure cannot be tied to its request among thousands of lines.

**How to apply:** Adding or editing an error log call in a request handler: pass the request id.
