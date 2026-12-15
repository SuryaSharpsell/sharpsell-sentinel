/** Maestro's error messages in words anyone on the team can follow.
 *
 *  explain() turns the dozen or so messages Maestro writes ("Element not found: Id matching regex: x, Enabled",
 *  "Assertion is false: id: x is visible", an app that won't launch...) into a headline and, when it helps, a likely
 *  cause. Anything it doesn't recognise (including the AI's own failure notes, already in plain words) is passed
 *  through unchanged. stepOf() finds which test-case step a failing command belongs to, from the flow's
 *  `# Step N: ...` comments. */

export interface Plain {
  headline: string;
  hint?: string;
  platform?: string; // "Android", "iOS", "Web" when the message started with one
  known: boolean; // false: headline is the original text
}

const ORDINAL = ["first", "second", "third", "fourth", "fifth", "sixth", "seventh", "eighth", "ninth", "tenth"];
// the last word of an ID that says what kind of thing it is
const KINDS = new Set([
  "button", "field", "checkbox", "banner", "popup", "dialog", "message", "list", "section", "form", "header", "card",
  "title", "value", "label", "icon", "tab", "toggle", "switch", "sheet", "chip", "link", "image", "menu", "input",
  "screen", "page", "tile", "badge", "error", "empty", "loader", "spinner",
]);
// the last word of an ID that is what a button does
const ACTIONS = new Set([
  "continue", "next", "send", "submit", "save", "done", "open", "back", "close", "confirm", "share", "cancel", "add",
  "search", "retry", "skip", "ok", "edit", "delete", "remove", "select", "login", "logout", "upload", "download",
]);

const cap = (s: string) => s.charAt(0).toUpperCase() + s.slice(1);

/** An element ID as words: commwiz_share_recipient_continue → the "Continue" button (share recipient). */
export function idName(id: string): string {
  const words = id.split(/[_\-.]+/).filter(Boolean);
  if (words.length > 2) words.shift(); // the feature's prefix (commwiz_...)
  const last = words[words.length - 1]?.toLowerCase() ?? "";
  if (/^\d+$/.test(last)) {
    const n = Number(last);
    const of = words.slice(0, -1).join(" ");
    return `the ${ORDINAL[n] ?? `#${n + 1}`} item in the ${of} list`;
  }
  const stepAt = words.findIndex((w) => w.toLowerCase() === "step");
  if (stepAt >= 0 && stepAt < words.length - 1) return `the "${cap(words.slice(stepAt + 1).join(" "))}" screen`;
  if (ACTIONS.has(last)) {
    const where = words.slice(0, -1).join(" ");
    return `the "${cap(last)}" button${where ? ` (${where})` : ""}`;
  }
  const KIND_WORD: Record<string, string> = { empty: "empty-list message", error: "error message", loader: "loading spinner" };
  if (KINDS.has(last) && words.length > 1) return `the "${cap(words.slice(0, -1).join(" "))}" ${KIND_WORD[last] ?? last}`;
  return `"${cap(words.join(" "))}"`;
}

const text = (t: string) => `the text "${t.replace(/\|/g, '" or "')}"`;

type Rule = [RegExp, (m: RegExpMatchArray) => Omit<Plain, "known" | "platform">];

const RULES: Rule[] = [
  [/Element not found: Id matching regex: ([^,\s]+), Enabled/i, (m) => ({
    headline: `${cap(idName(m[1]))} never became tappable: it was greyed out, or not on the screen.`,
    hint: "Usually a step before it didn't finish (a required field left empty, nothing picked), so it stayed disabled.",
  })],
  [/Element not found: Id matching regex: ([^,\s]+)/i, (m) => ({
    headline: `Couldn't find ${idName(m[1])} on the screen.`,
    hint: "The app was probably on a different screen, or slower than the flow waited for.",
  })],
  [/Element not found: Text matching regex: (.+?)(?:, Enabled)?$/im, (m) => ({
    headline: `Couldn't find ${text(m[1])} on the screen.`,
    hint: "The app was probably on a different screen, or the wording has changed.",
  })],
  [/Assertion is false: id: ([^\s]+) is not visible/i, (m) => ({
    headline: `${cap(idName(m[1]))} was on the screen when it shouldn't have been.`,
  })],
  [/Assertion is false: id: ([^\s]+) is visible/i, (m) => ({
    headline: `Expected to see ${idName(m[1])}, but it didn't appear.`,
    hint: "The app was probably on a different screen, or slower than the flow waited for.",
  })],
  [/Assertion is false: "(.+)" is not visible/i, (m) => ({ headline: `${cap(text(m[1]))} was on the screen when it shouldn't have been.` })],
  [/Assertion is false: "(.+)" is visible/i, (m) => ({
    headline: `Expected to see ${text(m[1])}, but it didn't appear.`,
    hint: "The app was probably on a different screen, or the wording has changed.",
  })],
  [/Assertion is false: (.+)/i, (m) => ({ headline: `A check didn't hold: ${m[1]}.` })],
  [/Package (\S+) is not installed|Failed to get app binary directory|No such file or directory/i, () => ({
    headline: "The app isn't installed on this device.",
    hint: "Install the build on the device (Run & fix → device → build), then run again.",
  })],
  [/failed to launch|FBSOpenApplicationServiceErrorDomain|The request to open .* failed|Unable to launch app/i, () => ({
    headline: "The app wouldn't open on the device.",
    hint: "Check that the right build is installed and the simulator is unlocked, then run again.",
  })],
  [/Activity not started, unable to resolve Intent|act=android\.intent\.action\.VIEW dat= ?\}/i, () => ({
    headline: "The link the flow opens didn't work.",
    hint: "It may be empty (a test-data value not filled in) or the app doesn't handle that link.",
  })],
  [/Could not retrieve hierarchy|UiAutomation not connected|driver.*(?:not|didn't) start|Connection refused/i, () => ({
    headline: "Maestro lost contact with the device.",
    hint: "Not a problem with the app or the flow. Run it again; restart the device if it keeps happening.",
  })],
  [/No CDP page target/i, () => ({
    headline: "The browser for the web test wasn't open.",
    hint: "Run it again; Test Pilot opens a fresh browser each run.",
  })],
  [/Unknown Property: (\w+) at (\S+)/i, (m) => ({
    headline: `The flow file has a mistake: "${m[1]}" isn't something Maestro understands (${m[2]}).`,
    hint: "Fix the YAML, or let the AI fix the flow.",
  })],
  [/runFlow file (\S+) does not exist|runs (\S+), which does not exist/i, (m) => ({
    headline: `The flow runs ${m[1] ?? m[2]}, which doesn't exist.`,
    hint: "Fix the path in the YAML, or let the AI fix the flow.",
  })],
  [/^(?:Timeout|Timed out)\b/i, () => ({ headline: "A step took too long and was stopped.", hint: "The app or device may be slow; run it again." })],
];

export function explain(error: string): Plain {
  let msg = (error ?? "").trim();
  let platform: string | undefined;
  const p = msg.match(/^(Android|iOS|Web|web):\s*/);
  if (p) {
    platform = p[1] === "web" ? "Web" : p[1];
    msg = msg.slice(p[0].length);
  }
  for (const [re, make] of RULES) {
    const m = msg.match(re);
    if (m) return { ...make(m), platform, known: true };
  }
  return { headline: msg, platform, known: false };
}

/** What a failing command acts on: an ID, else a quoted or matched text. */
function targetOf(at: string, error: string): string | null {
  const id = (error.match(/Id matching regex: ([^,\s]+)/i) ?? error.match(/id: ([\w.\-]+)/) ?? at.match(/id:\s*([\w.\-]+)/i)
    ?? at.match(/idRegex"?:\s*"([^"]+)"/))?.[1];
  if (id) return id;
  return (error.match(/Text matching regex: (.+?)(?:, Enabled)?$/im) ?? error.match(/"(.+)" is (?:not )?visible/)
    ?? at.match(/textRegex"?:\s*"([^"]+)"/) ?? at.match(/"([^"]+)"/))?.[1] ?? null;
}

const STEP_NOTE = /^\s*#\s*(?:case\s+)?step\s+(\d+)\s*[:.)\-–]?\s*(.*)$/i;

/** The test-case step ("Step 3: Pick the recipient and continue") a failing command belongs to, from the flow's
 *  `# Step N:` comments: the last one before the first line that uses the command's ID or text. */
export function stepOf(yaml: string | undefined, at: string, error: string): string | null {
  if (!yaml) return null;
  const target = targetOf(at, error);
  if (!target) return null;
  let step: string | null = null;
  for (const line of yaml.split("\n")) {
    const m = line.match(STEP_NOTE);
    if (m) {
      step = `Step ${m[1]}${m[2].trim() ? `: ${m[2].trim().replace(/\$\{[^}]+\}/g, "…")}` : ""}`;
      continue;
    }
    if (!line.trim().startsWith("#") && line.includes(target)) return step;
  }
  return null;
}
