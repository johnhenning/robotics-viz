"use strict";
const base = new URL(".", document.currentScript.src).pathname.slice(0, -1);
const $ = (id) => document.getElementById(id);
const modes = {
  humanoid: ["Humanoid-v5", "Balance"],
  ant: ["Ant-v5", "Quadruped"],
  swimmer: ["Swimmer-v5", "Planar swimmer"],
  crossing: ["Warehouse crossing", "Moved pallet + agent"],
  original: ["Original layout", "Pallet in prior position"],
  traffic: ["Crossing traffic", "Original layout + agent"],
  changed: ["Moved pallet", "Changed layout only"],
};
const outcomes = { goal: "Goal reached", contact: "Contact", timeout: "Time limit" };
let live,
  connected = false,
  pending = false,
  trail = [],
  toastTimer;
let catalog = [],
  replay = null,
  index = 0,
  playing = false,
  rate = 1,
  startTime,
  requestId = 0;
let selected, appliedGeneration;
function notify(message) {
  clearTimeout(toastTimer);
  $("notice").textContent = message;
  $("notice").hidden = false;
  toastTimer = setTimeout(() => ($("notice").hidden = true), 3600);
}
function pressed(el, on) {
  el.setAttribute("aria-pressed", String(on));
}
function labelled(parent, title, subtitle) {
  const label = document.createElement("span"),
    detail = document.createElement("small");
  label.textContent = title;
  detail.textContent = subtitle;
  label.append(detail);
  parent.append(label);
}
const bodies = ["humanoid", "ant", "swimmer"];
const choices = ["goal", "cap", "effort", "policy"];
function options() {
  return {
    goal: Number($("goal").value),
    cap: Number($("cap").value),
    effort: Number($("effort").value),
    policy: $("policy").value,
  };
}
function configure(state) {
  const old = live?.target;
  $("host").replaceChildren(...state.targets.map((name) => new Option(name, name)));
  $("host").value = state.target;
  $("host").disabled = state.targets.length === 1;
  $("environment").replaceChildren(new Option("Warehouse", "warehouse"));
  for (const id of bodies)
    if (state.environments.includes(id)) $("environment").add(new Option(modes[id][0], id));
  $("environment").value = bodies.includes(state.mode) ? state.mode : "warehouse";
  for (const id of choices) $(id).value = String(state.options[id]);
  if (old && old !== state.target) notify("Running on " + state.target);
}
function draftMode() {
  if ($("environment").value !== "warehouse") return $("environment").value;
  return bodies.includes(selected) ? "crossing" : selected;
}
for (const id of ["host", "environment", ...choices]) $(id).onchange = settings;
$("load").onclick = () => reset(draftMode(), $("seed").valueAsNumber, false, true);
function setupTelemetry(body) {
  document.querySelector(".display").hidden = body;
  document.querySelector(".legend").hidden = body;
  const names = body
    ? [
        ["Body height", "m"],
        ["Contacts", ""],
        ["Reward / tick", ""],
      ]
    : [
        ["Command speed", "m/s"],
        ["Clearance", "m"],
        ["Pose error", "cm"],
      ];
  const stats = document.querySelector(".stats").children;
  names.forEach(([name, unit], i) => {
    stats[i].querySelector("small").textContent = name;
    stats[i].querySelector("em").textContent = unit;
  });
}
function drawBody(f, mode) {
  const canvas = $("scene"),
    ctx = canvas.getContext("2d"),
    w = canvas.clientWidth,
    h = canvas.clientHeight;
  const dpr = Math.min(3, window.devicePixelRatio || 1);
  if (canvas.width !== Math.round(w * dpr) || canvas.height !== Math.round(h * dpr)) {
    canvas.width = Math.round(w * dpr);
    canvas.height = Math.round(h * dpr);
  }
  ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
  const flat = $("flat").getAttribute("aria-pressed") === "true";
  const human = mode === "humanoid",
    swimmer = mode === "swimmer";
  const s = Math.min(w / (swimmer ? 4.5 : 3.5), (h - 80) / (human ? 2.3 : swimmer ? 2.1 : 2.5));
  const [x0, y0] = f.body;
  function project([x, y, z]) {
    x -= x0;
    y -= y0;
    return flat
      ? [w / 2 + s * x, h / 2 - s * y]
      : [
          w / 2 + s * (x * 0.87 - y * 0.5),
          h * 0.52 - s * (0.2 * x + 0.35 * y + 0.9 * z - (human ? 0.75 : swimmer ? 0 : 0.32)),
        ];
  }
  const bg = ctx.createLinearGradient(0, 0, 0, h);
  bg.addColorStop(0, "#0b1427");
  bg.addColorStop(1, "#213e5a");
  ctx.fillStyle = bg;
  ctx.fillRect(0, 0, w, h);
  ctx.lineCap = "round";
  function stroke(a, b, color, size) {
    ctx.beginPath();
    ctx.strokeStyle = color;
    ctx.lineWidth = size;
    ctx.moveTo(...a);
    ctx.lineTo(...b);
    ctx.stroke();
    if (Math.hypot(a[0] - b[0], a[1] - b[1]) < 0.01) {
      ctx.fillStyle = color;
      ctx.beginPath();
      ctx.arc(a[0], a[1], size / 2, 0, Math.PI * 2);
      ctx.fill();
    }
  }
  for (let i = -32; i <= 32; i++) {
    const a = Math.floor(2 * x0) * 0.5 + 0.5 * i,
      b = Math.floor(2 * y0) * 0.5 + 0.5 * i;
    stroke(project([a, y0 - 16, 0]), project([a, y0 + 16, 0]), "#87bfff30", 1);
    stroke(project([x0 - 16, b, 0]), project([x0 + 16, b, 0]), "#87bfff30", 1);
  }
  const ids = f.segments.map((_, i) => i);
  for (const i of ids) {
    const [a, b] = f.segments[i].map(([x, y]) => project([x, y, 0]));
    stroke(a, b, "#030a174f", 2.4 * s * f.radii[i]);
  }
  ids.sort((i, j) => f.segments[j][0][1] - f.segments[i][0][1]);
  for (const i of ids) {
    const [a, b] = f.segments[i].map(project);
    const dia = Math.max(3, 2 * s * f.radii[i]);
    stroke(a, b, "#0f2442", dia + 3);
    stroke(a, b, i % 3 === 0 ? "#1783ef" : "#99c5ec", dia);
    stroke(
      [a[0], a[1] - dia * 0.16],
      [b[0], b[1] - dia * 0.16],
      i % 3 === 0 ? "#60bbff" : "#e0f0ff",
      dia * 0.5,
    );
  }
}
function showStudio() {
  $("media").hidden = true;
  $("studio").hidden = false;
  $("video").pause();
  pressed($("datasets"), false);
}
const video = $("video");
let previews = [];
function selectPreview() {
  const row = previews[$("sequence").selectedIndex];
  if (!row) return;
  $("dataTitle").textContent = row.title;
  $("streams").textContent = row.sensors;
  $("previewInfo").textContent =
    "Read-only preview · " + row.count + " paired samples · nearest frames at " + row.fps + " Hz";
  video.src = base + "/api/datasets/" + row.key;
  video.onloadedmetadata = () => {
    video.playbackRate = Number($("videoSpeed").value);
  };
}
$("sequence").onchange = selectPreview;
$("videoSpeed").onchange = () => (video.playbackRate = Number($("videoSpeed").value));
for (const [id, dir] of [
  ["previous", -1],
  ["next", 1],
])
  $(id).onclick = () => {
    video.pause();
    const row = previews[$("sequence").selectedIndex];
    if (row)
      video.currentTime =
        Math.max(0, Math.min(row.count - 1, Math.round(video.currentTime * row.fps) + dir)) /
        row.fps;
  };
$("datasets").onclick = async () => {
  const request = ++requestId;
  try {
    previews = await get("/api/datasets");
    if (request !== requestId) return;
    if (!previews.length) return notify("No sensor previews installed.");
    playing = false;
    replay = null;
    $("studio").hidden = true;
    $("media").hidden = false;
    pressed($("datasets"), true);
    pressed($("live"), false);
    pressed($("library"), false);
    $("sequence").replaceChildren(...previews.map((r) => new Option(r.title, r.key)));
    selectPreview();
  } catch {
    notify("Could not load sensor previews.");
  }
};
for (const [id, [name, description]] of Object.entries(modes)) {
  if (bodies.includes(id)) continue;
  const b = document.createElement("button");
  b.dataset.mode = id;
  const moved = id === "crossing" || id === "changed";
  const actor = id === "traffic" || id === "crossing";
  // Only fixed geometry is templated here. All recording data uses textContent.
  b.innerHTML =
    '<svg aria-hidden="true" viewBox="0 0 48 32" stroke="none"><rect stroke="#b8c8de" fill="#f6f9ff" x="1" y="1" width="46" height="30" rx="4"/><path d="M8 16h32" stroke="#91a6c5" stroke-dasharray="2 3"/><circle fill="#2762ec" cx="9" cy="16" r="4"/><circle fill="#22b38b" cx="40" cy="16" r="3"/><rect x="26" y="' +
    (moved ? 12 : 21) +
    '" width="8" height="8" rx="1" fill="#f39039"/>' +
    (actor ? '<circle fill="#b564dd" cx="18" cy="23" r="3.5"/>' : "") +
    "</svg>";
  labelled(b, name, description);
  b.onclick = () => {
    selected = id;
    settings();
  };
  $("modes").append(b);
}
function settings() {
  const isBody = bodies.includes(draftMode());
  $("navOptions").hidden = $("modes").hidden = isBody;
  $("bodyOptions").hidden = !isBody;
  $("settingTitle").textContent = isBody ? "Actuation" : "Scenario";
  for (const b of $("modes").children) pressed(b, b.dataset.mode === draftMode());
  $("load").disabled = $("apply").disabled =
    !live ||
    pending ||
    !connected ||
    !$("seed").checkValidity() ||
    (draftMode() === live.mode &&
      $("seed").valueAsNumber === live.seed &&
      $("host").value === live.target &&
      choices.every((id) => options()[id] === live.options[id]));
  $("load").textContent = pending ? "…" : "Load";
}
$("seed").required = true;
$("seed").oninput = settings;
function paint() {
  if ($("studio").hidden) return;
  const frame = replay ? replay.frames[index] : live?.frame;
  if (!frame) return;
  const record = replay?.meta;
  const running = replay ? playing : live.running;
  const fault = !replay && live.error;
  const body = !!frame.segments;
  const last = replay ? replay.frames.length - 1 : body ? 450 : 540;
  const ended = replay ? index === last : !!frame.done;
  const mode = record?.mode ?? live.mode;
  const disabled = !replay && (!connected || pending);
  $("title").textContent = modes[mode][0];
  setupTelemetry(body);
  $("timing").textContent = body
    ? "Gymnasium · " + (frame.dt * 1000).toFixed(1) + " ms / tick"
    : "30 Hz simulation · 300 Hz physics";
  $("subtitle").textContent = record
    ? record.source.toUpperCase() + "  /  SEED " + record.seed
    : "LIVE  /  " + live.target.toUpperCase();
  $("phase").textContent = fault
    ? "Error"
    : ended
      ? outcomes[frame.done] || (frame.done === "terminated" ? "Stopped" : "End")
      : running
        ? record
          ? "Replaying"
          : "Running"
        : "Paused";
  $("status").className = running ? "active" : ended ? "ended" : "";
  $("time").textContent = frame.t.toFixed(2);
  $("clock").textContent = frame.t.toFixed(2) + " s";
  $("timeline").max = last;
  $("timeline").disabled = !record || !last;
  $("timeline").value = record ? index : frame.tick;
  $("total").textContent = record
    ? record.duration.toFixed(2) + " s"
    : body
      ? (450 * frame.dt).toFixed(1) + " s"
      : "18 s";
  $("frame").textContent = "Frame " + frame.tick;
  $("toggle").disabled = disabled || !!fault || last === 0;
  $("toggle").querySelector("span").textContent = running
    ? "Pause"
    : ended
      ? "Restart"
      : record
        ? "Play"
        : frame.tick
          ? "Resume"
          : "Start";
  $("toggle")
    .querySelector("use")
    .setAttribute("href", running ? "#pause" : "#play");
  $("stepOnce").disabled = disabled || running || ended || !!fault;
  $("restart").disabled = $("speed").disabled = disabled;
  $("snapshot").disabled = disabled || !frame.tick;
  $("speed").value = String(record ? rate : live.speed);
  $("decision").textContent = frame.decision.charAt(0).toUpperCase() + frame.decision.slice(1);
  $("velocity").textContent = body
    ? frame.body[2].toFixed(2)
    : Math.hypot(...frame.action).toFixed(2);
  $("clearance").textContent = body ? String(frame.contacts) : frame.clearance.toFixed(2);
  $("error").textContent = body ? frame.reward.toFixed(2) : (frame.error * 100).toFixed(2);
  $("latency").textContent = frame.ms.toFixed(2);
  $("source").textContent =
    (record ? record.source + " replay" : live.target + " live") +
    " · MuJoCo · Seed " +
    (record?.seed ?? live.seed);
  if (body) return drawBody(frame, mode);
  draw(frame, record ? replay.frames.slice(0, index + 1).map((f) => f.cart) : trail);
}
function update(state) {
  if (live && state.sequence < live.sequence) return;
  if (appliedGeneration !== state.generation) {
    configure(state);
    selected = state.mode;
    $("seed").value = state.seed;
    appliedGeneration = state.generation;
    trail = [];
  }
  if (!live || state.frame.tick !== live.frame.tick || !trail.length)
    trail.push(state.frame.cart ?? state.frame.body);
  live = state;
  if (!replay) {
    settings();
    paint();
  }
}
async function get(url, options = {}) {
  const r = await fetch(base + url, { signal: AbortSignal.timeout(15000), ...options });
  if (!r.ok) throw new Error(r.status === 403 ? "Access denied" : "Request failed");
  return r.json();
}
async function control(op, options = {}, restart = false) {
  if (!connected || pending || !live || replay) return;
  pending = true;
  settings();
  paint();
  const post = (op, generation, opts = {}) =>
    get("/api/control", {
      method: "POST",
      headers: { "Content-Type": "application/json", "X-Simulation": "1" },
      body: JSON.stringify({ op, generation, ...opts }),
    });
  try {
    const result = await post(op, live.generation, options);
    if (op === "save") {
      notify("Saved " + result.count + " frames to Recordings");
      await refresh();
    } else {
      update(result);
      if (restart) update(await post("start", result.generation));
    }
  } catch {
    notify(
      op === "reset"
        ? "Could not load that target. Check the host or choose Mac mini."
        : "Command failed. Check the current run.",
    );
    try {
      update(await get("/api/state"));
    } catch {
      network(false);
    }
  } finally {
    pending = false;
    settings();
    paint();
  }
}
function reset(mode, seed, restart = false, apply = false) {
  if (live.frame.tick && !confirm("Reset the shared simulation? Unsaved frames will be lost."))
    return;
  control(
    "reset",
    {
      mode,
      seed,
      target: apply ? $("host").value : live.target,
      options: apply ? options() : live.options,
    },
    restart,
  );
}
$("apply").onclick = $("load").onclick;
$("snapshot").onclick = () => control("save");
function seek(next) {
  playing = false;
  index = next;
  paint();
}
function animate(now) {
  if (!playing || !replay) return;
  const next = Math.min(
    replay.frames.length - 1,
    Math.max(0, Math.floor(((now - startTime) * rate) / (1000 * (replay.frames[0].dt ?? 1 / 30)))),
  );
  if (next !== index) {
    index = next;
    if (index === replay.frames.length - 1) playing = false;
    paint();
  }
  if (playing) requestAnimationFrame(animate);
}
function syncPlayback() {
  startTime = performance.now() - (index * 1000 * (replay.frames[0].dt ?? 1 / 30)) / rate;
}
$("toggle").onclick = () => {
  if (replay) {
    if (playing) return seek(index);
    if (index === replay.frames.length - 1) index = 0;
    playing = true;
    syncPlayback();
    paint();
    requestAnimationFrame(animate);
  } else if (live.frame.done) reset(live.mode, live.seed, true);
  else control(live.running ? "pause" : "start");
};
$("restart").onclick = () => (replay ? seek(0) : reset(live.mode, live.seed));
$("stepOnce").onclick = () =>
  replay ? seek(Math.min(index + 1, replay.frames.length - 1)) : control("step");
$("timeline").oninput = (e) => seek(Number(e.target.value));
$("speed").onchange = (e) => {
  const speed = Number(e.target.value);
  if (!replay) control("speed", { speed });
  else {
    rate = speed;
    syncPlayback();
  }
};
function changeView(record = null) {
  showStudio();
  $("launcher").hidden = !!record;
  requestId++;
  replay = record;
  index = 0;
  playing = false;
  rate = 1;
  document.body.classList.toggle("recorded", !!record);
  $("settings").hidden = $("snapshot").hidden = !!record;
  $("collection").hidden = $("export").hidden = !record;
  pressed($("live"), !record);
  pressed($("library"), !!record);
  if (record) $("export").href = base + "/api/recordings/" + record.meta.id;
  settings();
  paint();
}
async function openRun(id) {
  const request = ++requestId;
  try {
    const data = await get("/api/recordings/" + id);
    if (request !== requestId) return;
    changeView(data);
    list();
  } catch {
    if (request === requestId) notify("Could not open that recording.");
  }
}
function list() {
  $("runs").replaceChildren();
  for (const r of catalog) {
    if ($("filter").value && $("filter").value !== r.source) continue;
    const b = document.createElement("button");
    labelled(
      b,
      modes[r.mode][0],
      r.source + " · Seed " + r.seed + " · " + r.duration.toFixed(2) + " s",
    );
    const note = document.createElement("small");
    note.textContent =
      (outcomes[r.outcome] || (r.outcome === "terminated" ? "Stopped" : "Snapshot")) +
      " · " +
      new Date(r.created * 1000).toLocaleString(undefined, {
        dateStyle: "short",
        timeStyle: "medium",
      });
    b.append(note);
    pressed(b, r.id === replay?.meta.id);
    b.onclick = () => openRun(r.id);
    $("runs").append(b);
  }
}
async function refresh() {
  catalog = await get("/api/recordings");
  $("count").textContent = catalog.length;
  const sources = new Set(catalog.map((r) => r.source)),
    old = $("filter").value;
  $("filter").replaceChildren(new Option("All sources", ""));
  for (const source of sources) $("filter").add(new Option(source, source));
  if (sources.has(old)) $("filter").value = old;
  list();
}
$("filter").onchange = () => {
  list();
  const source = $("filter").value;
  if (source && source !== replay?.meta.source)
    openRun(catalog.find((r) => r.source === source).id);
};
$("library").onclick = async () => {
  const request = ++requestId;
  try {
    await refresh();
    if (request !== requestId || replay) return;
    if (!catalog.length) return notify("Step or start a run, then choose Save run.");
    $("filter").value = "";
    openRun(catalog[0].id);
  } catch {
    notify("Library unavailable. Try reconnecting.");
  }
};
$("live").onclick = () => changeView();
for (const id of ["iso", "flat"])
  $(id).onclick = () => {
    pressed($("iso"), id === "iso");
    pressed($("flat"), id === "flat");
    paint();
  };
for (const id of ["rays", "forecast", "prior", "route"]) $(id).onchange = paint;
$("expandView").onclick = () => {
  const full = $("player").classList.toggle("full");
  document.body.classList.toggle("expanded", full);
  const label = full ? "Exit expanded view" : "Expand view";
  $("expandView").setAttribute("aria-label", label);
  $("expandView").title = label;
};
document.addEventListener("keydown", (e) => {
  if (e.key === "Escape" && document.body.classList.contains("expanded")) $("expandView").click();
});
new ResizeObserver(paint).observe($("view"));
function network(on) {
  connected = on;
  $("connection").classList.toggle("online", on);
  $("network").textContent = on ? "Connected" : "Reconnecting";
  settings();
  paint();
}
const stream = new EventSource(base + "/api/live");
let first = true;
stream.onopen = () => {
  first = true;
};
stream.onmessage = (e) => {
  if (first) {
    live = null;
    appliedGeneration = undefined;
    first = false;
  }
  update(JSON.parse(e.data));
  if (!connected) network(true);
};
stream.onerror = () => network(false);
refresh().catch(() => notify("Could not load recordings."));
settings();

// Project world coordinates in metres. The perspective is a schematic view of
// actual simulation telemetry. Nothing in the renderer drives the physics.
function draw(frame, trail) {
  const canvas = $("scene"),
    ctx = canvas.getContext("2d");
  const w = canvas.clientWidth,
    h = canvas.clientHeight;
  const ratio = Math.min(3, window.devicePixelRatio || 1);
  if (canvas.width !== Math.round(w * ratio) || canvas.height !== Math.round(h * ratio)) {
    canvas.width = Math.round(w * ratio);
    canvas.height = Math.round(h * ratio);
  }
  ctx.setTransform(ratio, 0, 0, ratio, 0, 0);
  const flat = $("flat").getAttribute("aria-pressed") === "true";
  const scale = Math.min(
    w / (flat ? 10.8 : 11.93),
    Math.max(60, h - (w < 500 ? 76 : 82)) / (flat ? 5.32 : 5.54),
  );
  function p(x, y, z = 0) {
    const u = x - 5;
    return [
      w / 2 + scale * (flat ? u : 0.94 * u - 0.34 * y),
      h * 0.506 + scale * (flat ? -y : -0.19 * u - 0.68 * y - 0.83 * z),
    ];
  }
  function path(points, fill, stroke, width = 1, dash = []) {
    if (!points.length) return;
    ctx.beginPath();
    for (const point of points) ctx.lineTo(...p(...point));
    if (fill) {
      ctx.closePath();
      ctx.fillStyle = fill;
      ctx.fill();
    }
    if (stroke) {
      ctx.lineWidth = width;
      ctx.strokeStyle = stroke;
      ctx.setLineDash(dash);
      ctx.stroke();
    }
  }
  const line = (pts, color, width, dash) => path(pts, null, color, width, dash);
  const rect = (x, y, a, b, z = 0) => [
    [x - a, y - b, z],
    [x + a, y - b, z],
    [x + a, y + b, z],
    [x - a, y + b, z],
  ];
  function disc(x, y, r, z, fill, stroke, width) {
    const pts = Array.from({ length: 36 }, (_, i) => {
      const a = (Math.PI * i) / 18;
      return [x + r * Math.cos(a), y + r * Math.sin(a), z];
    });
    path(pts, fill, stroke, width);
  }
  function box(x, y, a, b, base, height, top, front, side, edge) {
    const lo = rect(x, y, a, b, base),
      hi = rect(x, y, a, b, base + height);
    if (!flat) {
      path([lo[0], lo[1], hi[1], hi[0]], front, edge, 0.6);
      path([lo[1], lo[2], hi[2], hi[1]], side, edge, 0.6);
    }
    path(hi, top, edge, 0.8);
  }
  const bg = ctx.createRadialGradient(w * 0.55, h * 0.5, 0, w * 0.5, h * 0.5, w * 0.7);
  bg.addColorStop(0, "#1b3656");
  bg.addColorStop(1, "#0b1526");
  ctx.fillStyle = bg;
  ctx.fillRect(0, 0, w, h);
  ctx.fillStyle = "#9dc5ff18";
  for (let i = 6; i < w; i += 17) for (let j = 6; j < h; j += 17) ctx.fillRect(i, j, 1, 1);
  ctx.lineCap = "round";
  ctx.lineJoin = "round";
  ctx.shadowColor = "#030811ba";
  ctx.shadowBlur = 20;
  ctx.shadowOffsetY = 12;
  path(rect(5, 0, 5.08, 2.58), "#0b1528");
  ctx.shadowColor = "transparent";
  box(5, 0, 5.07, 2.57, -0.17, 0.17, "#243b55", "#16263d", "#182c43", "#476281");
  for (let i = 0; i <= 20; i++)
    line(
      [
        [i / 2, -2.5],
        [i / 2, 2.5],
      ],
      i % 2 ? "#adc8ee17" : "#adc8ee27",
    );
  for (let i = -5; i <= 5; i++)
    line(
      [
        [0, i / 2],
        [10, i / 2],
      ],
      i % 2 ? "#adc8ee17" : "#adc8ee27",
    );
  for (const y of [-2.55, 2.55]) {
    box(5, y, 5.1, 0.05, 0, 0.09, "#587391", "#334764", "#283d55", "#7491ad");
    for (let j = 0; j < 10; j++)
      line(
        [
          [j + 0.1, y, 0.1],
          [j + 0.29, y, 0.1],
        ],
        "#bad2e8",
        1.6,
      );
  }
  for (const x of [-0.05, 10.05])
    box(x, 0, 0.05, 2.5, 0, 0.09, "#587391", "#324867", "#344c64", "#7391ad");
  if (!frame) return;
  const { cart, actor, box: crate, goal, prior, ego, waypoint, scan, objects } = frame;
  if ($("prior").checked) {
    const footprint = rect(...prior, 0.52, 0.52);
    path(footprint, "#d7e5fb09", "#bdcfe2be", 1.4, [5, 4]);
    line([footprint[0], footprint[2]], "#bed0e56a", 1, [3, 4]);
    line([footprint[1], footprint[3]], "#bed0e56a", 1, [3, 4]);
  }
  if ($("rays").checked) {
    for (const hit of scan) line([ego, hit], "#4abff737", 0.95);
    for (const hit of scan) disc(...hit, Math.max(0.021, 1.2 / scale), 0.01, "#6fd9ff");
  }
  if ($("route").checked) {
    line(trail, "#4ca5ff", 3.5);
    line([ego, waypoint], "#b4ddff", 2, [6, 6]);
    disc(...waypoint, 0.078, 0, "#e1f0ff");
  }
  if ($("forecast").checked) {
    for (const o of objects) {
      line([o.xy, ...o.future], "#e7a1ff", 2, [3, 4]);
      for (const xy of o.future) disc(...xy, 0.054, 0.01, "#efaaff");
    }
  }
  const [gx, gy] = goal;
  disc(gx, gy, 0.43, 0, "#21edad26", "#4fe3b6", 1.5);
  disc(gx, gy, 0.27, 0.01, "#43dfb55e", "#6df2cf", 1.6);
  if (flat) disc(gx, gy, 0.11, 0.02, "#89ffde");
  else {
    line(
      [
        [gx, gy, 0],
        [gx, gy, 0.88],
      ],
      "#e0fff4",
      2,
    );
    path(
      [
        [gx, gy, 0.9],
        [gx + 0.44, gy, 0.74],
        [gx, gy, 0.58],
      ],
      "#42efb0",
      "#b4ffe7",
    );
  }
  function pallet(x, y) {
    path(rect(x + 0.06, y - 0.06, 0.54, 0.54), "#0a13246e");
    box(x, y, 0.5, 0.5, 0, 0.65, "#ffbb70", "#d87736", "#9f542a", "#ffc282");
    path(rect(x, y, 0.43, 0.43, 0.66), "#ed994f", "#e28436", 1.5);
    for (const a of [-0.32, 0.32]) {
      path(rect(x + a, y, 0.038, 0.5, 0.67), "#844a35");
      if (!flat)
        line(
          [
            [x + a, y - 0.5, 0.65],
            [x + a, y - 0.5, 0.01],
          ],
          "#7a4939",
          0.068 * scale,
        );
    }
    path(rect(x, y + 0.16, 0.145, 0.09, 0.68), "#ffe4b4");
    for (const i of [-0.09, -0.035, 0.01, 0.08])
      line(
        [
          [x + i, y + 0.13, 0.69],
          [x + i, y + 0.21, 0.69],
        ],
        "#a8592b",
        1,
      );
  }
  function agent(x, y) {
    disc(x, y, 0.32, 0, "#0f162d6b");
    disc(x, y, 0.24, 0, "#933ec8", "#dda1ff");
    if (!flat) for (let i = 1; i < 19; i++) disc(x, y, 0.23, i * 0.03, "#aa5ddd");
    disc(x, y, 0.23, 0.57, "#d891ff", "#f2cfff");
    disc(x, y, 0.12, 0.58, "#ffe3ff");
  }
  function robot(x, y) {
    disc(x, y, 0.41, 0, "#328bff38", "#4c9bfc", 1.3);
    for (const b of [-0.215, 0.215]) {
      for (const a of [-0.147, 0.147])
        box(x + a, y + b, 0.1, 0.06, 0.015, 0.15, "#26334b", "#0e1729", "#1a2940", "#6281a4");
    }
    box(x, y, 0.25, 0.188, 0.07, 0.17, "#2784ff", "#1e5dce", "#134e9e", "#8fc8ff");
    box(x - 0.03, y, 0.19, 0.165, 0.24, 0.085, "#daeaff", "#9eb9e5", "#6c94c8", "#f0f7ff");
    disc(x - 0.065, y, 0.11, 0.34, "#122745");
    disc(x - 0.065, y, 0.077, 0.39, "#40baff", "#0960b9", 1.2);
    line(
      [
        [x + 0.39, y + 0.11],
        [x + 0.51, y],
        [x + 0.39, y - 0.11],
      ],
      "#a8d6ff",
      2.5,
    );
  }
  const items = [
    [cart, robot],
    [crate, pallet],
  ];
  if (actor) items.push([actor, agent]);
  items.sort(([a], [b]) => p(...a)[1] - p(...b)[1]);
  for (const [xy, render] of items) render(...xy);
}
