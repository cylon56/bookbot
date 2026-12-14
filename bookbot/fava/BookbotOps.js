// The Bookbot page: one button for each operation that has a `ui` label, with a text box before it for each field
// that the operation needs (task.run: the name of the task). A click runs the operation through the
// extension endpoint and shows the JSON answer. An operation that writes runs as a dry run first; a real write
// asks the person to type the confirmation word.
//
// Each request goes through ctx.api, the API that Fava gives to the script of an extension. It knows the base URL of
// the book, also when Fava runs under a URL prefix (`fava --prefix`). It sends a JSON body with
// `Content-Type: application/json`. The endpoint refuses a POST without that type (bookbot.fava.guard).

const READ_ONLY = "Fava refused the request (HTTP 401). Fava runs with --read-only, so no operation can run here.";

async function run(api, op, input, confirm) {
  const response = await api.request("run", "POST", undefined,
    { name: op.name, input, confirm, surface: "ui" }, "raw");
  if (response.status === 401) return { ok: false, error: READ_ONLY };
  return response.json();
}

function failed(result) {
  // bookbot answers {ok: false, error}. Fava answers an uncaught error with application/problem+json.
  return result.ok === false || (result.title !== undefined && result.ok === undefined);
}

function show(out, text) {
  out.textContent = text;
}

// The fields that a run must have (task.run: name). The extension lists them as `required`; an older one gives
// only the JSON schema. A field that is not text or a number cannot be typed in a box.
function requiredFields(op) {
  const names = op.required || (op.input && op.input.required) || [];
  const props = (op.input && op.input.properties) || {};
  return names.map((name) => {
    const prop = props[name] || {};
    const types = [prop.type, ...(prop.anyOf || []).map((p) => p.type)].filter(Boolean);
    const kind = types.find((t) => t === "string" || t === "integer" || t === "number");
    return { name, kind, title: prop.title || name, help: prop.description || "" };
  });
}

// The input of a click: the value of each box, or an error that names the empty box.
function readFields(fields) {
  const input = {};
  for (const field of fields) {
    const text = String(field.box.value ?? "").trim();
    if (text === "") return { error: `type the ${field.title.toLowerCase()} first` };
    if (field.kind === "string") {
      input[field.name] = text;
    } else {
      const number = Number(text);
      if (!Number.isFinite(number)) return { error: `${field.title.toLowerCase()} is a number` };
      if (field.kind === "integer" && !Number.isInteger(number)) {
        return { error: `${field.title.toLowerCase()} is a whole number` };
      }
      input[field.name] = number;
    }
  }
  return { input };
}

async function click(api, op, out, fields = []) {
  const given = readFields(fields);
  if (given.error) {
    show(out, `${op.name}: ${given.error}`);
    return;
  }
  show(out, `${op.name}: running...`);
  try {
    let result = await run(api, op, op.writes ? { ...given.input, dry_run: true } : given.input, "");
    // `ran: true` on the dry-run call: the operation did run (task.run of a task that does not write runs at once).
    // That is the real result: show it, and do not ask for the word (a second call would run it again).
    if (op.writes && !failed(result) && result.ran !== true) {
      show(out, `${op.name} (dry run)\n${JSON.stringify(result, null, 2)}`);
      if (!op.confirm) {
        // Writes are off on this surface (books.yaml `fava: {writes: true}` turns them on): no word to type.
        show(out, `${op.name} (dry run only: writes are off in Fava)\n${JSON.stringify(result, null, 2)}`);
        return;
      }
      const word = window.prompt(`This was a dry run. To do it, type ${op.confirm}`);
      if (word !== op.confirm) return;
      result = await run(api, op, { ...given.input, dry_run: false }, word);
    }
    show(out, `${op.name}: ${failed(result) ? "FAILED" : "OK"}\n${JSON.stringify(result, null, 2)}`);
  } catch (error) {
    show(out, `${op.name}: ${error}`);
  }
}

export default {
  async onExtensionPageLoad(ctx) {
    const buttons = document.getElementById("bookbot-buttons");
    const out = document.getElementById("bookbot-result");
    if (!buttons || !out) return;
    const listing = await ctx.api.get("operations", {});
    buttons.replaceChildren();
    if (listing.ok === false) {
      show(out, `Bookbot: ${listing.error}`);
      return;
    }
    for (const op of (listing.operations || []).filter((o) => o.ui)) {
      const fields = requiredFields(op);
      // A required field that cannot be typed in a box (a list, an object): no button, as the run would fail.
      if (fields.some((f) => !f.kind)) continue;
      for (const field of fields) {
        field.box = document.createElement("input");
        field.box.type = "text";
        field.box.placeholder = field.title.toLowerCase();
        field.box.title = field.help || `${op.ui}: ${field.title}`;
        field.box.setAttribute?.("aria-label", `${op.ui}: ${field.title}`);
        field.box.style.marginRight = "0.25em";
        buttons.append(field.box);
      }
      const button = document.createElement("button");
      button.type = "button";
      button.textContent = op.ui;
      button.title = op.help.split("\n")[0];
      button.style.marginRight = "0.5em";
      button.addEventListener("click", () => click(ctx.api, op, out, fields));
      buttons.append(button);
    }
  },
};
