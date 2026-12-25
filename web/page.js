const $ = (id) => document.getElementById(id);
const worker = new Worker("worker.js", { type: "module" });
const waiting = new Map();
let next = 0, looks = [], choice = { kind: "brand" }, sketchNo = 0, busy = false, isSample = false, url;

worker.onmessage = ({ data }) => {
  if ("status" in data) { if (!busy || data.status) $("status").textContent = data.status; return; }
  waiting.get(data.id)?.(data.result);
  waiting.delete(data.id);
};
worker.onerror = () => fail("This browser could not start the tool. Use a current Chrome, Edge, Firefox or Safari.");
const ask = (action, value) => new Promise((done) => { waiting.set(++next, done); worker.postMessage({ id: next, action, value }); });

// Report text is only ever shown as text, never as markup.
const el = (tag, text, ...children) => { const e = document.createElement(tag); if (text) e.textContent = text; e.append(...children); return e; };
const fail = (text) => { $("error").textContent = text; $("error").hidden = !text; };
const working = (text) => { busy = Boolean(text); $("status").textContent = text; $("make").disabled = busy; };

async function open(file, sample = false) {
  if (busy || !file) return;
  fail(""); isSample = sample;
  if (!/\.pbi[xt]$/i.test(file.name)) return fail("That is not a .pbix file. In Power BI Desktop, use File > Save as and choose .pbix.");
  working(`Reading ${file.name}…`);
  const got = await ask("open", file);
  working("");
  if (got.error) return fail(got.error);
  looks = got.looks;
  $("start").hidden = true; $("work").hidden = false; $("result").hidden = true;
  $("name").textContent = got.name;
  $("page").replaceChildren(...got.pages.map((p) => el("option", p)));
  findings(got); palettes(); draw();
  $("name").focus();
}

function findings({ findings: rows, note, question }) {
  $("found").textContent = rows.length
    ? `${rows.length} thing${rows.length > 1 ? "s" : ""} readers may trip over`
    : "Nothing found that would confuse readers";
  $("list").replaceChildren(...rows.map((f) => {
    const more = f.count - f.where.length;
    return el("li", "", el("b", f.problem),
      el("ul", "", ...f.where.map((w) => el("li", w)), ...(more > 0 ? [el("li", `and ${more} more`)] : [])),
      el("span", `Fix: ${f.fix}`));
  }));
  $("note").textContent = note;
  $("question").textContent = question;
  $("question").hidden = true;
  $("copied").textContent = "";
}

const mode = () => (document.querySelector("[name=mode]:checked").value);
function palettes() {
  $("palettes").replaceChildren(...looks.filter((l) => l.mode === mode()).map((l) => {
    const bar = el("i");
    bar.append(...l.colours.map((c) => { const s = el("span"); s.style.background = c; return s; }));
    const b = el("button", "", bar, el("span", l.palette.replaceAll("-", " ")));
    b.type = "button";
    b.setAttribute("aria-pressed", String(choice.kind === "palette" && choice.name === l.palette));
    b.onclick = () => choose({ kind: "palette", name: l.palette });
    return b;
  }));
}

function options() {
  if (choice.kind === "style") return { style: true };
  if (choice.kind === "palette" && looks.some((l) => l.palette === choice.name && l.mode === mode())) return { palette: choice.name, mode: mode() };
  const typed = $("hex").value.trim();
  return { brand: typed || [$("c1").value, ...($("u2").checked ? [$("c2").value] : [])].join(","), mode: mode() };
}

function choose(what) { choice = what; $("modes").disabled = what.kind === "style"; palettes(); draw(); }

async function draw() {
  const mine = ++sketchNo;
  $("result").hidden = true;
  const got = await ask("sketch", { page: $("page").value, options: options() });
  if (mine !== sketchNo) return;
  fail(got.error || "");
  if (got.error) return;
  const picture = new Image();
  picture.alt = `Sketch of the page ${$("page").value} in the new colours`;
  picture.src = `data:image/svg+xml;charset=utf-8,${encodeURIComponent(got.svg)}`; // as a picture, so nothing in it can run
  $("sketch").replaceChildren(picture);
  $("hints").replaceChildren(...got.notes.map((n) => el("li", n)));
}

$("peek").onclick = () => { $("question").hidden = !$("question").hidden; };
$("ask").onclick = async () => {
  try {
    await navigator.clipboard.writeText($("question").textContent);
    $("copied").textContent = "Copied";
  } catch { // no clipboard permission: show the text so it can be copied by hand
    $("question").hidden = false;
    $("question").focus();
    $("copied").textContent = "Copy the text below by hand";
  }
};

$("make").onclick = async () => {
  if (busy) return;
  fail(""); working("Making the new file and comparing it with the original…");
  const got = await ask("make", { options: options() });
  working("");
  if (got.error) return fail(got.error);
  $("result").hidden = false;
  $("verdict").textContent = got.ok ? "Your new report is ready" : "The new file has problems. Look at these before you use it";
  $("proof").textContent = `${got.changed} colours changed. ` + (got.ok
    ? "Compared with the original: same data, fields, filters and visuals, and every warning colour is still there." : "");
  const lines = [...got.problems, ...got.look_at];
  $("checks").replaceChildren(...lines.map((t) => el("li", t)));
  if (url) URL.revokeObjectURL(url);
  url = URL.createObjectURL(got.blob);
  $("download").hidden = isSample; // the sample has no data model, so Power BI could not open it
  $("download").href = url;
  $("download").download = $("name").textContent.replace(/\.pbi[xt]$/i, " new look$&");
  if (isSample) $("checks").append(el("li", "This is a sample without data, so there is no file to download. Choose your own .pbix to get one."));
  $("verdict").focus();
};

$("file").onchange = (e) => { open(e.target.files[0]); e.target.value = ""; };
$("sample").onclick = async () => {
  const reply = await fetch("sample.pbix");
  if (reply.ok) open(new File([await reply.blob()], "Contoso Retail sample.pbix"), true); else fail("The sample could not be loaded.");
};
$("other").onclick = () => { if (busy) return; $("work").hidden = true; $("start").hidden = false; fail(""); $("file").focus(); };
$("style").onchange = async (e) => {
  const file = e.target.files[0]; e.target.value = "";
  if (file) { await ask("style", file); choose({ kind: "style" }); }
};
$("options").onsubmit = (e) => e.preventDefault();
$("page").onchange = draw;
for (const id of ["light", "dark"]) $(id).onchange = () => choose(choice);
for (const id of ["c1", "c2", "u2", "hex"]) $(id).onchange = () => {
  if (id !== "hex") $("hex").value = "";
  if (id === "c2") $("u2").checked = true;
  choose({ kind: "brand" });
};
for (const type of ["dragover", "dragleave", "drop"]) addEventListener(type, (e) => {
  e.preventDefault();
  $("drop").classList.toggle("over", type === "dragover");
  if (type === "drop") open(e.dataTransfer.files[0]);
});
