# Home Assistant blueprint: kb-learn notice

`kb_learn_notice.yaml` is an automation blueprint for the optional Home Assistant channel of kb-learn. It turns a webhook POST from a laptop into one notification with fixed text.

kb-learn posts only `{"event": "<code>"}`, plus `"days": N` for `token_expiring`. The events are `token_rejected`, `token_expired`, `token_expiring` and `test`. The blueprint owns the wording. It never uses text from the payload, and `days` is turned into an integer and clamped to 0 to 365. An unknown event, a payload that is not a JSON object, or a webhook id without the `notify-` prefix sends nothing.

## Optional per machine

The blueprint is optional for each machine. A machine that cannot reach Home Assistant (for example a work laptop) uses only its own desktop notifications. It needs no automation, no blueprint and no webhook: run `kb-learn notify setup --desktop-only`.

## Import

- By URL: in Home Assistant open Settings > Automations & Scenes > Blueprints > Import Blueprint and paste `https://raw.githubusercontent.com/aaron-vaz/agent-home/main/docs/ha/kb_learn_notice.yaml`.
- By file: copy `kb_learn_notice.yaml` to `<HA config>/blueprints/automation/agent-home/` on the Home Assistant host, then reload the blueprints (or restart). Needs Home Assistant 2024.10.0 or newer.

Then create one automation from the blueprint for each machine.

## Base URL for `kb-learn notify setup`

Pass the LAN URL of Home Assistant, for example `--base-url http://ha-lan-host:8123`. Never pass the public host: a reverse proxy rule answers 404 for `/api/webhook/notify-*` there (see below), and the trigger is `local_only`, so every event sent through the public host is lost and `kb-learn notify test` prints `ha: failed`.

## Form fields

| Field | What to enter |
|-------|---------------|
| Machine name | Shown in the title as `kb-learn <machine>`. |
| Webhook id | The id from `kb-learn notify setup` (it starts with `notify-`). It is the laptop's only credential: treat it like a password and keep it out of the repo and out of chat. |
| Notify action | The action to call. Default `notify.notify`; use `notify.mobile_app_<device>` to reach one phone. |

`local_only` and the POST-only method are fixed in the blueprint, not inputs. The laptop-side steps are in [the runbook](../runbooks.md).

## Three facts

1. Home Assistant answers 200 even when it ignores a webhook (a wrong id, an unknown event, a request from outside the local network). A `notify test` that prints `ha: ok` is not proof. Verify by the notification arriving.
2. `local_only` means a laptop that is off the home network is ignored. Its notices do not arrive until it is back on the LAN.
3. If the public Home Assistant host sits behind a reverse proxy such as Caddy, one rule must answer 404 for `/api/webhook/notify-*` there, so these ids work on the local network only. Never block `/api/webhook/*` as a whole: the companion app on a phone uses that path. The `notify-` condition in the blueprint keeps a wrongly named id from bypassing that rule.

Example Caddy rule, placed in the site block of the public host (here `ha.example.org`; the laptop uses the LAN host instead):

```
@kblearn path /api/webhook/notify-*
respond @kblearn 404
```

## Test the template

In Developer Tools > Template, paste this to see the message for a sample trigger. Change `event` and `days` to try the other cases.

```jinja
{% set trigger = {
     'webhook_id': 'notify-kb-learn-laptop-0123456789abcdef',
     'json': {'event': 'token_expiring', 'days': 7}
   } %}
{%- set days = [[trigger.json.get('days', 0) | int(0), 0] | max, 365] | min -%}
{%- set event = trigger.json.event -%}
{%- if event == 'token_rejected' -%}Reviewer token rejected; run kb-learn token set
{%- elif event == 'token_expired' -%}Reviewer token has expired; run kb-learn token set
{%- elif event == 'token_expiring' -%}Reviewer token expires in {{ days }} day{{ '' if days == 1 else 's' }}; run kb-learn token set
{%- else -%}kb-learn notification test
{%- endif -%}
```

The conditions are one-liners you can paste the same way. Expect `true` for both on the sample above:

```jinja
{{ trigger.webhook_id is string and trigger.webhook_id.startswith('notify-') }}
{{ trigger.json is defined and trigger.json is mapping and trigger.json.get('event') in ['token_rejected', 'token_expired', 'token_expiring', 'test'] }}
```

To test the whole automation, POST to the LAN URL (not the public host, which answers 404) from a machine on the local network. Do not paste the real id into shared logs:

```bash
curl -s -o /dev/null -w '%{http_code}\n' -X POST -H 'Content-Type: application/json' -d '{"event":"test"}' "http://ha-lan-host:8123/api/webhook/<webhook id>"
```

A 200 only says Home Assistant received it. The notification arriving is the proof.
