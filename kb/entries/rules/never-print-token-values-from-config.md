---
name: never-print-token-values-from-config
description: "When inspecting ~/.mcp.json or any config holding credentials, output only keys and types, never string values from env or headers."
type: feedback
tags: [kb-learn]
status: active
---

**Why:** A regex-based jq redaction missed a hex token last session and leaked it. The human stated this as a security rule.

**How to apply:** To inspect config, use jq to print keys and types only, for example 'keys' or '(.x|type)'. Never output string values from env or headers, and do not rely on regex redaction.
