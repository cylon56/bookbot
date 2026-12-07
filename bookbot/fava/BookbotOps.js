// The Bookbot page: one button for each operation that has a `ui` label. A click runs the operation through the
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

async function click(api, op, out) {
  show(out, `${op.name}: running...`);
  try {
    let result = await run(api, op, op.writes ? { dry_run: true } : {}, "");
    if (op.writes && !failed(result)) {
      show(out, `${op.name} (dry run)\n${JSON.stringify(result, null, 2)}`);
      if (!op.confirm) {
        // Writes are off on this surface (books.yaml `fava: {writes: true}` turns them on): no word to type.
        show(out, `${op.name} (dry run only: writes are off in Fava)\n${JSON.stringify(result, null, 2)}`);
        return;
      }
      const word = window.prompt(`This was a dry run. To do it, type ${op.confirm}`);
      if (word !== op.confirm) return;
      result = await run(api, op, { dry_run: false }, word);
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
      const button = document.createElement("button");
      button.type = "button";
      button.textContent = op.ui;
      button.title = op.help.split("\n")[0];
      button.style.marginRight = "0.5em";
      button.addEventListener("click", () => click(ctx.api, op, out));
      buttons.append(button);
    }
  },
};
