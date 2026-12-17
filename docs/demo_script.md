# DataVista Screenshot Demo Script

This short tour uses only screens represented by the approved screenshots in
`docs/screenshots/`. It does not show a completed import, dashboard analytics,
reports, AI output, or forecasts.

## Before presenting

1. Use an isolated, clean demo workspace; do not connect a real customer
   database or load private data.
2. Keep registration and sign-in fields empty when showing the corresponding
   screenshots.
3. Use a desktop viewport around `1440 x 900` for any live walkthrough.
4. Hide browser profile details, extensions, developer tools, and notifications.
5. Never show passwords, API keys, or session tokens.

## Screenshot references

These five images are present and used in the README gallery:

| Screen | Screenshot |
|---|---|
| Landing page | [landing.png](screenshots/landing.png) |
| Registration form | [registration.png](screenshots/registration.png) |
| Sign-in form | [login.png](screenshots/login.png) |
| Import empty state | [import-empty-state.png](screenshots/import-empty-state.png) |
| Settings dialog | [settings.png](screenshots/settings.png) |

## 0:00-0:35 - Introduce DataVista

"DataVista is a tenant-aware commerce analytics portfolio prototype built with
Flask. It imports transaction files, validates the dataset, produces
database-backed dashboards and reports, and makes data availability visible.

This is a prototype, not a deployed system or audited financial product."

## 0:35-1:10 - Show the public landing page

1. Open `/`.
2. Show the DataVista landing page and its design-only workspace preview.

Say:

"This is the public introduction; the dashboard illustration is explicitly
marked as a design preview, not business data."

## 1:10-1:55 - Show account entry screens

1. Show `/register` with all fields blank.
2. Show `/login` with all fields blank.

Say:

"The captures show the account flows without exposing credentials or personal
account details."

## 1:55-2:35 - Show the import empty state

1. Open `/data-import`.
2. Point out the supported upload formats, required fields, and empty import
   history.

Say:

"This is the pre-import state. No file has been selected or imported in this
capture, so it does not demonstrate a completed validation or import."

## 2:35-3:00 - Show settings

Open the settings dialog and briefly identify dataset details, appearance, and
the import action. The background in the screenshot is intentionally blurred.

## 3:00-3:30 - Close accurately

State that the screenshots cover the public landing and basic account/import
entry screens only. Do not claim that they demonstrate completed imports,
analytics, reports, AI answers, or forecasts; those screens are not represented
in this gallery.
