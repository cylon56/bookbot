// The Bookbot page: one button for each operation that has a `ui` label. A click runs the operation through the
// extension endpoint and shows the JSON answer. An operation that writes runs as a dry run first; a real write
// asks the person to type the confirmation word.
const HEADERS = { "Content-Type": "application/json", "X-Bookbot": "run" };

function endpoint(name) {
  const book = window.location.pathname.split("/")[1];
  return `/${book}/extension/BookbotOps/${name}`;
}

async function run(op, input, confirm) {
  const response = await fetch(endpoint("run"), {
    method: "POST",
    headers: HEADERS,
    body: JSON.stringify({ name: op.name, input, confirm, surface: "ui" }),
  });
  return response.json();
}

function show(out, text) {
  out.textContent = text;
}

async function click(op, out) {
  show(out, `${op.name}: running...`);
  try {
    let result = await run(op, op.writes ? { dry_run: true } : {}, "");
    if (op.writes && result.ok !== false) {
      show(out, `${op.name} (dry run)\n${JSON.stringify(result, null, 2)}`);
      if (!op.confirm) {
        // Writes are off on this surface (books.yaml `fava: {writes: true}` turns them on): no word to type.
        show(out, `${op.name} (dry run only: writes are off in Fava)\n${JSON.stringify(result, null, 2)}`);
        return;
      }
      const word = window.prompt(`This was a dry run. To do it, type ${op.confirm}`);
      if (word !== op.confirm) return;
      result = await run(op, { dry_run: false }, word);
    }
    show(out, `${op.name}: ${result.ok === false ? "FAILED" : "OK"}\n${JSON.stringify(result, null, 2)}`);
  } catch (error) {
    show(out, `${op.name}: ${error}`);
  }
}

export default {
  async onExtensionPageLoad() {
    const buttons = document.getElementById("bookbot-buttons");
    const out = document.getElementById("bookbot-result");
    if (!buttons || !out) return;
    const listing = await (await fetch(endpoint("operations"))).json();
    buttons.replaceChildren();
    for (const op of (listing.operations || []).filter((o) => o.ui)) {
      const button = document.createElement("button");
      button.type = "button";
      button.textContent = op.ui;
      button.title = op.help.split("\n")[0];
      button.style.marginRight = "0.5em";
      button.addEventListener("click", () => click(op, out));
      buttons.append(button);
    }
  },
};
