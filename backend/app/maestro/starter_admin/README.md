# Admin panel Maestro suite

Maestro flows for the Sharpsell admin panel, a Flutter web app used on a desktop browser. Web only.
Started by Test Pilot; one folder per admin area (`users/`, `global-config/`).

| Path | What it is |
|---|---|
| `subflows/open_admin.yaml` | Opens the panel, logs in when needed, ends on the home screen (`admin_home`). |
| `subflows/login.yaml` | Email + OTP login. Called by `open_admin.yaml` only. |
| `<area>/subflows/start.yaml` | Brings the panel to the area's entry screen. Every flow of the area starts with it. |
| `<area>/<case>.yaml` | One test case. |
| `<area>/web/<case>.yaml` | What actually runs: sets the URL, then runs the case's flow. Written by Test Pilot. |

## Rules

- Select elements by `id:` only. IDs are the panel's `Semantics(identifier:)` values.
- Never write an account or OTP in a flow. Login reads `LOGIN_EMAIL` and `LOGIN_OTP`.
- Changing a setting changes the company's app for everyone. A flow that changes one puts it back at the end.

## An area's start subflow

```yaml
# Start of the <area> cases: log in and go to the entry screen when the panel isn't on it.
appId: ${APP_ID}
---
- launchApp:
    stopApp: false
- runFlow:
    when:
      notVisible:
        id: <entry screen id>
    commands:
      - runFlow: ../../subflows/open_admin.yaml
      # then the steps from the home screen to the entry screen
- extendedWaitUntil:
    visible:
      id: <entry screen id>
    timeout: 30000
```

## The `#e2e=1` switch

Flutter web shows Maestro an empty page until its accessibility tree is on. The panel turns it on when its URL ends
in `#e2e=1`, for example `https://<company host>/admin/#e2e=1`. Test Pilot adds it to the job's URL. Don't use
`?e2e=1`: the panel's router sends a URL with a query to its "invalid path" page.

The panel drops `#e2e=1` from the address bar once it has loaded, so a page reload turns the switch off. To start again,
use `launchApp`, which opens the full URL.

## Running it without Test Pilot

```bash
maestro test -p web -e WEB_URL='https://<company host>/admin/#e2e=1' -e LOGIN_EMAIL=... -e LOGIN_OTP=... users/web
```
