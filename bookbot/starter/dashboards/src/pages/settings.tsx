// Settings: the names, the groups and the order that the pages use, the recent changes with Undo, "Is everything OK?",
// updates, and the menu for experts. A name here is for the pages only: no account of the books is ever renamed.
import React from "react";
import {
  ATTENTION, BAD, Empty, GOOD, LookOver, Problem, Table, ViewChoices, answered, canSave, dashboardUrl, dateName,
  everythingOk, groupColor, inColor, lastChanges, onColor, panel, runJob, saveNow, say, session, table, useSaving,
  useStore, versionNews,
} from "@kit";

const NOBODY = "To change your settings, open your books with “My Books”, or run: bookbot open";
const OTHER = "everything-else"; // bookbot.dashboards.prefs.OTHER_ID
const COLORS = ["blue", "orange", "green", "red", "teal", "yellow", "purple", "pink", "brown", "gray"];

// ---- Names and groups ----

// The settings as the rows of the form. An account or a category of the file that is not in use now stays in the file.
export function formOf(found) {
  const own = new Map(found.prefs.accounts.map((a) => [a.account, a]));
  const cats = new Map(found.prefs.categories.map((c) => [c.account, c]));
  const order = (a) => own.get(a.account)?.order ?? 10000;
  return {
    accounts: [...found.accounts].sort((a, b) => order(a) - order(b)).map((a) => ({
      account: a.account, shown: a.name, name: own.get(a.account)?.name || "", hidden: !!own.get(a.account)?.hidden })),
    categories: found.categories.map((c) => ({ account: c.account, shown: c.name,
                                               name: cats.get(c.account)?.name || "", group: c.group })),
    groups: found.groups.map((g) => ({ ...g })),
    mixed: found.prefs.mixed_stores.join("\n"),
    moved: false,
  };
}

// What prefs.save gets: each list that differs from the form at the start, whole.
export function changesOf(found, first, now) {
  const out = {};
  const differs = (a, b) => JSON.stringify(a) !== JSON.stringify(b);
  if (differs(first.accounts, now.accounts) || now.moved) {
    const old = new Map(found.prefs.accounts.map((a) => [a.account, a]));
    const known = new Set(now.accounts.map((a) => a.account));
    const rows = now.accounts.map((a, i) => {
      const place = now.moved ? i + 1 : old.get(a.account)?.order;
      return { account: a.account, ...(a.name.trim() ? { name: a.name.trim() } : {}),
               ...(place == null ? {} : { order: place }), ...(a.hidden ? { hidden: true } : {}) };
    });
    const others = found.prefs.accounts.filter((a) => !known.has(a.account));
    out.accounts = [...rows.filter((r) => Object.keys(r).length > 1),
                    ...others.map(({ order, ...a }) => ({ ...a, ...(order == null ? {} : { order }) }))];
  }
  if (differs(first.categories, now.categories)) {
    const known = new Set(now.categories.map((c) => c.account));
    const others = found.prefs.categories.filter((c) => !known.has(c.account));
    const grouped = (c) => now.groups.some((g) => g.id === c.group);
    out.categories = [...now.categories.filter((c) => c.name.trim() || c.group !== OTHER)
      .map((c) => ({ account: c.account, ...(c.name.trim() ? { name: c.name.trim() } : {}),
                     ...(c.group !== OTHER ? { group: c.group } : {}) })),
                      ...others.map((c) => (grouped(c) ? c : { ...c, group: "" }))];
  }
  if (differs(first.groups, now.groups)) {
    out.groups = now.groups.map((g) => ({ id: g.id, name: g.name.trim(), color: g.color }));
  }
  if (first.mixed !== now.mixed) {
    out.mixed_stores = [...new Set(now.mixed.split("\n").map((s) => s.trim()).filter(Boolean))];
  }
  return out;
}

function Swatch({ group: g }) {
  const s = { color: groupColor(g.color) };
  return <span className="bb-swatch" aria-hidden="true" style={onColor(s.color)} />;
}

function Names({ found }) {
  const first = React.useMemo(() => formOf(found), [JSON.stringify(found.prefs)]);
  const [form, setForm] = React.useState(first);
  React.useEffect(() => setForm(first), [first]); // After a save, and after an Undo.
  const saving = useSaving({ done: (saved) => {
    say("Saved. Your pages use it now.", saved.commit);
    saving.back();
  } });
  const row = (list, i, values) => {
    const rows = form[list].map((x, n) => (n === i ? { ...x, ...values } : x));
    setForm({ ...form, [list]: rows });
  };
  const move = (i, by) => {
    const accounts = [...form.accounts];
    const [one] = accounts.splice(i, 1);
    accounts.splice(i + by, 0, one);
    setForm({ ...form, accounts, moved: true });
  };
  const addGroup = () => {
    let n = form.groups.length + 1;
    while (form.groups.some((g) => g.id === `group-${n}`)) n += 1;
    setForm({ ...form, groups: [{ id: `group-${n}`, name: "", color: COLORS[n % COLORS.length] }, ...form.groups] });
  };
  const dropGroup = (id) => setForm({ ...form, groups: form.groups.filter((g) => g.id !== id),
                                      categories: form.categories.map((c) => (c.group === id ? { ...c, group: OTHER }
                                        : c)) });
  const input = changesOf(found, first, form);
  const empty = form.groups.some((g) => !g.name.trim());
  if (saving.stage) return <LookOver saving={saving} />;
  return (
    <div className="bb-stack">
      <h3>Accounts</h3>
      <ul className="bb-list bb-stack">
        {form.accounts.map((a, i) => (
          <li key={a.account} className="bb-row">
            <label className="bb-label bb-grow">
              <span>{`Name of ${a.shown}`}</span>
              <input className="bb-field" maxLength={60} placeholder={a.shown} value={a.name}
                     onChange={(e) => row("accounts", i, { name: e.target.value })} />
            </label>
            <label className="bb-check">
              <input type="checkbox" checked={a.hidden}
                     onChange={(e) => row("accounts", i, { hidden: e.target.checked })} />
              <span>{`Hide ${a.shown} in lists`}</span>
            </label>
            <button type="button" className="bb-button" disabled={!i} aria-label={`Move ${a.shown} up`}
                    onClick={() => move(i, -1)}>↑</button>
            <button type="button" className="bb-button" disabled={i === form.accounts.length - 1}
                    aria-label={`Move ${a.shown} down`} onClick={() => move(i, 1)}>↓</button>
          </li>
        ))}
      </ul>
      <h3>Groups of categories</h3>
      <ul className="bb-list bb-stack">
        {form.groups.map((g, i) => (
          <li key={g.id} className="bb-row">
            <Swatch group={g} />
            <label className="bb-label bb-grow">
              <span>{`Name of the group ${found.groups.find((x) => x.id === g.id)?.name || `${i + 1} (new)`}`}</span>
              <input className="bb-field" maxLength={60} value={g.name}
                     onChange={(e) => row("groups", i, { name: e.target.value })} />
            </label>
            <label className="bb-label">
              <span>Color</span>
              <select className="bb-field" value={g.color}
                      onChange={(e) => row("groups", i, { color: e.target.value })}>
                {COLORS.map((c) => <option key={c} value={c}>{c}</option>)}
              </select>
            </label>
            {g.id === OTHER ? null : (
              <button type="button" className="bb-button" aria-label={`Remove the group ${g.name}`}
                      onClick={() => dropGroup(g.id)}>Remove</button>
            )}
          </li>
        ))}
      </ul>
      <div className="bb-row"><button type="button" className="bb-button" onClick={addGroup}>+ New group</button></div>
      <h3>Categories</h3>
      <ul className="bb-list bb-stack">
        {form.categories.map((c, i) => (
          <li key={c.account} className="bb-row">
            <label className="bb-label bb-grow">
              <span>{`Name of ${c.shown}`}</span>
              <input className="bb-field" maxLength={60} placeholder={c.shown} value={c.name}
                     onChange={(e) => row("categories", i, { name: e.target.value })} />
            </label>
            <label className="bb-label">
              <span>{`Group of ${c.shown}`}</span>
              <select className="bb-field" value={c.group}
                      onChange={(e) => row("categories", i, { group: e.target.value })}>
                {form.groups.map((g) => <option key={g.id} value={g.id}>{g.name || "New group"}</option>)}
              </select>
            </label>
          </li>
        ))}
      </ul>
      <h3>Stores that sell many kinds of things</h3>
      <label className="bb-label">
        <span>One store on each line. bookbot suggests no category for them.</span>
        <textarea className="bb-field" rows={4} value={form.mixed}
                  onChange={(e) => setForm({ ...form, mixed: e.target.value })} />
      </label>
      {empty ? <p className="bb-muted" role="status">Give each group a name.</p> : null}
      <Problem text={saving.error} />
      <div className="bb-row">
        <button type="button" className="bb-button bb-main" disabled={!Object.keys(input).length || empty}
                aria-disabled={saving.working} onClick={() => saving.look({ action: "prefs.save", input })}>
          Look it over
        </button>
      </div>
      <p className="bb-muted">These names are for your pages. The accounts in your books keep their own.</p>
    </div>
  );
}

const names = panel({
  title: "Names and groups",
  load: async ({ settings }) => {
    if ((await session()) !== "household" || !settings.prefs) return <Empty>{NOBODY}</Empty>;
    return <Names found={settings} />;
  },
});

// ---- Recent changes ----

function UndoNewest({ change }) {
  const [busy, setBusy] = React.useState(false);
  const back = change.what.startsWith("Took back: ");
  const saving = useSaving({ done: (done) => {
    say(back ? "Your change is in the books again." : "Taken back. Your books are as they were before.", done.commit,
        back ? "Undo" : "Put it back");
    saving.back();
  } });
  const undo = back ? "Put it back" : "Undo";
  if (saving.stage) return <LookOver saving={saving} title="This is what changes" save={undo} />;
  const press = async () => {
    if (busy) return;
    setBusy(true);
    await saving.look({ action: "changes.undo", input: { expect: change.commit } });
    setBusy(false);
  };
  return (
    <div>
      <Problem text={saving.error} />
      <div className="bb-row">
        <span className="bb-grow">
          {`The newest change: ${change.what}${change.detail ? ` (${change.detail})` : ""}.`}
        </span>
        <button type="button" className="bb-button" aria-disabled={busy} onClick={press}>{undo}</button>
      </div>
    </div>
  );
}

function Changes({ got }) {
  const can = canSave(useStore());
  const [newest] = got.changes;
  return (
    <div className="bb-stack">
      {can && got.can_undo && newest ? (
        <UndoNewest key={newest.commit}
                    change={newest} />
      ) : can && newest ? (
        <p className="bb-muted">
          The newest change cannot be taken back here.
        </p>
      ) : null}
      <Table {...table([
        { field: "date", headerName: "Day", minWidth: 110, valueFormatter: (v) => dateName(v), phone: "plain" },
        { field: "what", headerName: "What changed", phone: "name",
          valueFormatter: (v, r) => `${v}${r.detail ? ` (${r.detail})` : ""}` },
      ], got.changes, { message: "No change yet." })} />
    </div>
  );
}

const changes = panel({
  title: "Recent changes",
  width: "50%",
  load: () => answered(lastChanges, (got) => <Changes got={got} />, NOBODY),
});

// ---- Is everything OK? ----

const MARKS = { ok: ["✓", GOOD], warn: ["! Look at this:", ATTENTION], fail: ["✗ Problem:", BAD] };

const health = panel({
  title: "Is everything OK?",
  width: "50%",
  load: () => answered(everythingOk, (rows) => (
    <ul className="bb-list bb-stack">
      {rows.map((r, i) => {
        const [mark, color] = MARKS[r.status] || MARKS.warn;
        return (
          <li key={i}>
            <p><strong style={inColor(color)}>{mark}</strong>{` ${r.text}`}</p>
            {r.fix ? <p>{`What to do: ${r.fix}`}</p> : null}
          </li>
        );
      })}
    </ul>
  ), NOBODY),
});

// ---- Updates ----

function Updates({ news, daily }) {
  const can = canSave(useStore());
  const [seen, setSeen] = React.useState(news);
  const [said, setSaid] = React.useState("");
  const [busy, setBusy] = React.useState(false);
  const once = async (work) => {
    if (busy) return;
    setBusy(true);
    setSaid("");
    try {
      await work();
    } catch (e) {
      setSaid(e.message);
    }
    setBusy(false);
  };
  const look = () => once(async () => {
    const job = await runJob("jobs/version", {});
    if (job.state === "done") setSeen(await versionNews());
    setSaid(job.sentences.join(" "));
  });
  const turn = (on) => once(async () => {
    const done = await saveNow("prefs.save", { automation: { update_check: on } });
    say(on ? "bookbot looks for a new version once a day." : "bookbot does not look on its own any more.", done.commit);
  });
  const looked = seen.day ? ` bookbot last looked on ${dateName(seen.day)}.` : "";
  return (
    <div className="bb-stack">
      {seen.ready ? (
        <div className="bb-box">
          <h3>{`Version ${seen.latest} is ready`}</h3>
          <p>{`You use version ${seen.running}. To get the new one:`}</p>
          <ol>{seen.steps.map((s, i) => <li key={i}>{s}</li>)}</ol>
        </div>
      ) : (
        <p>{`You use version ${seen.running}.${looked}`}</p>
      )}
      {can ? (
        <React.Fragment>
          <div className="bb-row">
            <button type="button" className="bb-button" aria-disabled={busy} onClick={look}>
              Look for a new version
            </button>
          </div>
          <p role="status">{said}</p>
          <label className="bb-check">
            <input type="checkbox" checked={daily} disabled={busy} onChange={(e) => turn(e.target.checked)} />
            <span>Look for a new version once a day</span>
          </label>
          <p className="bb-muted">
            bookbot looks for new versions on its official release page. It sends nothing about you.
          </p>
        </React.Fragment>
      ) : null}
    </div>
  );
}

const updates = panel({
  title: "Updates",
  width: "50%",
  load: ({ settings }) => {
    const daily = !!settings.prefs?.automation?.update_check;
    return answered(versionNews, (news) => <Updates key={String(daily)} news={news} daily={daily} />, NOBODY);
  },
});

// ---- For experts ----

const experts = panel({
  title: "For experts",
  width: "50%",
  load: async ({ ledger }) => (
    <div className="bb-stack">
      <ViewChoices />
      <div className="bb-row">
        <span className="bb-grow">Your banks and files have a page of their own.</span>
        <a className="bb-button" href={dashboardUrl(ledger, "Data & Connections")}>Data & Connections</a>
      </div>
    </div>
  ),
});

export default {
  name: "Settings",
  panels: [names, changes, health, updates, experts],
};
