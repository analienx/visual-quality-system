// Runs VQS (Python) inside the browser. It loads files only from this site and sends nothing anywhere.
import { loadPyodide } from "./pyodide/pyodide.mjs";

let py, web, files = 0;
const say = (text) => postMessage({ status: text });
const ready = (async () => {
  say("Loading the tool (about 13 MB, once)…");
  py = await loadPyodide({ indexURL: new URL("./pyodide/", import.meta.url).href });
  const reply = await fetch("vqs.zip");
  if (!reply.ok) throw new Error("the tool could not be loaded; reload the page");
  py.unpackArchive(await reply.arrayBuffer(), "zip", { extractDir: "/vqs" });
  py.runPython("import sys; sys.path.insert(0, '/vqs')");
  web = py.pyimport("vqs.web");
  say("");
})();

// The browser's own file is read in place; a large data model is never loaded as a whole.
function mount(file) {
  const dir = `/file${files++}`;
  py.FS.mkdir(dir);
  py.FS.mount(py.FS.filesystems.WORKERFS, { files: [file] }, dir);
  return `${dir}/${file.name}`;
}

const call = (name, ...args) => {
  const given = args.map((a) => (a && typeof a === "object" ? py.toPy(a) : a));
  const result = web[name](...given);
  const plain = result.toJs({ dict_converter: Object.fromEntries });
  result.destroy();
  return plain;
};

let report, style;
const actions = {
  open: (file) => { report = mount(file); return call("open_report", report); },
  style: (file) => { style = mount(file); return {}; },
  sketch: ({ page, options }) => call("sketch", report, page, withStyle(options)),
  make: ({ options }) => {
    const done = call("make", report, `/tmp/new.${report.split(".").pop().toLowerCase()}`, withStyle(options));
    if (done.file) { done.blob = new Blob([py.FS.readFile(done.file)], { type: "application/octet-stream" }); py.FS.unlink(done.file); }
    return done;
  },
};
const withStyle = (options) => (options.style ? { style } : options);

onmessage = async ({ data: { id, action, value } }) => {
  try {
    await ready;
    postMessage({ id, result: actions[action](value) });
  } catch (error) {
    console.error(error);
    const last = String(error.message || error).trim().split("\n").pop();
    postMessage({ id, result: { error: `something went wrong: ${last.slice(0, 200)}` } });
  }
};
