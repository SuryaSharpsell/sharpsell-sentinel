<!-- version: 1 -->
## Manual vs automation rubric

Copied from the strategy doc "Sharpsell Test Pilot — AI Test Automation Plan". Change it here; every step that classifies test cases uses this file.

Apply these rules in order and stop at the first match. Store each decision with its reason. Every manual case also gets a path to automation, so the manual list shrinks every sprint instead of becoming permanent.

| Order | If the test case… | Type | Example in Sharpsell | What runs |
|---|---|---|---|---|
| 1 | Needs human judgement: visual match to Figma, copy tone, "feels right" | `manual_assisted` | Poster renders as designed in Figma | The AI compares screenshots with Figma frames first; a human checks only the screens it flags |
| 2 | Depends on an outside system whose result the app can't see | `auto_stubbed` + 1 `manual_assisted` per release | Message actually delivered on WhatsApp | Automated up to the share intent and its payload; one real send per release candidate |
| 3 | Needs hardware or OS features a simulator can't fake | `auto_stubbed` where Maestro can; else `manual_assisted` on a real device | Camera capture, biometrics, real push notification | Permission dialogs, setLocation and deep links automated; real camera checked by hand |
| 4 | Is a data or logic rule with many combinations | `auto_lower` + 1 representative E2E | Validation rules for recipient phone formats | Unit or API test covers every combination; one Maestro flow covers the main case |
| 5 | Is a repeatable UI flow with data we control | `auto_e2e` | Choose template → preview → share | Maestro on Android, iOS and web |
| 6 | Is new, risky or has an unclear spec | `manual_exploratory` (time-boxed) | First release of a new feature | The AI writes the session goal and focus areas; findings become new test cases |

**Cost check.** If a case would run fewer than about 3 times a year and its setup is expensive, you may choose `manual_assisted` instead of `auto_e2e`. Show the estimate in the reason: runs × manual minutes vs. build + maintenance minutes.

**Every manual case includes:** the reason, steps, expected result, evidence to capture, the device to use, and what would make it automatable (for example, "needs a QA OTP bypass" or "needs a seeded opted-out recipient").

**Expected mix** once IDs and fixtures exist (an estimate, not a quota): about 65–70% `auto_e2e`, 15% `auto_lower`, 5–8% `auto_stubbed`, and under 10% manual of either kind. If your plan is far from this, check your decisions again.
