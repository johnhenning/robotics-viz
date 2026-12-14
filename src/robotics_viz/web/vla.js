"use strict";

// This lab owns a separate run and cursor. No Studio playback or control
// operations pass through this endpoint.
const { initVla, paintVla } = (() => {
  const positions = [
    "between the plate and the ramekin",
    "next to the ramekin",
    "from table center",
    "on the cookie box",
    "in the top drawer of the wooden cabinet",
    "on the ramekin",
    "next to the cookie box",
    "on the stove",
    "next to the plate",
    "on the wooden cabinet",
  ];
  const labels = {
    idle: "Ready to run", starting: "Starting policy", running: "Running", paused: "Paused",
    cancelled: "Cancelled", success: "Goal reached", timeout: "Time limit reached", failed: "Run failed",
  };
  const actions = ["ΔX", "ΔY", "ΔZ", "ΔRx", "ΔRy", "ΔRz", "Grip"];
  const scenes = ["Plate and ramekin", "By ramekin", "Table center", "On cookie box", "Top drawer",
    "On ramekin", "By cookie box", "On stove", "By plate", "On cabinet"];
  const rows = [], history = new Map();
  let panel, current, cursor = null, timer, reading, editing = false, visible = false;
  const active = () => ["running", "starting", "paused"].includes(current?.status);
  const example = () => "pick up the black bowl " + positions[+$("vlaTask").value] + " and place it on the plate";
  const canPoll = () => panel.open && !panel.hidden && !$("studio").hidden && !document.hidden;

  const hostNames = { local: "Mac mini", testbench: "Testbench" };
  const descriptions = {
    smolvla: "SmolVLA · Two cameras and arm state · Relative motion",
    pi05: "π₀.₅ · Two cameras and arm state · Relative motion",
    xvla: "X-VLA · Two cameras and arm state · Absolute pose",
    openvla: "OpenVLA 7B · Overhead camera only · Relative motion",
  };
  const fallback = [{ id: "smolvla", label: "SmolVLA", hosts: ["local"] }];
  let models = [], catalogKey = "";

  function setHosts(preferred) {
    const model = models.find(m => m.id === $("vlaModel").value);
    const hosts = model?.hosts || [];
    $("vlaHost").replaceChildren(...hosts.map(id => new Option(hostNames[id], id)));
    if (hosts.includes(preferred)) $("vlaHost").value = preferred;
    $("vlaModelInfo").textContent = descriptions[model?.id] ?? "";
  }

  function choices(run, newRun) {
    const next = run.models || fallback;
    const key = JSON.stringify(next);
    if (key === catalogKey && !newRun) return;
    catalogKey = key;
    models = next;
    const selected = newRun && run.id ? run.model : $("vlaModel").value;
    $("vlaModel").replaceChildren(...models.map(({id, label, hosts}) => {
      const item = new Option(label + (hosts.length ? "" : " · unavailable"), id);
      item.disabled = !hosts.length;
      return item;
    }));
    if (models.some(m => m.id === selected && m.hosts.length)) $("vlaModel").value = selected;
    setHosts(newRun && run.id ? run.host : $("vlaHost").value);
  }

  function controls() {
    const text = $("vlaText").value;
    const goal = text === example() ? "" : "Scene goal · " + example();
    if ($("vlaGoal").textContent !== goal) $("vlaGoal").textContent = goal;
    $("vlaText").setCustomValidity(text.trim() && /^[ -~]+$/.test(text)
      ? "" : "Enter a single line of printable English text.");
    $("vlaStart").disabled = !current || active() || editing || !$("vlaHost").value;
    $("vlaModel").disabled = editing || active() || !models.length;
    $("vlaHost").disabled = editing || active() || $("vlaHost").length < 2;
    $("vlaPause").disabled = editing || !active();
    $("vlaPause").textContent = current?.status === "paused" ? "Resume" : "Pause";
    $("vlaCancel").disabled = editing || !active();
    $("vlaExport").hidden = active() || !current?.count;
    $("vlaSeek").disabled = editing || !(current?.count > 1);
    $("vlaLatest").disabled = editing || cursor === null;
    for (const id of ["vlaTask","vlaSeed","vlaText","vlaExample"])
      $(id).disabled = editing || active();
  }

  function trace(frame) {
    // Recover every command even if this tab missed frames during inference.
    current.actions?.forEach((row, i) => history.set(i, row));
    const values = frame.libero.action;
    if (values?.length === actions.length) history.set(frame.tick, values);
    const x = tick => 2 + 156 * tick / Math.max(1, current.count - 1);
    const absolute = frame.libero.control_mode === "absolute";
    $("vlaUnits").textContent = absolute ? "m · rad · grip" : "−1 to +1";
    rows.forEach(({line, mark, value, label}, i) => {
      const range = absolute && i < 6 ? (i < 3 ? 2 : 3.15) : 1;
      const y = value => 10 - 9 * value / range;
      label.textContent = absolute ? actions[i].replace("Δ", "") : actions[i];
      let d = "";
      for (const [tick, row] of history)
        if (Number.isFinite(row[i])) d += "M" + x(tick) + ",10V" + y(row[i]);
      line.setAttribute("d", d);
      mark.setAttribute("d", "M" + x(frame.tick) + ",0V20");
      value.textContent = decimal(values?.[i]);
    });
  }

  function display(run) {
    choices(run, run.id !== current?.id);
    if (run.id !== current?.id) {
      history.clear();
      cursor = null;
      if (run.id && Number.isInteger(run.task)) {
        $("vlaTask").value = String(run.task);
        $("vlaSeed").value = run.seed;
        $("vlaText").value = run.text;
      }
    }
    current = run;
    const f = run.frame;
    const status = labels[run.status];
    const name = models.find(m => m.id === (run.model || "smolvla"))?.label || run.model;
    $("vlaIdentity").hidden = !run.id;
    $("vlaIdentity").textContent = [name, hostNames[run.host || "local"],
      f?.revision?.slice(0, 10)].filter(Boolean).join(" · ");
    $("vlaStatus").textContent = status;
    $("vlaStatus").dataset.status = run.status;
    $("vlaBadge").hidden = !active();
    $("vlaBadge").textContent = "Last seen · " + status;
    $("vlaProgress").textContent = f ? (run.count - 1) + " / " + f.limit + " steps" : "";
    $("vlaProgressBar").max = f?.limit || 1;
    $("vlaProgressBar").value = Math.max(0, run.count - 1);
    $("vlaReason").textContent = run.reason || (
      run.status === "idle" ? "Choose a scene and start a run to see the overhead camera, wrist camera and action trace."
      : run.status === "starting" ? "Waiting for the first simulated frame." : ""
    );
    $("vlaPrompt").hidden = !run.id;
    $("vlaPrompt").textContent = run.id
      ? "Scene " + run.task + " · Seed " + run.seed + " · “" + run.text + "”" : "";
    panel.querySelector(".vlaData").hidden = panel.querySelector(".vlaScrub").hidden =
      $("vlaPose").hidden = !f;
    if (f) {
      const data = f.libero;
      for (const [id, png] of [["vlaOverhead", data.overhead], ["vlaWrist", data.wrist]]) {
        const image = "data:image/png;base64," + png;
        if ($(id).getAttribute("src") !== image) $(id).src = image;
      }
      $("vlaTime").textContent = "#" + f.tick + " · " + decimal(f.t) + " s";
      $("vlaSeek").max = run.count - 1;
      $("vlaSeek").value = f.tick;
      $("vlaPose").textContent = "Tool XYZ · " + vector(data.state?.slice(0,3)) +
        " m · " + f.backend + " · Physics and camera " + decimal(f.ms,1) + " ms" +
        (f.inference_ms ? " · Policy " + decimal(f.inference_ms,1) + " ms" : "");
      trace(f);
    }
    controls();
  }

  function schedule(delay) {
    clearTimeout(timer);
    if (canPoll() && !editing) timer = setTimeout(() => request("status"), delay);
  }
  async function request(op, args = {}) {
    if (!canPoll() || editing) return;
    clearTimeout(timer);
    reading?.abort();
    const query = op === "status";
    const abort = new AbortController();
    reading = query ? abort : null;
    editing = !query;
    if (query && cursor !== null) {
      args.tick = cursor;
      args.id = current.id;
    }
    if (!query) {
      cursor = null;
      if (op !== "start") args.id = current.id;
    }
    controls();
    let retry = false;
    try {
      const run = await get("/api/vla", {
        method: "POST",
        headers: { "Content-Type": "application/json", "X-Simulation": "1" },
        body: JSON.stringify({op, ...args}),
        signal: AbortSignal.any([abort.signal, AbortSignal.timeout(15000)]),
      });
      if (abort.signal.aborted) return;
      if (run.error) throw new Error(run.error);
      $("vlaError").hidden = true;
      display(run);
    } catch {
      if (abort.signal.aborted) return;
      retry = true;
      cursor = null;
      $("vlaError").hidden = false;
      $("vlaError").textContent = query
        ? "Status unavailable. Retrying the latest frame…"
        : "The request could not be confirmed. Checking the current run…";
    } finally {
      if (!abort.signal.aborted) {
        editing = false;
        reading = null;
        controls();
        schedule(retry ? 1800 : current?.status === "running" ? 200 : active() ? 900 : 2500);
      }
    }
  }

  function visibility() {
    const enabled = canPoll();
    if (visible === enabled) return;
    visible = enabled;
    if (enabled) request("status");
    else {
      clearTimeout(timer);
      reading?.abort();
    }
  }

  function initVla() {
    panel = $("vlaPanel");
    scenes.forEach((name, i) => {
      const option = new Option(i + " · " + name, i);
      option.title = positions[i];
      $("vlaTask").add(option);
    });
    $("vlaExample").onclick = $("vlaTask").onchange = () => {
      $("vlaText").value = example();
      controls();
    };
    $("vlaText").value = example();
    $("vlaText").oninput = controls;
    $("vlaModel").onchange = () => {
      setHosts($("vlaHost").value);
      controls();
    };
    $("vlaForm").onsubmit = e => {
      e.preventDefault();
      if (!$("vlaStart").disabled)
        request("start", {...(current.models ? {model: $("vlaModel").value, host: $("vlaHost").value} : {}),
          task: +$("vlaTask").value, text: $("vlaText").value, seed: $("vlaSeed").valueAsNumber});
    };
    $("vlaPause").onclick = () => request(current.status === "paused" ? "resume" : "pause");
    $("vlaExport").onclick = async () => {
      const id = current.id;
      $("vlaExport").disabled = true;
      try {
        const res = await fetch(base + "/api/vla", {
          method: "POST", headers: { "Content-Type": "application/json", "X-Simulation": "1" },
          body: JSON.stringify({op: "export", id}), signal: AbortSignal.timeout(60000)
        });
        if (!res.ok) throw new Error();
        const a = document.createElement("a");
        a.download = (current.model || "smolvla") + "-" + id + ".json";
        a.href = URL.createObjectURL(await res.blob());
        a.click();
        setTimeout(() => URL.revokeObjectURL(a.href), 30000);
      } catch {
        notify("Download failed. Check whether a new run has started.");
      } finally {
        $("vlaExport").disabled = false;
      }
    };
    $("vlaCancel").onclick = () => request("cancel");
    $("vlaSeek").oninput = e => {
      cursor = e.target.valueAsNumber;
      reading?.abort();
      schedule(70);
    };
    $("vlaLatest").onclick = () => {
      cursor = null;
      request("status");
    };
    for (const action of actions) {
      const row = document.createElement("div");
      const label = document.createElement("span");
      label.textContent = action;
      row.append(label);
      const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
      svg.setAttribute("viewBox", "0 0 160 20");
      svg.setAttribute("preserveAspectRatio", "none");
      svg.setAttribute("aria-hidden", "true");
      function path(color) {
        const line = document.createElementNS(svg.namespaceURI, "path");
        line.setAttribute("stroke", color);
        svg.append(line);
        return line;
      }
      path("#425877").setAttribute("d","M0,10H160");
      const line = path("currentColor"), mark = path("#ffffffad");
      const value = document.createElement("output");
      rows.push({line,mark,value,label});
      row.append(svg,value);
      $("vlaChannels").append(row);
    }
    panel.ontoggle = visibility;
    document.addEventListener("visibilitychange", visibility);
    new MutationObserver(visibility).observe($("studio"), { attributes:true, attributeFilter:["hidden"] });
    controls();
  }

  function paintVla() {
    const hidden = !live?.vla || experiment !== "vla";
    if (panel.hidden !== hidden) {
      panel.hidden = hidden;
      panel.open = !hidden;
    }
    visibility();
  }
  return { initVla, paintVla };
})();
