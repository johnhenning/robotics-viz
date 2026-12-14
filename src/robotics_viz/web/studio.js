"use strict";
const base = new URL(".", document.currentScript.src).pathname.slice(0, -1);
const $ = (id) => document.getElementById(id);
const drives = {
  city: ["City intersection", "Watch for crossing traffic and people still in the crosswalk when the light changes."],
  highway: ["Highway traffic", "Follow a slower vehicle and look for a gap to pass in the next lane."],
  merge: ["On-ramp merge", "Match highway traffic and enter the right lane from the ramp."],
  crosswalk: ["Pedestrian crossing", "Yield to people crossing a two-way street without a signal."],
  braking: ["Sudden braking", "Follow the lead vehicle as it brakes sharply and accelerates again."],
  random: ["Random roads", "Change the seed to generate a new road layout and traffic pattern."],
};
const sensorModes = {
  fusion: ["Fusion", "Drive from simulated camera, LiDAR and odometry. Compare with truth using Map layers."],
  "camera-off": ["Camera off", "Disable RGB input for the whole run. The driver requests a stop. Inspect the remaining LiDAR returns."],
  "lidar-off": ["LiDAR off", "Disable range and landmark returns for the whole run. The driver requests a stop. Inspect drift in SLAM."],
  oracle: ["Oracle", "Baseline driver with direct access to simulated ground truth. No sensor estimates."],
};
const driving = (mode) => Object.hasOwn(drives, mode);
const modes = {
  ...drives,
  grasp: ["Tabletop grasping", "Move colored blocks with a simulated SCARA arm."],
  humanoid: ["Humanoid-v5", "Locomotion"],
  ant: ["Ant-v5", "Quadruped"],
  swimmer: ["Swimmer-v5", "Planar swimmer"],
  crossing: ["Warehouse crossing", "Moved pallet + agent"],
  original: ["Original layout", "Pallet in prior position"],
  traffic: ["Crossing traffic", "Original layout + agent"],
  changed: ["Moved pallet", "Changed layout only"],
};
const outcomes = { goal: "Goal reached", contact: "Contact", collision: "Collision", timeout: "Time limit" };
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
let selected, appliedGeneration, experiment = "";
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
const defaults = {
  noise: 0.006,
  dropout: 0,
  delay: 0,
  obstacle: "scenario",
  controller: "baseline",
  guidance: "local",
};
const choices = ["goal", "cap", "effort", "policy", ...Object.keys(defaults)];
const warehouse = (mode) => mode !== "grasp" && !bodies.includes(mode) && !driving(mode);
const graspTargeting = { visual: "Color detector", learned: "Table VLA" };
const localCart = () => $("host").value === "Mac mini" && warehouse(draftMode());
const localBody = () =>
  live?.body_controls && $("host").value === "Mac mini" && bodies.includes(draftMode());
const locomotionPolicies = ["tqc-track", "tqc-load", "tqc-identify"];
const trialPolicies = ["tqc-soft", "tqc-ballast", "tqc-mirror", ...locomotionPolicies];
const trialDefaults = { friction: 1, payload: 0, impulse_y: 0, payload_offset_m: 0, impulse_step: 40 };
const trials = () => localBody() && live?.body_trials && ["ant", "humanoid"].includes(draftMode());
const adjustable = () => trials() && live?.disturbances && draftMode() === "humanoid";
const workflow = () => live?.supervision && localCart();
let warehouseDraft = {};
for (const button of $("jog").querySelectorAll("button"))
  button.onclick = () => control("intervene", { command: button.dataset.act });
function options() {
  if (draftMode() === "grasp") return { policy: $("graspPolicy").value };
  if (driving(draftMode())) return {
    profile: $("profile").value, traffic: $("density").value,
    ...(live?.road_sensors === true ? { sensing: $("sensing").value } : {}),
  };
  return {
    ...(workflow()
      ? { ...warehouseDraft, reasoning: $("reasoning").value, safety: $("safety").value }
      : {}),
    ...(localCart()
      ? {
          noise: +$("noise").value,
          dropout: +$("dropout").value,
          delay: +$("delay").value,
          controller: $("controller").value,
          guidance: $("guidance").value,
          obstacle: $("obstacle").value,
        }
      : defaults),
    goal: Number($("goal").value),
    cap: Number($("cap").value),
    effort: Number($("effort").value),
    policy: $("policy").value,
    ...(localBody() ? { backend: $("bodyBackend").value } : {}),
    ...(trials() ? { friction: +$("friction").value, payload: +$("payload").value } : {}),
    ...(trials() && draftMode() === "humanoid" ? { impulse_y: +$("impulse_y").value } : {}),
    ...(adjustable() && +$("payload").value ? { payload_offset_m: +$("payload_offset_m").value } : {}),
    ...(adjustable() && +$("impulse_y").value ? { impulse_step: +$("impulse_step").value } : {}),
  };
}
const rampNote = "Experimental heading ramp. The same TQC weights receive a gradually rotated " +
  "observation over the first 200 steps to reduce sideways drift.";
function bodyPolicyNote(policy) {
  if (policy === "tqc-ramp") return rampNote;
  if (policy === "tqc-track")
    return "Experimental mirror recovery. Starting at step 221, the policy uses estimated " +
      "lateral motion to steer back toward the starting line. Falls remain possible.";
  if (policy === "tqc-load")
    return "Experimental estimate of centered ballast from position and velocity during " +
      "the first motion. Tested with 12–15% payloads. Use TQC · Run for unloaded trials.";
  if (policy === "tqc-identify")
    return "Experimental mass and position estimates from the first motion. Compare with a " +
      "10–15% load. The diagnostic leaves TQC · Load estimate motor commands unchanged.";
  if (policy === "traction")
    return "Experimental Ant gait. After 64 steps, contact forces select a gait. " +
      "Try 80% effort on slick ground. Check lateral drift as well as distance.";
  if (policy === "tqc-mirror")
    return "Experimental recovery. When lateral velocity falls below −0.85 m/s, the policy " +
      "swaps left and right for the rest of the run. Try a −15 N·s push and check drift.";
  if (policy === "tqc-ballast")
    return "Experimental TQC policy. It estimates the torso payload from observations, " +
      "corrects the inputs and scales the actions. Try adding 2% payload first.";
  if (policy === "tqc-soft")
    return "Experimental TQC start. The observation rotates gradually over 100 steps. " +
      "The first 10 steps use 80% of the usual action. Falls remain possible.";
  if (policy === "stride")
    return "Experimental Ant gait. Heading and sideways velocity adjust each stride. " +
      "Try 60% effort and check lateral drift.";
  if (policy === "sprint")
    return "Experimental Ant gait. Try 80% effort and compare with Stride at the same setting. " +
      "Sprint can be slower on slick ground.";
  if (policy === "tqc") return "Cloud-Hanh TQC · deterministic running policy.";
  if (policy === "ppo") return "Hwihwa-Lab PPO · early training checkpoint. Falls are common.";
  if (policy === "heading")
    return "Experimental Ant gait. Torso orientation and angular velocity correct heading. " +
      "Try 30% effort. Higher effort can increase sideways drift.";
  if (policy === "gait")
    return "Experimental gait. High effort can make the simulated body unstable.";
  return "Open-loop signal. An unstable body may fall.";
}
const policyNames = {
  tqc: "TQC · Run",
  "tqc-ramp": "TQC · Heading ramp",
  "tqc-mirror": "TQC · Mirror recovery",
  "tqc-track": "TQC · Recovery tracking",
  "tqc-load": "TQC · Load estimate",
  "tqc-identify": "TQC · Load position",
  "tqc-soft": "TQC · Soft start",
  "tqc-ballast": "TQC · Payload compensation",
  ppo: "PPO · Hugging Face",
};
function environmentMenu(state, mode) {
  const menu = $("environment");
  menu.replaceChildren();
  for (const id of ["warehouse", "grasp", ...bodies, ...Object.keys(drives)]) {
    if (experiment && experiment !== "vla" && experimentType(id) !== experiment) continue;
    if (id !== "warehouse" && !state.environments.includes(id)) continue;
    if (id === "random" && state.road_sensors !== true) continue;
    menu.add(new Option(id === "warehouse" ? "Warehouse" : modes[id][0], id));
  }
  menu.value = warehouse(mode) ? "warehouse" : mode;
  if (menu.length && menu.selectedIndex < 0) menu.selectedIndex = 0;
  if (driving(menu.value) || menu.value === "grasp") $("host").value = "Mac mini";
}
function configure(state) {
  const selector = $("policy");
  for (const node of selector.querySelectorAll("[data-trained]")) node.remove();
  for (const key of state.policies ?? []) {
    const item = new Option(policyNames[key], key);
    item.dataset.trained = "true";
    selector.add(item);
  }
  const old = live?.target;
  $("host").replaceChildren(...state.targets.map((name) => new Option(name, name)));
  $("host").value = state.target;
  $("host").disabled = state.targets.length === 1;
  environmentMenu(state, state.mode);
  $("graspPolicy").options[1].disabled = !state.learned;
  $("graspPolicy").value = state.mode === "grasp" ? state.options.policy : "visual";
  $("profile").value = state.options.profile ?? "normal";
  $("density").value = state.options.traffic ?? "standard";
  $("sensing").value = state.options.sensing ?? "fusion";
  const initial = { ...defaults, goal: 0, cap: 1.05, effort: 0.3, policy: "passive" };
  for (const id of choices)
    $(id).value = String(state.mode === "grasp" ? initial[id] : state.options[id] ?? initial[id]);
  $("reasoning").value = state.options.reasoning ?? "baseline";
  $("safety").value = state.options.safety ?? "supervised";
  const body = bodies.includes(state.mode);
  $("bodyBackend").value = body ? state.options.backend ?? "cpp" : "cpp";
  for (const [key, initial] of Object.entries(trialDefaults))
    $(key).value = String(state.options[key] ?? initial);
  warehouseDraft = Object.fromEntries(Object.entries(state.warehouse_methods ?? {})
    .map(([key, names]) => [key, body ? names[0] : state.options[key] ?? names[0]]));
  if (experiment === "locomotion" && !body && draftMode() === "humanoid" &&
      state.policies?.includes("tqc")) $("policy").value = "tqc";
  if (old && old !== state.target) notify("Running on " + state.target);
}
function draftMode() {
  if ($("environment").value !== "warehouse") return $("environment").value;
  return warehouse(selected) ? selected : "crossing";
}
for (const id of ["host", "profile", "density", "sensing", "graspPolicy", "reasoning", "safety", "bodyBackend", ...choices, ...Object.keys(trialDefaults)])
  $(id).onchange = settings;
$("environment").onchange = () => {
  if (driving(draftMode()) || draftMode() === "grasp") $("host").value = "Mac mini";
  if (draftMode() === "humanoid" && live?.policies?.includes("tqc")) $("policy").value = "tqc";
  settings();
};
$("load").onclick = () => reset(draftMode(), $("seed").valueAsNumber, false, true);
const cartDescription = $("scene").getAttribute("aria-label");
// Rebuild both previews from this tick. In particular, an outage must not
// leave a valid-looking preview from the previous run or playback cursor.
function drawRoadSensors({sensor, sensing}) {
  const camera = $("roadCamera");
  const rgb = atob(sensor.image);
  const width = rgb.length === 128 * 24 * 3 ? 128 : rgb.length === 96 * 18 * 3 ? 96 : 0;
  camera.hidden = !width;
  $("cameraOff").hidden = !!width;
  if (camera.width !== width) {
    camera.width = width;
    camera.height = width * 3 / 16;
  }
  $("cameraMode").textContent = width ? "RGB · " + width + " × " + camera.height : "Off";
  if (width) {
    const ctx = camera.getContext("2d");
    const image = ctx.createImageData(width, camera.height);
    for (let i = 0, j = 0; i < rgb.length; i += 3, j += 4) {
      image.data[j] = rgb.charCodeAt(i);
      image.data[j + 1] = rgb.charCodeAt(i + 1);
      image.data[j + 2] = rgb.charCodeAt(i + 2);
      image.data[j + 3] = 255;
    }
    ctx.putImageData(image, 0, 0);
  }
  const offline = sensing === "lidar-off";
  const c = $("roadScope").getContext("2d");
  c.clearRect(0, 0, 200, 200);
  c.strokeStyle = "#3a536f";
  c.lineWidth = 1.5;
  c.beginPath();
  for (const radius of [30, 60, 90]) {
    c.moveTo(100 + radius, 100);
    c.arc(100, 100, radius, 0, Math.PI * 2);
  }
  c.moveTo(100, 6); c.lineTo(100, 194);
  c.moveTo(6, 100); c.lineTo(194, 100);
  c.stroke();
  if (offline) {
    c.strokeStyle = "#ffaf64";
    c.lineWidth = 4;
    c.beginPath();
    c.moveTo(36, 36); c.lineTo(164, 164);
    c.stroke();
  } else {
    c.fillStyle = "#99baff";
    c.beginPath();
    c.moveTo(100, 89); c.lineTo(108, 108); c.lineTo(100, 105); c.lineTo(92, 108);
    c.fill();
    c.fillStyle = "#5deaff";
    for (const [x, y] of sensor.scan)
      c.fillRect(98 - 90 * y / 65, 98 - 90 * x / 65, 4, 4);
  }
  $("scopeMode").textContent = offline ? "LiDAR off" : "LiDAR · " + sensor.lidar_hits;
  $("roadInput").textContent = sensorModes[sensing][0];
  $("trackCount").textContent = sensor.tracks.length;
  $("roadSigma").textContent = decimal(sensor.sigma) + " m";
  $("roadRisk").textContent = decimal(measuredRisk(sensor), 3);
}
function setupTelemetry(body, road, grasp) {
  const sensor = road?.sensor;
  document.querySelector(".display").hidden = body || !!grasp;
  $("cartLegend").hidden = body || !!road || !!grasp;
  $("graspCamera").hidden = !grasp;
  if (grasp) {
    const image = "data:image/png;base64," + grasp.camera.image;
    if ($("graspImage").getAttribute("src") !== image) $("graspImage").src = image;
    const colors = grasp.camera.detections.map((d) => d.color);
    $("graspStatus").textContent = grasp.error || [
      colors.length + " detected", grasp.phase,
      grasp.holding ? "Holding " + grasp.holding : grasp.destination || grasp.color,
    ].filter(Boolean).join(" · ");
  } else {
    $("graspImage").removeAttribute("src");
    $("graspStatus").textContent = "";
  }
  $("roadLegend").hidden = !road;
  $("roadSensorStatus").hidden = !sensor;
  $("roadLayersNote").hidden = !road;
  for (const id of ["roadTracks", "roadReference", "roadScan"])
    $(id).parentElement.hidden = !sensor;
  $("studio").classList.toggle("roadScene", !!road && (!page || page === "simulation"));
  if (road) {
    const keys = $("roadLegend").children;
    keys[0].lastChild.textContent = sensor ? "Estimate" : road.sensing === "oracle" ? "Oracle · truth" : "Truth";
    keys[1].hidden = !$("route").checked;
    keys[2].hidden = !$("forecast").checked;
    keys[3].hidden = !!sensor || !road.actors.some((a) => a.kind === "person");
    keys[4].hidden = !sensor || !$("roadScan").checked || !sensor.scan.length;
    keys[5].hidden = !sensor || !$("roadReference").checked;
    $("roadScan").disabled = road.sensing === "lidar-off";
    $("roadLayersNote").textContent = sensor
      ? "Track shapes use class sizes and motion direction. Outlines add 1σ. Dashed amber shows truth for evaluation only."
      : "Simulated ground truth. The driver sees exact actors and signals.";
    if (sensor) drawRoadSensors(road);
  }
  $("rays").parentElement.hidden = $("prior").parentElement.hidden = !!road;
  $("roadLabels").parentElement.hidden = !road;
  $("scene").setAttribute("aria-label", sensor ? modes[road.mode][0] + " · estimated pose and tracks" +
    ($("roadReference").checked ? " with ground truth outlines" : "")
    : road ? modes[road.mode][0] + " · simulated ego car and traffic"
    : grasp ? "Simulated SCARA arm · " + grasp.phase + " · " + (grasp.holding || "empty gripper")
    : body ? "Simulated articulated body" : cartDescription);
  const names = grasp
    ? [["Opening", "mm"], ["Pad contacts", ""], ["Pad height", "mm"]]
    : sensor
    ? [["Est. speed", "km/h"], ["True clearance", "m"], ["Acceleration", "m/s²"]]
    : road
    ? [["Ego speed", "km/h"], ["Clearance", "m"], ["Acceleration", "m/s²"]]
    : body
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
  // A layout change can collapse the canvas before the next ResizeObserver frame.
  if (!w || !h) return;
  const dpr = Math.min(3, window.devicePixelRatio || 1);
  if (canvas.width !== Math.round(w * dpr) || canvas.height !== Math.round(h * dpr)) {
    canvas.width = Math.round(w * dpr);
    canvas.height = Math.round(h * dpr);
  }
  ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
  const flat = $("flat").getAttribute("aria-pressed") === "true";
  const human = mode === "humanoid",
    swimmer = mode === "swimmer";
  const margin = Math.min(80, h / 3);
  const s = Math.min(w / (swimmer ? 4.5 : 3.5), (h - margin) / (human ? 2.3 : swimmer ? 2.1 : 2.5));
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
let previews = [], previewRequest = 0;
function selectPreview() {
  const row = previews[$("sequence").selectedIndex];
  if (!row) return;
  resetCloud(row);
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
        Math.max(0, Math.min(row.count - 1, Math.floor(video.currentTime * row.fps + 1e-5) + dir)) /
        row.fps;
  };
async function showDatasets() {
  const request = ++previewRequest;
  playing = false;
  $("studio").hidden = true;
  $("media").hidden = false;
  pressed($("datasets"), true);
  pressed($("live"), false);
  pressed($("library"), false);
  const panel = document.querySelector(".dataPanel");
  $("dataStatus").textContent = "Loading sensor previews…";
  try {
    const rows = await get("/api/datasets");
    if (request !== previewRequest) return;
    previews = rows;
    panel.hidden = !rows.length;
    $("dataStatus").textContent = rows.length
      ? "Independent sensor timeline · simulation replay position preserved"
      : "No sensor previews installed. Open Recordings for saved simulation runs.";
    const previous = $("sequence").value;
    $("sequence").replaceChildren(...rows.map((r) => new Option(r.title, r.key)));
    if (rows.some((r) => r.key === previous)) $("sequence").value = previous;
    else selectPreview();
  } catch {
    if (request === previewRequest) {
      panel.hidden = true;
      $("dataStatus").textContent = "Sensor previews unavailable. Choose Datasets to retry.";
    }
  }
}
for (const [id, [name, description]] of Object.entries(modes)) {
  if (!warehouse(id)) continue;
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
// The local worker advertises the methods it can confirm on every frame.
// Existing controller, guidance and workflow inputs remain the source of truth.
const warehousePages = {
  simulation: ["backend"],
  slam: ["estimation"],
  perception: ["perception"],
  prediction: ["prediction"],
  belief: ["belief"],
  reasoning: ["reasoning", "safety"],
  planning: ["planning", "guidance"],
  control: ["controller", "safety"],
};
const fieldNames = {
  backend: "Warehouse implementation",
  estimation: "Wall registration", perception: "Segmentation", prediction: "Forecast",
  belief: "Pose update", planning: "Detour strategy", guidance: "Crossing response",
  controller: "Controller", reasoning: "Reasoning", safety: "Safety",
};
const methodNames = new Map([
  ["cpp", "C++"], ["python", "Python"],
  ["median", "Median"], ["trimmed-mean", "Trimmed mean"],
  ["gaussian", "Gaussian"], ["robust", "Robust Gaussian"],
  ["standard", "Standard"], ["calibrated", "Noise calibrated"], ["fixed-gap", "Fixed gap"],
  ["adaptive", "Adaptive"], ["linear", "Linear"], ["quadratic", "Quadratic"],
  ["reactive", "Reactive"], ["pass-memory", "Pass memory"],
]);
let methodLayout;
function warehouseControls() {
  const panel = $("liveMethods");
  const keys = (replay || !workflow() ? [] : warehousePages[page] ?? []).filter((key) =>
    Object.hasOwn(warehouseDraft, key) || $(key) instanceof HTMLSelectElement);
  panel.hidden = !keys.length;
  if (panel.hidden) return;
  const fields = $("methodFields");
  const layout = JSON.stringify([page, live.generation, live.warehouse_methods]);
  if (layout !== methodLayout) {
    fields.replaceChildren();
    for (const key of keys) {
      const label = document.createElement("label");
      const select = document.createElement("select");
      select.id = "method-" + key;
      if (Object.hasOwn(warehouseDraft, key)) {
        for (const name of live.warehouse_methods[key])
          select.add(new Option(methodNames.get(name) ?? name, name));
      } else {
        for (const item of $(key).options) select.add(new Option(item.text, item.value));
      }
      select.onchange = () => {
        if (Object.hasOwn(warehouseDraft, key)) warehouseDraft[key] = select.value;
        else $(key).value = select.value;
        settings();
      };
      label.append(fieldNames[key], select);
      fields.append(label);
    }
    methodLayout = layout;
  }
  const draft = options();
  const active = [];
  for (const key of keys) {
    const select = $("method-" + key);
    select.value = draft[key];
    select.disabled = pending || (key === "safety" && draft.reasoning === "agent");
    const choice = [...select.options].find((option) => option.value === live.options[key]);
    if (choice) active.push(choice.text);
  }
  $("currentMethods").textContent = live.target === "Mac mini" && warehouse(live.mode)
    ? "Active · " + (live.options.backend && !keys.includes("backend")
      ? methodNames.get(live.options.backend) + " / " : "") + active.join(" / ")
    : "Load the local warehouse to activate";
  $("applyMethods").disabled = $("load").disabled;
  const changed = Object.keys(fieldNames).filter((key) => draft[key] !== live.options[key]);
  $("draftNotice").textContent = changed.length
    ? "Reset applies all scenario settings. Changed methods · " +
      changed.map((key) => fieldNames[key]).join(", ")
    : "Applies to the shared simulation. Save your run before resetting.";
}
$("applyMethods").onclick = () => $("load").click();
function settings() {
  $("experiments").hidden = !localCart();
  $("workflow").hidden = !workflow();
  const agent = $("reasoning").value === "agent";
  if (agent) $("safety").value = "supervised";
  $("safety").disabled = agent;
  $("workflowNote").textContent = agent
    ? "Experimental local search uses a bounded set of tools. Supervision is required."
    : $("safety").value === "legacy"
      ? "Short-range check only. The final velocity filter is off."
      : "An extra velocity check runs before each simulated step.";
  const isBody = bodies.includes(draftMode());
  const humanoid = draftMode() === "humanoid";
  const selector = $("policy");
  $("bodyBackendLabel").hidden = !localBody();
  const gait = selector.querySelector('option[value="gait"]');
  gait.hidden = gait.disabled = !localBody() || humanoid;
  const heading = selector.querySelector('option[value="heading"]');
  heading.hidden = heading.disabled = !localBody() || !live?.heading_control || draftMode() !== "ant";
  const stride = selector.querySelector('option[value="stride"]');
  stride.hidden = stride.disabled = !trials() || humanoid;
  const sprint = selector.querySelector('option[value="sprint"]');
  const highEffort = $("effort").querySelector('option[value="0.8"]');
  sprint.hidden = sprint.disabled = stride.disabled || !live?.locomotion;
  const traction = selector.querySelector('option[value="traction"]');
  traction.hidden = traction.disabled = sprint.disabled || !live?.traction;
  for (const surface of $("friction").querySelectorAll("[data-surface]")) {
    surface.hidden = surface.disabled = !trials() || !live?.disturbances;
    if (surface.disabled && surface.selected) $("friction").value = "1";
  }
  highEffort.hidden = highEffort.disabled = sprint.disabled;
  if (highEffort.disabled && highEffort.selected) $("effort").value = "0.3";
  for (const option of $("payload").querySelectorAll("[data-heavy]")) {
    option.hidden = option.disabled = !humanoid || !trials() || !live?.locomotion;
    if (option.disabled && option.selected) $("payload").value = "0";
  }
  for (const key of Object.keys(trialDefaults))
    $(key).parentElement.hidden = !trials() || (key === "impulse_y" && !humanoid);
  $("impulseLabel").textContent = adjustable() ? "Y impulse" : "Y impulse · step 40";
  for (const [key, parent] of [["payload_offset_m", "payload"], ["impulse_step", "impulse_y"]]) {
    const control = $(key);
    control.parentElement.hidden = !adjustable() || !+$(parent).value;
    if (control.parentElement.hidden) control.value = String(trialDefaults[key]);
  }
  for (const option of selector.querySelectorAll("[data-trained]"))
    option.disabled = option.hidden = !humanoid || (option.value === "tqc-ramp" && !localBody())
      || (trialPolicies.includes(option.value) && !trials())
      || (locomotionPolicies.includes(option.value) && !live?.locomotion);
  if (selector.selectedOptions[0]?.disabled) selector.value = "passive";
  const learned = !!policyNames[selector.value];
  const label = $("policyLabel");
  if (humanoid && label.parentElement !== $("launcher"))
    $("launcher").insertBefore(label, $("load"));
  if (!humanoid && label.parentElement !== $("bodyOptions"))
    $("bodyOptions").insertBefore(label, $("effort").parentElement);
  $("effort").parentElement.hidden = learned;
  $("policyInfo").textContent = bodyPolicyNote(selector.value) +
    (["tqc-load", "tqc-identify"].includes(selector.value)
      ? " The worker reconstructs the actor inputs from 45 state values and its previous command."
      : learned ? " The policy uses feedback from 348 observations to control 17 joints." : "");
  const road = driving(draftMode());
  const grasp = draftMode() === "grasp";
  $("host").disabled = road || grasp || !live || live.targets.length === 1;
  $("graspOptions").hidden = !grasp;
  $("roadOptions").hidden = !road;
  $("sensing").parentElement.hidden = $("sensingNote").hidden = !road || live?.road_sensors !== true;
  if (!$("sensingNote").hidden) $("sensingNote").textContent = sensorModes[$("sensing").value][1];
  if (road) $("roadNote").textContent = modes[draftMode()][1] +
    " Cautious uses a lower cruising speed and a larger following gap.";
  $("navOptions").hidden = $("modes").hidden = isBody || road || grasp;
  $("bodyOptions").hidden = !isBody;
  $("settingTitle").textContent = grasp ? "Grasping" : road ? "Self-driving" : isBody ? "Actuation" : "Scenario";
  for (const b of $("modes").children) pressed(b, b.dataset.mode === draftMode());
  $("load").disabled = $("apply").disabled =
    !live ||
    pending ||
    !connected ||
    !$("environment").value || !$("seed").checkValidity() ||
    (draftMode() === live.mode &&
      $("seed").valueAsNumber === live.seed &&
      $("host").value === live.target &&
      Object.entries(options()).every(([id, value]) => value === live.options[id]));
  $("load").textContent = pending ? "…" : "Load";
  warehouseControls();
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
  const road = frame.road;
  const grasp = frame.grasp;
  const last = replay ? replay.frames.length - 1 : body || road || grasp ? (frame.limit ?? 450) : 540;
  const ended = replay ? index === last : !!frame.done;
  const mode = record?.mode ?? live.mode;
  const disabled = !replay && (!connected || pending);
  $("jog").disabled =
    disabled || running || ended || !!fault || body || !!road || !!grasp || !!replay ||
    live.executing || live.target !== "Mac mini";
  $("title").textContent = experiment ? experiments[experiment][0] : pages[page];
  const setup = !!experiment && experiment !== "vla" && experimentType(mode) !== experiment;
  $("studio").classList.toggle("setupOnly", setup);
  const note = $("experimentNote");
  if (experiment === "vla") {
    $("subtitle").textContent = "INDEPENDENT SIMULATION  /  20 HZ";
    note.hidden = !!live?.vla;
    note.textContent = "No LIBERO worker configured on this Studio server.";
    paintVla();
    return;
  }
  note.hidden = !setup;
  if (setup) {
    $("subtitle").textContent = "EXPERIMENT SETUP";
    const available = !!$("environment").length;
    $("studio").classList.toggle("unavailable", !available);
    note.textContent = available
      ? experiments[experiment][1] + " Choose Load to replace the shared " + modes[mode][0] + " run."
      : "This experiment is unavailable on this Studio server.";
    paintVla();
    return;
  }
  paintMission(frame);
  inspectFrame(frame);
  setupTelemetry(body, road, grasp);
  $("timing").textContent = grasp ? "30 Hz · SCARA · MuJoCo contacts" : road ? "30 Hz · Synthetic traffic · Kinematic bicycle" : body
    ? "Gymnasium · " + (frame.dt * 1000).toFixed(1) + " ms / tick"
    : "30 Hz simulation · 300 Hz physics";
  $("subtitle").textContent = record
    ? record.source.toUpperCase() + "  /  SEED " + record.seed
    : "LIVE  /  " + live.target.toUpperCase();
  $("subtitle").textContent += "  /  " + modes[mode][0].toUpperCase();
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
    : body || road || grasp
      ? ((frame.limit ?? 450) * frame.dt).toFixed(1) + " s"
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
  $("distance").hidden = !frame.actor_sha256;
  if (frame.actor_sha256)
    $("distance").textContent =
      frame.decision.toUpperCase() + "  ·  " + frame.forward_m.toFixed(2) + " m forward";
  $("decision").textContent = frame.actor_sha256
    ? frame.decision.toUpperCase()
    : frame.decision.charAt(0).toUpperCase() + frame.decision.slice(1);
  $("velocity").textContent = grasp ? decimal(grasp.aperture * 1000, 1)
    : road ? (3.6 * (road.sensor ? road.sensor.speed : road.ego.speed)).toFixed(1) : body
    ? frame.body[2].toFixed(2)
    : Math.hypot(...frame.action).toFixed(2);
  $("clearance").textContent = grasp ? grasp.contacts.filter(Boolean).length
    : body ? String(frame.contacts) : frame.clearance.toFixed(2);
  $("error").textContent = grasp ? decimal(grasp.fingers[0][2] * 1000, 1)
    : road ? road.accel.toFixed(2) : body ? frame.reward.toFixed(2) : (frame.error * 100).toFixed(2);
  $("latency").textContent = frame.ms.toFixed(2);
  $("source").textContent =
    (record ? record.source + " replay" : live.target + " live") +
    (road ? " · C++ road simulation · Seed " : " · MuJoCo · Seed ") +
    (record?.seed ?? live.seed);
  if (grasp) return drawGrasp($("scene"), grasp, $("flat").getAttribute("aria-pressed") === "true");
  if (road) return drawRoad($("scene"), frame, $("flat").getAttribute("aria-pressed") === "true", {
    path: $("route").checked, forecasts: $("forecast").checked, labels: $("roadLabels").checked,
    tracks: $("roadTracks").checked, scan: $("roadScan").checked, reference: $("roadReference").checked,
    focus: $("trackPicker").hidden ? "" : $("roadTrack").value,
  });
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
    observed = [];
  }
  if (!live || state.frame.tick !== live.frame.tick || !observed.length) {
    if (state.frame.cart) trail.push(state.frame.cart);
    observed.push(state.frame);
  } else observed[observed.length - 1] = state.frame;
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
// Fragments keep private replay identifiers out of HTTP requests and proxy logs.
function cursorHash() {
  return replay ? "#run=" + replay.meta.id + "&frame=" + index : "";
}
function pinCursor() {
  const hash = cursorHash();
  if (hash !== location.hash) history.replaceState(null, "", location.pathname + hash);
}
function seek(next) {
  playing = false;
  index = next;
  pinCursor();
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
    if (index === replay.frames.length - 1) {
      playing = false;
      pinCursor();
    }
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
function changeView(record = null, initial = 0) {
  $("launcher").hidden = !!record;
  requestId++;
  replay = record;
  index = record ? Math.min(initial, record.frames.length - 1) : 0;
  pinCursor();
  playing = false;
  rate = 1;
  document.body.classList.toggle("recorded", !!record);
  $("settings").hidden = $("snapshot").hidden = !!record;
  $("collection").hidden = $("export").hidden = !record;
  pressed($("live"), page !== "datasets" && !record);
  pressed($("library"), page !== "datasets" && !!record);
  if (record) $("export").href = base + "/api/recordings/" + record.meta.id;
  settings();
  paint();
}
async function openRun(id, initial = 0) {
  const request = ++requestId;
  if (id === replay?.meta.id) return;
  try {
    const data = await get("/api/recordings/" + id);
    if (request !== requestId) return;
    changeView(data, initial);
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
      modes[r.mode][0] +
        (r.mode === "grasp" && graspTargeting[r.options?.policy] ? " · " + graspTargeting[r.options.policy] : "") +
        (driving(r.mode) && r.options?.profile ? " · " + r.options.profile + " · " + r.options.traffic : "") +
        (r.options?.sensing ? " · " + sensorModes[r.options.sensing][0] : "") +
        (policyNames[r.options?.policy] ? " · " + r.options.policy.toUpperCase() : "") +
        (r.options?.safety ? " · " + r.options.reasoning + " · " + r.options.safety : ""),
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
  populateComparison();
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
  if (page === "datasets" || experiment) navigate("simulation");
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
$("live").onclick = () => {
  if (page === "datasets" || experiment) navigate("simulation");
  changeView();
};
for (const id of ["iso", "flat"])
  $(id).onclick = () => {
    pressed($("iso"), id === "iso");
    pressed($("flat"), id === "flat");
    paint();
  };
for (const id of ["rays", "forecast", "prior", "route", "roadLabels", "roadTracks", "roadScan", "roadReference"])
  $(id).onchange = paint;
$("expandView").onclick = () => {
  const full = $("player").classList.toggle("full");
  document.body.classList.toggle("expanded", full);
  const label = full ? "Exit expanded view" : "Expand view";
  $("expandView").setAttribute("aria-label", label);
  $("expandView").title = label;
};
document.addEventListener("keydown", (e) => {
  if (e.target.closest?.("input, textarea, select, [contenteditable]")) return;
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
  if (page === "perception" || page === "planning")
    for (const [x, y] of frame.occupied ?? [])
      path(rect(x, y, 0.1, 0.1), "#ffa93a66", "#ffb456", 0.6);
  if (page === "planning" && frame.candidate?.length) line(frame.candidate, "#7dffc3", 2);
  if (page === "slam" || page === "belief") {
    const history = replay ? replay.frames.slice(0, index + 1) : observed;
    line(
      history.map((f) => f.ego),
      "#ffda73",
      2,
      [4, 3],
    );
    disc(...ego, 0.08, 0.5, "#ffda73");
  }
  if (page === "perception" || page === "prediction")
    for (const o of objects) disc(...o.xy, 0.1, 0.7, o.moving ? "#ffda73" : "#91e6fa");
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
  const items = [[cart, robot]];
  if (crate) items.push([crate, pallet]);
  if (actor) items.push([actor, agent]);
  items.sort(([a], [b]) => p(...a)[1] - p(...b)[1]);
  for (const [xy, render] of items) render(...xy);
}

// The URL selects an inspector. There is only one stream and one playback cursor.
const pages = {
  "": "Mission control",
  simulation: "Simulation",
  slam: "SLAM",
  perception: "Perception",
  prediction: "Prediction",
  belief: "Belief",
  reasoning: "Reasoning",
  planning: "Planning",
  control: "Control",
  runtime: "Runtime",
  datasets: "Datasets",
  benchmarks: "Benchmarks",
  compute: "Compute",
};
let page,
  observed = [],
  comparison = null;

const experiments = {
  warehouse: ["Warehouse", "Plan around moving agents and changes to the map.", "M3 20V8l9-5 9 5v12H3M7 20V10h10v10M7 14h10"],
  driving: ["Driving", "Test camera and LiDAR fusion in traffic.", "M4 20v-7l3-8h10l3 8v7M4 17h16M4 11h16M7 14h1m8 0h1"],
  locomotion: ["Locomotion", "Compare movement policies, disturbances and loads.", "M10 5a2 2 0 1 1 4 0 2 2 0 1 1-4 0M4 13l6-4 4 1 6 4M12 10v5l-6 5m6-5 6 5"],
  grasping: ["Tabletop grasping", "Sort blocks with the simulated SCARA arm.", "M3 21h10M6 21v-9l5-7 8 5v4m-3 3v-3h6v3M4 12h4"],
  vla: ["VLA policies", "Run language-conditioned policies on a simulated Panda.", "M3 5h18v12H3zM8 21h8m-4-4v4M9 11a3 3 0 1 0 6 0 3 3 0 1 0-6 0"],
};
function experimentType(mode) {
  return driving(mode) ? "driving" : bodies.includes(mode) ? "locomotion" :
    mode === "grasp" ? "grasping" : "warehouse";
}
for (const [id, [name, description, path]] of Object.entries(experiments)) {
  const link = document.createElement("a");
  link.dataset.experiment = id;
  link.href = base + "/simulation/" + id;
  link.title = description;
  link.innerHTML = '<svg aria-hidden="true" viewBox="0 0 24 24"><path d="' + path + '"/></svg>';
  link.append(name);
  link.onclick = e => {
    if (e.ctrlKey || e.metaKey || e.altKey || e.shiftKey || e.button !== 0) return;
    e.preventDefault();
    navigate("simulation", true, id);
  };
  $("experimentNav").append(link);
}

function navigate(key, push = true, type = "") {
  if (!Object.hasOwn(pages, key)) key = "";
  if (!Object.hasOwn(experiments, type) || key !== "simulation") type = "";
  if (push && (key !== page || type !== experiment)) {
    pinCursor();
    const suffix = type ? "/" + type : cursorHash();
    history.pushState(null, "", base + "/" + key + suffix);
  }
  const changed = type !== experiment;
  experiment = type;
  page = key;
  if (experiment) {
    if (replay) changeView();
    else requestId++; // Discard any pending recording or catalog read started in Live.
  }
  if (changed && experiment) invalidateMission();
  $("experimentNav").hidden = key !== "simulation" && key !== "";
  for (const link of $("experimentNav").children) {
    if (link.dataset.experiment === type) link.setAttribute("aria-current", "page");
    else link.removeAttribute("aria-current");
  }
  $("studio").classList.toggle("vlaOnly", type === "vla");
  $("studio").classList.toggle("experiment", !!type);
  if (changed && live) {
    // Switching between the live experiment and its inspectors only changes
    // the menu. Keep uncommitted methods, host and scenario until Load.
    const mode = draftMode();
    const domain = type && type !== "vla" ? type : experimentType(live.mode);
    if (mode && experimentType(mode) === domain) {
      environmentMenu(live, mode);
    } else {
      configure(live);
      selected = live.mode;
    }
    settings();
  }
  document.title = (type ? experiments[type][0] : pages[key]) + " · RoboLab";
  $("workspace").value = key;
  $("title").textContent = pages[key];
  for (const a of $("pages").children) {
    if (a.dataset.page === key) a.setAttribute("aria-current", "page");
    else a.removeAttribute("aria-current");
  }
  loadMethods();
  if (key === "datasets") {
    requestId++;
    return showDatasets();
  }
  previewRequest++;
  showStudio();
  pressed($("live"), !replay);
  pressed($("library"), !!replay);
  $("compare").hidden = key !== "benchmarks";
  warehouseControls();
  paint();
}
function locate() {
  // History entries without a cursor select live mode, even during a pending load.
  requestId++;
  const hash = location.hash.match(/^#run=([a-f0-9]{24})&frame=([0-9]{1,3})$/);
  const [key, type] = location.pathname.slice(base.length).replace(/^\/+|\/+$/g, "").split("/");
  navigate(key, false, location.hash === "#vla" ? "vla" : type);
  if (!hash || experiment) {
    if (replay) changeView();
  } else {
    if (replay?.meta.id === hash[1]) seek(Math.min(Number(hash[2]), replay.frames.length - 1));
    else openRun(hash[1], Number(hash[2]));
  }
}
for (const [key, name] of Object.entries(pages)) {
  const a = document.createElement("a");
  a.textContent = name;
  a.href = base + "/" + key;
  a.dataset.page = key;
  a.onclick = (e) => {
    if (e.ctrlKey || e.metaKey || e.altKey || e.shiftKey || e.button !== 0) return;
    e.preventDefault();
    navigate(key);
  };
  $("pages").append(a);
  $("workspace").add(new Option(name, key));
}
$("workspace").onchange = (e) => navigate(e.target.value);
$("datasets").onclick = () => navigate("datasets");
window.addEventListener("popstate", locate);
window.addEventListener("hashchange", () => {
  if (location.hash === "#vla") locate();
});

const decimal = (value, places = 2) => (Number.isFinite(value) ? value.toFixed(places) : "—");
const vector = (v) => (v ? v.map((x) => decimal(x)).join(", ") : "—");
const distance = (a, b) => Math.hypot(a[0] - b[0], a[1] - b[1]);
const average = (values) => values.reduce((a, b) => a + b, 0) / values.length;
function percentile(values, p) {
  return [...values].sort((a, b) => a - b)[Math.ceil(values.length * p) - 1];
}
function summary(frames) {
  const end = frames.at(-1),
    times = frames.map((f) => f.ms);
  return {
    Samples: frames.length,
    "Through (s)": decimal(end.t),
    "Median (ms)": decimal(percentile(times, 0.5)),
    "p99 (ms)": decimal(percentile(times, 0.99)),
    ...(end.grasp
      ? {
          "Action state": end.grasp.status,
          Holding: end.grasp.holding || "None",
          "Blocks in zones": end.grasp.blocks.filter((b) => b.zone).length,
          "Two-pad samples": frames.filter((f) => f.grasp.contacts.every(Boolean)).length,
          "Peak block height (mm)": decimal(1000 * Math.max(...frames.flatMap((f) => f.grasp.blocks.map((b) => b.z))), 1),
        }
      : end.road
      ? {
          Driver: end.road.profile,
          ...(end.road.layout ? {
            Road: end.road.layout.junction, Sensing: sensorModes[end.road.sensing][0],
          } : {}),
          ...(end.road.sensor ? {
            "Mean pose error (m)": decimal(average(frames.map(poseError)), 3),
            "Peak risk": decimal(Math.max(...frames.map((f) => measuredRisk(f.road.sensor)).filter(Number.isFinite)), 3),
            "Override ticks": frames.filter((f) => f.road.sensor.override !== "none").length,
          } : {}),
          Traffic: end.road.traffic,
          "Mean speed (km/h)": decimal(3.6 * average(frames.map((f) => f.road.ego.speed))),
          "Min gap (m)": decimal(Math.min(...frames.map((f) => f.clearance))),
          "Peak braking (m/s²)": decimal(-Math.min(0, ...frames.map((f) => f.road.accel))),
        }
      : end.body
      ? { Return: decimal(frames.reduce((sum, f) => sum + f.reward, 0)) }
      : {
          "RMSE (cm)": decimal(100 * Math.sqrt(average(frames.map((f) => f.error ** 2)))),
          "Min gap (m)": decimal(Math.min(...frames.map((f) => f.clearance))),
        }),
    Result: end.done || end.mission?.status || "Partial",
  };
}
function populateComparison() {
  const select = $("otherRun");
  const old = select.value;
  select.replaceChildren(
    new Option(catalog.length ? "Choose recording" : "Save a recording first", ""),
  );
  for (const r of catalog)
    select.add(
      new Option(
        [modes[r.mode][0], r.source, "Seed " + r.seed, r.id.slice(0, 6)].join(" · "),
        r.id,
      ),
    );
  if (catalog.some((r) => r.id === old)) select.value = old;
  else comparison = null;
}
$("otherRun").onchange = async (event) => {
  const id = event.target.value;
  comparison = null;
  paint();
  if (!id) return;
  try {
    const data = await get("/api/recordings/" + id);
    if ($("otherRun").value === id) {
      comparison = data;
      paint();
    }
  } catch {
    if ($("otherRun").value === id) notify("Comparison recording unavailable.");
  }
};
function compare(frames) {
  const result = $("comparison");
  result.replaceChildren();
  const end = frames.at(-1);
  const other = comparison?.frames.filter((f) => f.t <= end.t + 1e-8);
  const left = summary(frames);
  const right = other?.length ? summary(other) : {};
  const table = document.createElement("table");
  function row(cells, tag) {
    const tr = table.insertRow();
    for (const name of cells) {
      const cell = document.createElement(tag);
      cell.textContent = name;
      tr.append(cell);
    }
  }
  row(
    [
      "Metric",
      replay ? replay.meta.id.slice(0, 6) : "Live",
      comparison?.meta.id.slice(0, 6) ?? "—",
    ],
    "th",
  );
  for (const k of new Set([...Object.keys(left), ...Object.keys(right)]))
    row([k, left[k] ?? "—", right[k] ?? "—"], "td");
  result.append(table);
}

// Canvas traces use simulation time, including gaps where the browser missed live ticks.
function trace(frames, label, value) {
  const canvas = $("plot");
  const points = frames.map((f) => [f.t, value(f)]).filter(([, y]) => Number.isFinite(y));
  $("signal").textContent = label;
  $("reading").textContent = decimal(value(frames.at(-1)));
  const w = canvas.clientWidth,
    h = canvas.clientHeight;
  const d = Math.min(3, window.devicePixelRatio || 1);
  canvas.width = Math.round(w * d);
  canvas.height = Math.round(h * d);
  const c = canvas.getContext("2d");
  c.scale(d, d);
  if (!points.length) return;
  const ys = points.map((p) => p[1]);
  const lo = Math.min(0, ...ys),
    hi = Math.max(0, ...ys);
  const start = frames[0].t,
    duration = frames.at(-1).t - start || 1;
  const x = (t) => 4 + ((w - 8) * (t - start)) / duration;
  const y = (v) => h - 5 - ((h - 10) * (v - lo)) / (hi - lo || 1);
  c.fillStyle = "#d5dff1";
  c.fillRect(0, y(0), w, 1);
  c.beginPath();
  for (const [t, v] of points) c.lineTo(x(t), y(v));
  c.strokeStyle = "#2b61df";
  c.lineWidth = 2;
  c.stroke();
  c.beginPath();
  c.arc(x(points.at(-1)[0]), y(ys.at(-1)), 3, 0, Math.PI * 2);
  c.fillStyle = c.strokeStyle;
  c.fill();
}
const providerNames = new Map([
  ["openai", "OpenAI"],
  ["chatgpt", "ChatGPT plan"],
  ["anthropic", "Anthropic"],
  ["test", "Test"],
  ["injected", "Injected"],
]);
function agentName(frame) {
  if (replay && frame.reasoning === "model") {
    const provider = frame.agent?.model?.provider;
    return (providerNames.get(provider) ?? "Recorded") + " model";
  }
  if (frame.reasoning === "apple" && frame.agent?.policy === "apple")
    return "Apple on-device model";
  return frame.reasoning === "agent" ? "Lookahead agent" : "Recorded agent";
}
function inspectModel(model, reason) {
  // The recording contains cumulative usage at each tick, including fallback decisions.
  $("modelAudit").hidden = !model;
  $("modelDecision").hidden = true;
  if (!model) return;
  const count = (n) => Number.isSafeInteger(n) && n >= 0 ? String(n) : "—";
  $("modelProvider").textContent = providerNames.get(model.provider) ?? model.provider ?? "—";
  $("modelName").textContent = model.name ?? "—";
  $("modelStatus").textContent = model.status ?? "—";
  $("modelCalls").textContent = count(model.calls) + " / " + count(model.limit);
  $("modelInput").textContent = count(model.input_tokens);
  $("modelOutput").textContent = count(model.output_tokens);
  const valid = (p) => Number.isFinite(p) && p >= 0 && p <= 1;
  const { hold, replan } = model.probabilities ?? {};
  const showPair = valid(hold) && valid(replan) && Math.abs(hold + replan - 1) <= 1e-6;
  const showConfidence = valid(model.confidence);
  const decision = $("modelDecision");
  decision.hidden = reason !== "Policy selection" || !(showPair || showConfidence);
  const percent = (p) => (100 * p).toFixed(1) + "%";
  $("modelDecisionTitle").textContent = Number.isSafeInteger(model.call_index)
    ? "Decision · call " + model.call_index
    : "Decision scores";
  for (const [id, value, show] of [
    ["modelHold", hold, showPair], ["modelReplan", replan, showPair],
    ["modelConfidence", model.confidence, showConfidence],
  ]) {
    $(id).parentElement.hidden = !show;
    $(id).textContent = !decision.hidden && show ? percent(value) : "";
  }
}
function inspectAudit(f, meta) {
  const panel = $("audit");
  panel.hidden = true;
  const audit = f.safety;
  // Audit the selected frame, never the editable settings or another session.
  if (f.body || !audit || audit.mode !== meta.options?.safety ||
      f.reasoning !== meta.options?.reasoning || !Array.isArray(audit.velocity) ||
      !Array.isArray(audit.request)) return false;
  if (!["control", "reasoning"].includes(page)) return true;
  panel.hidden = false;
  const agent = f.agent;
  inspectModel(replay && f.reasoning === "model" ? agent?.model : null, agent?.reason);
  const actual = Math.hypot(...audit.velocity);
  const scale = Math.max(1.45, audit.requested_mps, actual);
  $("auditMode").textContent = audit.mode === "supervised" ? "Supervised" : "Legacy check";
  $("auditSource").textContent = audit.source + " · " + decimal(audit.age_ns / 1e6, 1) + " ms old";
  for (const [prefix, speed] of [["request", audit.requested_mps], ["applied", actual]]) {
    $(prefix + "Speed").textContent = decimal(speed, 3) + " m/s";
    $(prefix + "Bar").style.width = (100 * speed) / scale + "%";
  }
  const gap = Number.isFinite(audit.gap_m) ? decimal(audit.gap_m, 3) + " m" : "unavailable";
  $("auditNote").textContent = audit.reason + " · Gap " + gap + " · Target " +
    decimal(audit.target_mps, 3) + " m/s";
  $("auditAction").textContent = agent
    ? agentName(f) + " · " + agent.action
    : "Baseline · " + f.decision;
  $("auditReason").textContent = agent ? agent.reason : f.reason;
  const tools = $("auditTools");
  tools.replaceChildren();
  $("toolEvidence").hidden = !agent?.tools?.length;
  $("auditOutput").textContent = agent && $("toolEvidence").open
    ? JSON.stringify(agent.tools, null, 2)
    : "";
  if (agent) {
    for (const tool of agent.tools) {
      const badge = document.createElement("span");
      badge.textContent = tool.name;
      tools.append(badge);
    }
    if (!agent.tools.length) tools.textContent = "No tools used";
  }
  return true;
}
$("toolEvidence").ontoggle = paint;
function trialDetails(f, mode) {
  if (![f.friction, f.payload, f.payload_kg, f.control_rms].every(Number.isFinite)) return {};
  const details = {
    Friction: decimal(f.friction),
    Payload: Number(decimal(100 * f.payload, 1)) + "% · " + decimal(f.payload_kg) + " kg",
    "Effort RMS": decimal(f.control_rms, 3),
  };
  if (mode === "humanoid" && Number.isFinite(f.estimated_payload))
    details[f.decision === "tqc-identify" ? "Control estimate" : "Estimated payload"] =
      decimal(100 * f.estimated_payload, 1) + "%";
  if (f.decision === "tqc-identify") {
    details["Identified load"] = Number.isFinite(f.identified_payload)
      ? decimal(100 * f.identified_payload, 2) + "%" : "—";
    details["Estimated position"] = Number.isFinite(f.identified_offset_m)
      ? decimal(100 * f.identified_offset_m, 2) + " cm" : "—";
  }
  if (mode === "ant" && f.traction_mode) {
    details["Gait"] = ({sampling:"Sampling", sprint:"Sprint", low:"Low grip", blend:"Blend"})[f.traction_mode];
    details["Contact ratio"] = Number.isFinite(f.contact_ratio) ? decimal(f.contact_ratio, 3) : "—";
  }
  if (mode === "humanoid" && f.payload && Number.isFinite(f.payload_offset_m)) {
    const offset = f.payload_offset_m;
    details["Payload position"] = offset === 0 ? "Centered" :
      Math.round(Math.abs(offset) * 100) + " cm " + (offset > 0 ? "forward" : "back");
  }
  if (mode === "humanoid" && [f.impulse_y, f.applied_y].every(Number.isFinite)) {
    details["Y impulse"] = f.impulse_y + " N·s";
    if (f.impulse_y && Number.isInteger(f.impulse_step)) details["Push step"] = String(f.impulse_step);
    details["Applied Y"] = f.applied_y + " N·s";
  }
  return details;
}
function lateralDisplacement(frame) {
  const y = frame.lateral_m;
  return Number.isFinite(y) ? { "Lateral · m": (y > 0 ? "+" : "") + decimal(y) } : {};
}
// A fail-closed stop happens before the forecast comparison. Zero would
// incorrectly suggest a clear road when the stack skipped risk scoring.
function measuredRisk(sensor) {
  return ["sensor outage", "localization"].includes(sensor.override) ? null : sensor.risk;
}
function poseError({road}) {
  const [x, y] = road.sensor.pose;
  return Math.hypot(x - road.ego.x, y - road.ego.y);
}
$("roadTrack").onchange = paint;
function selectedTrack({tracks, pose}) {
  const select = $("roadTrack");
  const keep = tracks.find((t) => t.id === select.value);
  if (select.length !== tracks.length + 1 ||
      tracks.some((t, i) => select.options[i + 1].value !== t.id ||
        select.options[i + 1].text !== t.id + " · " + t.kind)) {
    select.replaceChildren(new Option("Nearest", ""),
      ...tracks.map((t) => new Option(t.id + " · " + t.kind, t.id)));
    if (keep) select.value = keep.id;
  }
  select.disabled = !tracks.length;
  const range = (t) => Math.hypot(t.x - pose[0], t.y - pose[1]);
  return keep ?? [...tracks].sort((a, b) => range(a) - range(b))[0];
}
function inspectSensor(f, frames, meta, show) {
  const r = f.road, s = r.sensor, map = r.layout;
  const [x, y, yaw] = s.pose;
  const state = {
    "Est. XY · m": vector([x, y]), "Est. yaw · °": decimal(yaw * 180 / Math.PI),
    "Pose σ · m": decimal(s.sigma, 3), Fixes: s.fixes,
  };
  const driver = {Driver: r.profile, Decision: f.decision, Override: s.override, Risk: decimal(measuredRisk(s), 3)};
  const speed = ["Estimated speed · km/h", (g) => 3.6 * g.road.sensor.speed];
  const risk = ["Risk score", (g) => measuredRisk(g.road.sensor)];
  const progress = decimal(Math.max(0, r.goal_x - x));
  const input = sensorModes[r.sensing][0];
  const source = input + " · " + drives[map.scenario][0] + " · " + map.junction;
  switch (page) {
    case "":
      return show(modes[r.mode][0], {
        ...driver, Seed: meta.seed, Sensing: input, Tracks: s.tracks.length, "To finish · m": progress,
      }, speed, source + ". Simulated estimates drive this vehicle. Clearance is measured against truth.");
    case "simulation":
      return show(modes[r.mode][0], {
        Layout: map.junction, Lanes: map.lanes, "Lane width · m": decimal(map.lane),
        Traffic: r.traffic, Sensing: input, Tracks: s.tracks.length,
        "Est. signal": s.signal, "To finish · m": progress,
      }, speed, source + " · " + r.profile + " driver. " + drives[map.scenario][1] +
        ($("roadReference").checked ? " Truth signal: " + r.signal + "." : ""));
    case "slam":
      return show("Map localization", {
        ...state, "Start XY · m": vector([map.start_x, map.start_y]),
        "Wheel · m/s": decimal(s.speed), "Error vs truth · m": decimal(poseError(f), 3),
        "Stamp · ns": f.stamp_ns,
      }, ["XY error vs truth · m", poseError],
      "Pose in the known road map. The error compares the current estimate with the simulated ego position.");
    case "belief":
      return show("Pose uncertainty", {
        ...state, NIS: s.fixes ? decimal(s.nis, 3) : "—", Tracks: s.tracks.length,
        "Max track σ · m": s.tracks.length ? decimal(Math.max(...s.tracks.map((a) => a.sigma)), 3) : "—",
        Risk: driver.Risk,
      }, ["Pose σ · m", (g) => g.road.sensor.sigma],
      "σ is the position standard deviation along one axis. NIS is the normalized innovation squared. Risk is an uncalibrated score.");
    case "perception":
    case "prediction": {
      const a = selectedTrack(s);
      const observation = {
        Track: a ? a.id + " · " + a.kind : "None",
        "XY · m": a ? vector([a.x, a.y]) : "—",
        "Age · s": decimal(a?.age), "Track σ · m": decimal(a?.sigma, 3),
      };
      if (page === "perception") return show("Sensor tracks", {
        Detections: s.detections, "LiDAR hits": s.lidar_hits, "Est. signal": s.signal,
        Tracks: s.tracks.length, ...observation,
      }, ["Active tracks", (g) => g.road.sensor.tracks.length],
      input + ". Age measures time since observation. LiDAR dots sample the returns. Select a track to highlight it.");
      return show("Track forecast", {
        ...observation, "Velocity XY · m/s": a ? vector([a.vx, a.vy]) : "—",
        "0.5 s · m": vector(a?.future[0]), "1 s · m": vector(a?.future[1]), "2 s · m": vector(a?.future[2]),
      }, risk, "Select a track to highlight its forecast. Dots show the estimated positions in map coordinates. Risk is a scene score.");
    }
    case "reasoning": {
      const changes = frames.filter((g, i) => !i || frames[i - 1].decision !== g.decision ||
        frames[i - 1].road.sensor.override !== g.road.sensor.override);
      return show("Driving decisions", {
        ...driver, "Est. signal": s.signal, Sensing: input, Tracks: s.tracks.length,
        "Since · s": decimal(changes.at(-1).t),
      }, risk, changes.slice(-5).map((g) => decimal(g.t) + " s · " + g.decision +
        (g.road.sensor.override === "none" ? "" : " (" + g.road.sensor.override + ")")).join(" → "));
    }
    case "planning":
      return show("Local driving route", {
        ...driver, "Path points": r.path.length, "Path end · m": vector(r.path.at(-1)),
        "To finish · m": progress, "Target · km/h": decimal(3.6 * r.target_speed, 1),
      }, ["Estimated Y · m", (g) => g.road.sensor.pose[1]],
      "The route starts at the estimated pose. X increases along the road, Y to the left.");
    case "control":
      return show("Kinematic bicycle", {
        ...driver, "Target · km/h": decimal(3.6 * r.target_speed, 1), "Est. speed · km/h": decimal(3.6 * s.speed, 1),
        "Steering · °": decimal(r.steering * 180 / Math.PI), "Acceleration · m/s²": decimal(r.accel),
      }, ["Acceleration · m/s²", (g) => g.road.accel],
      "Commands for the next simulated interval. An override identifies a change to the driver command.");
  }
}
function inspectRoad(f, frames, meta, show) {
  const r = f.road;
  if (r.sensor) return inspectSensor(f, frames, meta, show);
  const e = r.ego;
  const walkers = r.actors.filter((a) => a.kind === "person").length;
  const count = {
    Vehicles: r.actors.length - walkers,
    Pedestrians: walkers,
    Signal: r.signal,
    Traffic: r.traffic,
  };
  const speed = ["Ego speed · km/h", (g) => g.road.ego.speed * 3.6];
  const gap = ["Minimum footprint gap · m", (g) => g.clearance];
  const position = { "Ego XY · m": vector([e.x, e.y]), "Yaw · °": decimal(e.yaw * 180 / Math.PI) };
  const control = { Driver: r.profile, Decision: f.decision, "Target · km/h": decimal(3.6 * r.target_speed, 1) };
  const remaining = Math.max(0, r.goal_x - e.x);
  switch (page) {
    case "":
      return show(modes[r.mode][0], { ...control, Seed: meta.seed, "To finish · m": decimal(remaining) },
        speed, modes[r.mode][1] + " Synthetic traffic · simulation only.");
    case "simulation":
      return show(modes[r.mode][0], {
        ...count, ...position, "To finish · m": decimal(remaining),
        ...(r.layout ? { Layout: r.layout.junction, Lanes: r.layout.lanes, "Lane width · m": decimal(r.layout.lane) } : {}),
      }, speed, (r.layout ? "Oracle · ground truth" : "Synthetic scene") +
        " · " + r.profile + " driver · " + modes[r.layout?.scenario ?? r.mode][1]);
    case "control":
      return show("Kinematic bicycle", {
        ...control, "Steering · °": decimal(r.steering * 180 / Math.PI),
        "Acceleration · m/s²": decimal(r.accel),
      }, ["Acceleration · m/s²", (g) => g.road.accel],
      "Pure pursuit steering and speed control · experimental simulated driver.");
    case "planning":
      return show("Local driving route", {
        ...control, "Path points": r.path.length, "Path end · m": vector(r.path.at(-1)),
        "To finish · m": decimal(remaining),
      }, ["Lateral position · m", (g) => g.road.ego.y],
      "The green line shows the current path in metres. X increases along the road, Y to the left.");
    case "reasoning": {
      const changes = frames.filter((g, i) => !i || frames[i - 1].decision !== g.decision);
      return show("Driving decisions", {
        ...control, Signal: r.signal, "Since · s": decimal(changes.at(-1).t),
      }, gap, changes.slice(-5).map((g) => decimal(g.t) + " s · " + g.decision).join("  →  "));
    }
    case "perception":
    case "prediction": {
      const forecast = page === "prediction";
      const horizon = forecast ? 1.5 : 0;
      const range = (a) => Math.hypot(a.x - e.x, a.y - e.y);
      const tracks = [...r.actors].sort((a, b) => range(a) - range(b)).slice(0, 3);
      return show(forecast ? "Projected XY · 1.5 s" : "Nearest actors · XY", {
        ...count,
        ...Object.fromEntries(tracks.map((a) => [a.id + " · m", vector([
          a.x + horizon * a.speed * Math.cos(a.yaw), a.y + horizon * a.speed * Math.sin(a.yaw),
        ])])),
      }, gap, forecast
        ? "Constant velocity overlay for the nearest actors. Turns and braking are omitted."
        : "Ideal simulator tracks with known identities. Camera detection and occlusion are unavailable.");
    }
    default:
      return show(pages[page] + " unavailable", position, gap,
        "This scenario uses the simulated pose directly. Choose Warehouse to inspect an estimated pose.");
  }
}
function inspectGrasp(f, frames, meta, show) {
  const g = f.grasp;
  const policy = graspTargeting[meta.options?.policy] ?? "Unknown";
  const action = {
    Action: g.action || "None", Phase: g.phase, Status: g.status,
    Holding: g.holding || "None",
    ...(g.error ? { Failure: g.error } : {}),
  };
  const contact = {
    "Left pad": g.contacts[0] || "Free",
    "Right pad": g.contacts[1] || "Free",
  };
  const opening = ["Gripper opening · mm", (frame) => frame.grasp.aperture * 1000];
  const height = ["Pad height · mm", (frame) => frame.grasp.fingers[0][2] * 1000];
  const detections = ["Detected colors", (frame) => frame.grasp.camera.detections.length];
  const phases = frames.filter((frame,i) => !i || frames[i-1].grasp.phase !== frame.grasp.phase);
  const sequence = phases.slice(-5).map((frame) => decimal(frame.t) + " s · " + frame.grasp.phase).join(" → ");
  switch (page) {
    case "":
      return show("Tabletop grasping", {
        Targeting: policy, ...action, Seed: meta.seed,
        "In zones": g.blocks.filter((b) => b.zone).length,
      }, opening, "Simulated SCARA arm. Each finger reports contact independently. Green edges indicate contact.");
    case "simulation":
      return show("SCARA workcell", {
        "Table · m": g.table.join(" × "), "Palm XYZ · m": vector(g.joints[4]),
        ...Object.fromEntries(g.blocks.map((b) => [
          b.color + " · m", vector([b.x,b.y,b.z]) + (b.zone ? " · " + b.zone : ""),
        ])), ...contact,
      }, height, "MuJoCo reference poses in table coordinates. The top view exposes the blocks beneath the arm.");
    case "perception":
      return show("Overhead RGB", {
        Targeting: policy, Pixels: g.camera.width + " × " + g.camera.height,
        Detections: g.camera.detections.length,
        ...Object.fromEntries(g.camera.detections.map((d) => [
          d.color + " XY · m", vector([d.x,d.y]) + " · " + d.pixels + " px",
        ])),
      }, detections, "Color detector centroids from the calibrated overhead image. The synthetic view omits arm occlusion." +
        (meta.options?.policy === "learned"
          ? " Table VLA predicts 151 joint targets directly from RGB, initial joint state and color and bin tokens. The detector checks the result."
          : ""));
    case "reasoning":
      return show("Manipulation decisions", {
        ...action, Object: g.color || g.holding || "—", Destination: g.destination || "—",
        Mission: f.mission?.status ?? "None", ...contact,
      }, ["Pads touching a block", (frame) => frame.grasp.contacts.filter(Boolean).length], sequence);
    case "planning":
      return show("Pick and place", {
        ...action, Targeting: policy, Destination: g.destination || "—",
        "Palm XY · m": vector(g.joints[4].slice(0,2)),
        "Pad target · mm": decimal(1000 * g.control?.[2], 1),
      }, height, sequence);
    case "control":
      return show("Joint position control", {
        "Arm angles · rad": vector(g.state?.slice(0,2)),
        "Arm targets · rad": vector(g.control?.slice(0,2)),
        "Wrist angle · rad": decimal(g.state?.[3], 3),
        "Opening · mm": decimal(g.aperture * 1000, 1),
        "Target · mm": decimal((g.control?.[4] + g.control?.[5]) * 1000, 1),
        ...contact,
      }, opening, "Shoulder and elbow angles are measured in joint coordinates. The jaws close along the table X axis.");
    default:
      return show(pages[page] + " unavailable", {
        Environment: modes.grasp[0], Targeting: policy, Phase: g.phase,
      }, opening, "This tabletop experiment provides camera detections, joint feedback and contact state. Select Perception or Control to inspect them.");
  }
}
function inspectFrame(f) {
  $("trackPicker").hidden = !f.road?.sensor || !["perception", "prediction"].includes(page);
  const frames = replay ? replay.frames.slice(0, index + 1) : observed;
  const meta = replay?.meta ?? live;
  const audited = inspectAudit(f, meta);
  const source = meta.source ?? meta.target;
  const id = f.run_id || meta.run_id || meta.id || "Session " + meta.generation;
  $("cursor").textContent = "Frame " + f.tick + " · " + decimal(f.t) + " s";
  const step = 1000 * (f.dt ?? 1 / 30);
  const speed = (frame) => Math.hypot(...frame.action);
  const runtime = ["Tick compute · ms", (g) => g.ms];
  const position = ["Pose error · cm", (g) => g.error * 100];
  const reward = ["Reward per tick", (g) => g.reward];
  function show(title, details, signal, note) {
    for (const key of warehousePages[page] ?? []) {
      const value = f.warehouse_methods?.[key];
      if (value) details[fieldNames[key]] = methodNames.get(value) ?? value;
    }
    $("focusTitle").textContent = title;
    $("context").textContent = note;
    const list = $("details");
    list.replaceChildren();
    for (const [name, value] of Object.entries(details)) {
      const item = document.createElement("div");
      const term = document.createElement("dt"),
        datum = document.createElement("dd");
      term.textContent = name;
      datum.textContent = value ?? "—";
      item.append(term, datum);
      list.append(item);
    }
    trace(frames, ...signal);
  }
  const scope = replay
    ? "Replay through cursor"
    : "Live samples received since connection or reset";
  if (f.grasp && !["benchmarks", "runtime", "compute"].includes(page))
    return inspectGrasp(f, frames, meta, show);
  if (f.road && !["benchmarks", "runtime", "compute"].includes(page))
    return inspectRoad(f, frames, meta, show);
  switch (page) {
    case "":
      return show(
        "Mission overview",
        {
          Execution: source,
          Decision: f.decision,
          Seed: meta.seed,
          [f.body ? "Steps" : "Goal gap · m"]: f.body ? f.steps : decimal(distance(f.ego, f.goal)),
        },
        f.body ? reward : ["Estimated goal gap · m", (g) => distance(g.ego, g.goal)],
        "Simulation only · " + id + " · " + scope,
      );
    case "simulation":
      return show(
        f.body ? "MuJoCo body state" : "MuJoCo reference state",
        f.body
          ? {
              "Body XYZ · m": vector(f.body),
              Contacts: f.contacts,
              Steps: f.steps,
              Segments: f.segments.length,
            }
          : {
              "Cart XY · m": vector(f.cart),
              Pallet: f.box ? vector(f.box) : "Removed",
              Agent: f.actor ? vector(f.actor) : "Absent",
              Goal: vector(f.goal),
            },
        f.body ? ["Height · m", (g) => g.body[2]] : ["Reference clearance · m", (g) => g.clearance],
        "Simulator ground truth for evaluation · " + id,
      );
    case "runtime": {
      const ms = frames.map((g) => g.ms);
      return show(
        "Tick timing",
        {
          "p50 · ms": decimal(percentile(ms, 0.5)),
          "p99 · ms": decimal(percentile(ms, 0.99)),
          "Over step": ms.filter((t) => t > step).length,
          Observed: frames.length,
          "Paced ticks": frames.filter((g) => g.missed != null).length,
          "Late ticks": frames.filter((g) => g.missed).length,
          "Response · ms": decimal(f.response_ms),
          "Budget · ms": decimal(f.budget_ms),
          ...Object.fromEntries(
            Object.entries(f.stages ?? {}).map(([name, v]) => [name + " · ms", decimal(v, 3)]),
          ),
        },
        runtime,
        scope +
          " · " +
          decimal(step) +
          " ms simulated step. Compute excludes delivery and rendering. Late ticks include dispatch and worker round trip at the selected speed. Manual steps have no deadline.",
      );
    }
    case "compute":
      return show(
        "Execution target",
        {
          Worker: source,
          "Server CPU · ms": decimal(f.server_cpu_ms),
          "Server step · ms": decimal(f.server_step_ms),
          "Server load · 1 min": decimal(f.server_load),
          Source: replay ? "Recording" : connected ? "Live" : "Disconnected",
          "Available targets": f.road || f.grasp ? "Mac mini" : live?.targets.join(", ") ?? "—",
          Run: id,
        },
        runtime,
        "Select a configured target and choose Load to reset the live simulation. Server metrics describe the orchestrator, including process CPU across threads. Remote utilization unavailable.",
      );
    case "benchmarks":
      compare(frames);
      return show(
        "Run comparison",
        {
          "Active run": id,
          Seed: meta.seed,
          Source: source,
          Environment: modes[meta.mode][0],
        },
        runtime,
        scope +
          ". Both columns include samples through the current simulation time or run end. Compare matching scenarios for accuracy.",
      );
    case "control":
      if (audited)
        return show(
          "Velocity audit",
          {
            Controller: f.controller,
            "Requested XY · m/s": vector(f.safety.request),
            "Applied XY · m/s": vector(f.safety.velocity),
            "Next XY · m/s": vector(f.action),
            Source: f.safety.source,
            Intervention: f.intervention ?? "—",
            Decision: f.decision,
            "Filter reason": f.safety.reason,
          },
          ["Applied speed · m/s", (g) => g.safety && Math.hypot(...g.safety.velocity)],
          "Request and applied velocity cover the interval ending at this frame. Next XY is the new controller request, before any queue delay or manual override.",
        );
      if (f.actor_sha256)
        return show(
          "Humanoid feedback policy",
          {
            Policy: policyNames[f.decision],
            ...(f.backend ? { "Policy backend": methodNames.get(f.backend) } : {}),
            "Forward · m": decimal(f.forward_m),
            ...lateralDisplacement(f),
            ...trialDetails(f, meta.mode),
            Steps: f.steps,
            "Episode return": decimal(f.episode_return),
            "Inference / tick · ms": decimal(f.inference_ms),
            Revision: f.revision.slice(0, 10),
          },
          ["Forward displacement · m", (g) => g.forward_m],
          (["tqc-ramp", ...trialPolicies].includes(f.decision) ? bodyPolicyNote(f.decision) + " " : "") +
            "One observation and action per Gymnasium step. Each displayed tick includes up to two steps.",
        );
      return show(
        !f.body ? "Planar velocity request"
          : f.decision === "heading" ? "Ant heading feedback"
          : f.decision === "stride" ? "Ant stride feedback"
          : f.decision === "sprint" ? "Ant sprint feedback"
          : f.decision === "traction" ? "Ant traction feedback"
          : "Open-loop actuation",
        f.body
          ? {
              Signal: f.decision,
              ...(f.backend ? { "Policy backend": methodNames.get(f.backend) } : {}),
              ...(Number.isFinite(f.forward_m) ? { "Forward · m": decimal(f.forward_m) } : {}),
              ...lateralDisplacement(f),
              ...trialDetails(f, meta.mode),
              ...(Number.isFinite(f.episode_return) ? { "Episode return": decimal(f.episode_return) } : {}),
              Effort: meta.options?.effort,
              Steps: f.steps,
              Contacts: f.contacts,
            }
          : {
              Controller: f.controller,
              "Applied XY · m/s": vector(f.applied),
              Intervention: f.intervention ?? "—",
              "VX · m/s": decimal(f.action[0]),
              "VY · m/s": decimal(f.action[1]),
              "Command · m/s": decimal(speed(f)),
              Decision: f.decision,
            },
        f.body ? reward : ["Command speed · m/s", speed],
        f.body
          ? bodyPolicyNote(f.decision)
          : "Velocities in map axes · simulated cart only. No safety audit available for this frame.",
      );
  }
  if (f.body)
    return show(
      pages[page] + " unavailable",
      {
        Environment: modes[meta.mode][0],
        Signal: f.decision,
      },
      reward,
      "Choose Warehouse and Load, or select a warehouse recording to inspect this subsystem.",
    );
  const moving = (g) => g.objects.filter((o) => o.moving).length;
  switch (page) {
    case "slam":
      return show(
        "Prior-map localization",
        {
          "Estimate XY · m": vector(f.ego),
          "Reference XY · m": vector(f.cart),
          "X error · cm": decimal(100 * (f.ego[0] - f.cart[0])),
          "Y error · cm": decimal(100 * (f.ego[1] - f.cart[1])),
        },
        position,
        "Yellow marks the estimated trajectory. Blue shows the simulator reference with Route enabled. Fixed-heading warehouse localization.",
      );
    case "perception":
      return show(
        "Scan tracking",
        {
          "Occupied interior cells": f.occupied?.length,
          "Displayed returns": f.scan.length,
          Moving: moving(f),
          Tracks: f.objects.length,
          "Remembered box": vector(f.map_change),
          ...Object.fromEntries(
            f.objects.map((o) => [
              "Track " + o.identity + (o.moving ? " · moving" : " · still"),
              vector(o.xy),
            ]),
          ),
        },
        ["Active tracks", (g) => g.objects.length],
        "Track centers in map XY metres · yellow marks moving tracks and cyan marks stationary tracks.",
      );
    case "prediction": {
      const ready = (g) => g.objects.filter((o) => o.future.length);
      return show(
        "Track forecasts",
        {
          Ready: ready(f).length,
          ...Object.fromEntries(
            Object.entries(f.risk ?? {}).map(([k, r]) => [
              "#" + k + " peak overlap",
              decimal(100 * Math.max(...r), 1) + "%",
            ]),
          ),
          "Warming up": f.objects.length - ready(f).length,
          ...Object.fromEntries(
            ready(f).flatMap((o) =>
              o.future.map((xy, i) => [
                "#" + o.identity + " · " + [0.25, 0.5, 1][i] + " s",
                vector(xy),
              ]),
            ),
          ),
        },
        ["Forecast tracks", (g) => ready(g).length],
        "Predicted XY positions in metres. Experimental peak disc overlap at the three horizons assumes constant command and 0.47 m combined radius. Uncalibrated.",
      );
    }
    case "belief":
      return show(
        "Position uncertainty",
        {
          "NEES · XY": decimal(f.nees),
          "Spread · cm": decimal(100 * f.sigma),
          "Error · cm": decimal(100 * f.error),
          "σX · cm": decimal(100 * Math.sqrt(f.cov?.[0]?.[0])),
          "σY · cm": decimal(100 * Math.sqrt(f.cov?.[1]?.[1])),
          ...(f.belief_update ? {
            "Wall fixes": f.belief_update.fixes,
            "NIS per fix": f.belief_update.nis.map(n => decimal(n)).join(" / ") || "No update",
            "Planner margin · cm": decimal(100 * f.belief_update.planner_margin),
            "Localization gate": f.belief_update.localized ? "Open" : "Relocalize",
            Implementation: methodNames.get(f.warehouse_methods?.backend) ?? "Unspecified",
          } : {}),
        },
        ["2√trace(P) · cm", (g) => g.sigma * 100],
        f.belief_update
          ? "The planner adds this spread to clearance. At 20 cm the cart requests relocalization. NEES uses ground truth for evaluation only."
          : "Spread is twice the root of summed XY variances. Reference error uses simulator truth. Older runs omit axis variances.",
      );
    case "reasoning": {
      const decision = (g) => g.agent?.action ?? g.decision;
      const changes = frames.filter((g, i) => !i || decision(g) !== decision(frames[i - 1]));
      return show(
        audited && f.agent ? agentName(f) + " decisions" : "Decision history",
        {
          ...(audited && f.agent
            ? { Policy: f.agent.policy, Action: f.agent.action, "Tools used": f.agent.tools.length }
            : {}),
          Current: f.decision,
          Reason: f.reason,
          Guidance: f.guidance ?? "local",
          "Tree action": f.task?.action,
          "Recovery ticks": f.task?.recovery_ticks,
          "Yield to track": f.hazard,
          "Since · s": decimal(changes.at(-1).t),
          Previous: changes.length > 1 ? decision(changes.at(-2)) : "—",
        },
        ["Moving tracks", moving],
        (audited ? "" : "No agent audit available. ") + changes
          .slice(-5)
          .map((g) => decimal(g.t) + " s · " + decision(g))
          .join("  →  "),
      );
    }
    case "planning":
      return show(
        "Waypoint guidance",
        {
          Guidance: f.guidance ?? "local",
          "A* points": f.candidate?.length,
          "Target XY · m": vector(f.waypoint),
          "Goal XY · m": vector(f.goal),
          Plan: f.decision,
          "Remembered box": vector(f.map_change),
        },
        ["Waypoint gap · m", (g) => distance(g.ego, g.waypoint)],
        "Dashed line shows active guidance. Green A* is diagnostic only. Hidden surfaces may obstruct it. Interactive guidance reserves extra space in this overlay and checks projected conflicts while yielding.",
      );
  }
}

// The RGB-D source pair is indexed by the presented video frame.
const cloudCanvas = $("cloud");
let cloudRow,
  cloudFrame = -1,
  cloudRequest,
  vertices = [],
  pitch = 0.1,
  drag;
function resetCloud(row) {
  cloudRequest?.abort();
  cloudRow = row;
  cloudFrame = -1;
  vertices = [];
  $("cloudPanel").hidden = !row.cloud;
  $("cloudBody").hidden = true;
  $("cloudToggle").textContent = "Show 3D";
  pressedCloud(false);
}
function pressedCloud(open) {
  $("cloudToggle").setAttribute("aria-expanded", String(open));
}
function drawCloud() {
  if ($("cloudBody").hidden || !cloudCanvas.clientWidth) return;
  const dpr = Math.min(devicePixelRatio, 2),
    w = cloudCanvas.clientWidth,
    h = cloudCanvas.clientHeight;
  cloudCanvas.width = w * dpr;
  cloudCanvas.height = h * dpr;
  const ctx = cloudCanvas.getContext("2d");
  ctx.scale(dpr, dpr);
  const yaw = (Number($("yawCloud").value) * Math.PI) / 180;
  const cy = Math.cos(yaw),
    sy = Math.sin(yaw),
    cp = Math.cos(pitch),
    sp = Math.sin(pitch);
  const zoom = Number($("zoomCloud").value) / 100,
    focal = Math.min(w * 0.76, h * 1.05) * zoom;
  const pts = [];
  for (const [x, y, z, color] of vertices) {
    const u = cy * x + sy * (z - 2),
      v = -sy * x + cy * (z - 2);
    const depth = 2 + cp * v + sp * y;
    if (depth < 0.12) continue;
    const px = w / 2 + (u * focal) / depth,
      py = h / 2 + ((cp * y - sp * v) * focal) / depth;
    if (px >= 0 && py >= 0 && px < w && py < h) pts.push([depth, px, py, color]);
  }
  pts.sort((a, b) => b[0] - a[0]);
  const size = Math.max(2, Math.min(10, focal / 78));
  for (const [, x, y, color] of pts) {
    ctx.fillStyle = color;
    ctx.fillRect(x - size / 2, y - size / 2, size, size);
  }
}
async function showCloud(seconds) {
  if (!cloudRow?.cloud || $("cloudBody").hidden || $("media").hidden) return;
  const i = Math.min(cloudRow.count - 1, Math.floor(seconds * cloudRow.fps + 1e-5));
  if (i === cloudFrame) return;
  cloudFrame = i;
  cloudRequest?.abort();
  const req = (cloudRequest = new AbortController());
  $("cloudInfo").textContent = "Loading frame " + i + "…";
  try {
    const response = await fetch(base + "/api/clouds/" + cloudRow.key + "/" + i, {
      signal: req.signal,
    });
    if (!response.ok) throw Error();
    const data = new DataView(await response.arrayBuffer());
    if (req.signal.aborted) return;
    if (data.getUint32(0) !== 0x52444331 || data.getUint32(4, true) !== i) throw Error();
    const points = [];
    for (let j = 24; j < data.byteLength; j += 9) {
      points.push([
        data.getInt16(j, true) / 1000,
        data.getInt16(j + 2, true) / 1000,
        data.getInt16(j + 4, true) / 1000,
        "rgb(" +
          data.getUint8(j + 6) +
          "," +
          data.getUint8(j + 7) +
          "," +
          data.getUint8(j + 8) +
          ")",
      ]);
    }
    vertices = points;
    const skew = (data.getFloat64(16, true) - data.getFloat64(8, true)) * 1000;
    $("cloudInfo").textContent =
      "Frame " +
      i +
      " · " +
      vertices.length.toLocaleString() +
      " points · depth − RGB " +
      skew.toFixed(1) +
      " ms";
    drawCloud();
  } catch {
    if (req.signal.aborted) return;
    vertices = [];
    drawCloud();
    $("cloudInfo").textContent = "Cloud unavailable for frame " + i;
  }
}
$("cloudToggle").onclick = () => {
  const open = $("cloudBody").hidden;
  $("cloudBody").hidden = !open;
  $("cloudToggle").textContent = open ? "Hide 3D" : "Show 3D";
  pressedCloud(open);
  cloudRequest?.abort();
  cloudFrame = -1;
  if (open) showCloud(video.currentTime);
};
for (const event of ["seeked", "pause", "loadeddata"])
  video.addEventListener(event, () => showCloud(video.currentTime));
if (video.requestVideoFrameCallback) {
  const present = (_, meta) => {
    showCloud(meta.mediaTime);
    video.requestVideoFrameCallback(present);
  };
  video.requestVideoFrameCallback(present);
} else video.addEventListener("timeupdate", () => showCloud(video.currentTime));
cloudCanvas.onpointerdown = (e) => {
  cloudCanvas.setPointerCapture(e.pointerId);
  drag = [e.clientX, e.clientY, Number($("yawCloud").value), pitch];
};
cloudCanvas.onlostpointercapture = () => (drag = null);
cloudCanvas.onpointermove = (e) => {
  if (!drag) return;
  $("yawCloud").value = drag[2] + (e.clientX - drag[0]) * 0.4;
  pitch = Math.max(-1.2, Math.min(1.2, drag[3] - (e.clientY - drag[1]) * 0.006));
  drawCloud();
};
$("yawCloud").oninput = $("zoomCloud").oninput = drawCloud;
$("cloudReset").onclick = () => {
  pitch = 0;
  $("yawCloud").value = 0;
  $("zoomCloud").value = 100;
  drawCloud();
};
new ResizeObserver(drawCloud).observe(cloudCanvas);

// Each benchmark uses its package's own fixture, independent of the Studio session.
const trialsByPage = {
  simulation: ["robotics-sim"],
  slam: ["slam-baselines"],
  perception: ["perception-lab"],
  prediction: ["prediction-lab"],
  belief: ["robotics-belief"],
  reasoning: ["reasoning-lab"],
  planning: ["motion-planning-lab"],
  control: ["control-lab", "robotics-safety"],
  runtime: ["robotics-runtime", "robotics-core"],
  datasets: ["robotics-viz"],
  compute: ["robotics-bench", "robotics-runtime"],
};
const trialTopics = new Map([
  ["robotics-sim", "MuJoCo corridor policies"],
  ["slam-baselines", "IMU and position fixes"],
  ["perception-lab", "Object segmentation"],
  ["prediction-lab", "Trajectory forecasts"],
  ["robotics-belief", "Filtering and smoothing"],
  ["reasoning-lab", "Task recovery"],
  ["motion-planning-lab", "Grid routes"],
  ["control-lab", "Scalar tracking"],
  ["robotics-safety", "Braking constraints"],
  ["robotics-runtime", "Job scheduling"],
  ["robotics-core", "Sensor synchronization"],
  ["robotics-bench", "Sensor queue policies"],
  ["robotics-viz", "3D trajectory simplification"],
]);
const loadMethods = (() => {
  const form = $("benchForm"),
    inputs = $("benchInputs"),
    packages = $("benchPackage"),
    choices = $("benchChoices"),
    status = $("benchStatus"),
    submit = $("benchSubmit"),
    download = $("benchDownload");
  const panel = $("methodBench");
  const results = new Map();
  let catalog, loading = false;
  function remember(key, value) {
    try {
      localStorage.setItem(base + "/bench/" + key, JSON.stringify(value));
    } catch { /* The page stays usable with storage disabled. */ }
  }
  function recalled(key) {
    try {
      return JSON.parse(localStorage.getItem(base + "/bench/" + key));
    } catch {
      return null;
    }
  }

  function selected() {
    return Array.from(choices.querySelectorAll("input:checked"), (item) => item.value);
  }
  function selectionChanged() {
    const count = selected().length;
    submit.disabled = !count || count > 8;
    submit.textContent = count === 1 ? "Run method" : "Run comparison";
    status.textContent = submit.disabled ? "Select between one and eight methods." : "";
  }
  function list() {
    const name = packages.value;
    remember("page:" + page, name);
    const previous = recalled("options:" + name);
    const seed = previous?.seed;
    $("benchSeed").value = Number.isInteger(seed) && seed >= 0 && seed <= 999999 ? seed : 41;
    const saved = Array.isArray(previous?.methods) ? previous.methods : [];
    const restore = catalog[name].some((entry) => saved.includes(entry.name));
    const topic = trialTopics.get(name) ?? name;
    $("benchTitle").textContent = "Compare · " + topic;
    $("benchHelp").textContent =
      "This local CPU trial uses simulated inputs. Live settings and recording playback stay unchanged.";
    choices.replaceChildren();
    catalog[packages.value].forEach(({ name, revision, description }, i) => {
      const label = document.createElement("label"),
        check = document.createElement("input");
      check.type = "checkbox";
      check.value = name;
      check.checked = restore ? saved.includes(name) : i < 3;
      label.append(check);
      labelled(label, name + " · v" + revision, description);
      choices.append(label);
    });
    selectionChanged();
    $("benchResults").hidden = !results.has(name);
    if (results.has(name)) display(results.get(name));
  }
  function configurePackages() {
    const available = trialsByPage[page] ?? Object.keys(catalog).sort();
    const names = available.filter((name) => catalog[name]?.length);
    form.hidden = !names.length;
    $("benchResults").hidden = true;
    if (!names.length) {
      status.textContent = "No matching benchmark is installed on this host.";
      return;
    }
    packages.replaceChildren(...names.map((name) => new Option(name, name)));
    const previous = recalled("page:" + page);
    if (names.includes(previous)) packages.value = previous;
    list();
  }
  function display(result) {
    const { runs, experiment_id, seed } = result;
    const table = $("benchTable");
    const metrics = new Set(runs.flatMap((run) => Object.keys(run.metrics)));
    table.replaceChildren();
    function row(label, values, heading = false) {
      const tr = table.insertRow();
      [label, ...values].forEach((value, index) => {
        const cell = document.createElement(heading || !index ? "th" : "td");
        if (heading || !index) cell.scope = heading ? "col" : "row";
        cell.textContent = value;
        tr.append(cell);
      });
    }
    const number = (n) => Number.isFinite(n) ? String(Number(n.toPrecision(6))) : "—";
    row("Metric", runs.map((run) => run.method), true);
    for (const key of metrics) {
      row(key.replaceAll("_", " "), runs.map((run) => number(run.metrics[key])));
    }
    row("Elapsed · ms", runs.map((run) => number(run.elapsed_ns / 1e6)));
    $("benchSummary").textContent =
      "Last result · " + result.package + " · Seed " + seed + " · " + experiment_id;
    if (download.hasAttribute("href")) URL.revokeObjectURL(download.href);
    const blob = new Blob([JSON.stringify(result, null, 2)], { type: "application/json" });
    download.href = URL.createObjectURL(blob);
    download.download = result.package + "-" + experiment_id + ".json";
    $("benchResults").hidden = false;
  }
  form.onsubmit = async (event) => {
    event.preventDefault();
    if (inputs.disabled || submit.disabled) return;
    const request = {
      package: packages.value,
      methods: selected(),
      seed: $("benchSeed").valueAsNumber,
    };
    inputs.disabled = true;
    status.textContent = "Running the selected methods…";
    try {
      const result = await get("/api/methods", {
        method: "POST",
        headers: { "Content-Type": "application/json", "X-Simulation": "1" },
        body: JSON.stringify(request),
        signal: AbortSignal.timeout(60000),
      });
      results.set(request.package, result);
      if (packages.value === request.package && !form.hidden) {
        display(result);
        status.textContent = "Comparison complete.";
      }
    } catch (error) {
      if (packages.value !== request.package || form.hidden) return;
      status.textContent = error.name === "TimeoutError"
        ? "Timed out waiting for results. Check the local worker before retrying."
        : "Could not run these methods. Check the local worker and try again.";
    } finally {
      inputs.disabled = false;
    }
  };
  packages.onchange = list;
  choices.onchange = $("benchSeed").oninput = () => {
    selectionChanged();
    if (!submit.disabled && $("benchSeed").checkValidity())
      remember("options:" + packages.value, {
        methods: selected(), seed: $("benchSeed").valueAsNumber,
      });
  };
  async function load() {
    const anchor = $(page === "datasets" ? "dataStatus" : "inspector");
    anchor.before(panel);
    panel.open = page === "benchmarks";
    $("benchTitle").textContent = "Compare methods";
    $("benchHelp").textContent = "Only installed local CPU benchmarks are available.";
    if (catalog) return configurePackages();
    if (loading) return;
    loading = true;
    $("benchRetry").hidden = true;
    status.textContent = "Loading installed methods…";
    try {
      const response = await get("/api/methods");
      catalog = response.packages;
      configurePackages();
    } catch {
      catalog = null;
      status.textContent = "Local benchmarks unavailable. Studio playback is independent.";
      $("benchRetry").hidden = false;
    } finally {
      loading = false;
    }
  }
  $("benchRetry").onclick = () => {
    load();
    panel.open = true;
  };
  return load;
})();
initMissions();
locate();
