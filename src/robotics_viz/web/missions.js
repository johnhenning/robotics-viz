// Only a reviewed, server-issued plan ID may start a mission.
let prepared, currentDomain, missionRevision, planMessage = "", requesting = false;
function invalidateMission() {
  prepared = null;
  planMessage = "";
}
function initMissions() {
  initVla();
  for (const id of ["instruction", "engine"]) $(id).oninput = () => {
    invalidateMission();
    paint();
  };
  $("planner").onsubmit = async e => {
    e.preventDefault();
    if (prepared || requesting || $("previewPlan").disabled) return;
    requesting = true;
    const revision = missionRevision;
    const text = $("instruction").value.trim();
    const engine = $("engine").value;
    planMessage = "Interpreting instruction…";
    paint();
    try {
      const result = await get("/api/control", {
        method: "POST",
        headers: { "Content-Type": "application/json", "X-Simulation": "1" },
        signal: AbortSignal.timeout(36000),
        body: JSON.stringify({op:"plan", generation:live.generation, tick:live.frame.tick, text, engine}),
      });
      if (!replay && revision === missionRevision && $("instruction").value.trim() === text &&
          engine === $("engine").value) {
        const crossing = live.mode === "crossing" && result.steps?.some(s => s.lane === "south");
        planMessage = result.error || (crossing
          ? "South route can result in contact with the moving actor. Try Move clear with Pass memory."
          : "Review the steps before running.");
        prepared = result.id ? result : null;
      }
    } catch {
      if (revision === missionRevision) planMessage = "Could not preview this instruction. Check the episode and try again.";
    } finally {
      requesting = false;
      paint();
    }
  };
  $("runPlan").onclick = async () => {
    if (!prepared || replay || live.generation !== prepared.generation) return;
    const {id, tick} = prepared;
    invalidateMission();
    await control("execute", {id, tick});
  };
  $("cancelPlan").onclick = () => control("cancel");
}
function paintMission(frame) {
  paintVla();
  const active = !replay && live.executing;
  const domain = !replay && live.instructions;
  const learned = frame.grasp?.method === "learned";
  const revision = replay ? "record" : [live.generation,live.sequence,frame.tick].join("/");
  if (missionRevision !== revision) {
    missionRevision = revision;
    invalidateMission();
  }
  const marked = frame.mission;
  $("mission").hidden = replay ? !marked && !frame.grasp : !live.engines?.length || !!frame.segments;
  if ($("mission").hidden) return;
  const key = [domain, live?.generation, replay?.meta?.id, learned].join("/");
  if (key !== currentDomain) {
    currentDomain = key;
    $("instruction").value = "";
    const samples = domain === "grasp"
      ? ["Put the red block in the left bin", "Move the blue cube to the right",
         ...(learned ? [] : ["Pick up the green block", "Return home"])]
      : domain === "car" ? [frame.road.layout?.junction === "motorway" || frame.road.layout?.junction === "ramp"
          ? "Drive 80 meters then stop" : "Drive 20 meters then stop", "Stay in this lane and drive at 15 m/s",
          ...(frame.road.layout?.scenario === "city" ? ["Wait for green then go"] : [])]
      : ["Wait 1 second then go", "Go to the north goal", "Advance 1 meter then stop"];
    $("instruction").placeholder = samples[0];
    $("requests").replaceChildren(...samples.map(text => {
      const b = document.createElement("button");
      b.textContent = text;
      b.onclick = () => {
        $("instruction").value = text;
        invalidateMission();
        paint();
        $("instruction").focus();
      };
      return b;
    }));
    $("engine").replaceChildren(...(live?.engines ?? []).filter(k => !learned || k === "local")
      .map(k => new Option(k === "apple" ? "Apple on-device" : learned ? "Table VLA" : "Local rules", k)));
  }
  const editable = !!domain && !active && !live.running && !frame.done && !live.error && !(learned && frame.tick);
  $("planner").hidden = !editable;
  $("requests").hidden = !editable || !!prepared || requesting;
  $("cancelPlan").hidden = !active;
  $("cancelPlan").disabled = pending || !connected;
  $("instructionLabel").textContent = replay ? "Recorded plan" : active ? "Active plan" :
    learned ? "Table VLA · experimental" : "Give an instruction";
  $("missionHint").textContent = replay ? "Replay only" :
    active ? (live.running ? "Executing" : "Paused") :
    !domain ? (frame.road ? "Load Fusion on the Mac mini to give driving instructions." :
      "Load a supervised warehouse or tabletop on the Mac mini.") :
    live.running ? "Pause to give an instruction." :
    frame.done || live.error || (learned && frame.tick) ? "Reset to give another instruction." :
    learned ? "One transfer from RGB and joints · 151 predicted targets" :
    $("engine").value === "apple" ? "On-device intent check · simulation only" :
    "Up to five steps · simulation only";
  const locked = pending || requesting || !connected;
  $("instruction").disabled = $("engine").disabled = locked;
  $("engine").hidden = learned;
  $("previewPlan").disabled = !editable || locked || !$("instruction").value.trim();
  $("previewPlan").hidden = !!prepared;
  $("runPlan").hidden = !prepared;
  $("runPlan").disabled = !editable || locked;
  const steps = prepared?.steps.map(s => s.label) || marked?.steps || [];
  const summary = marked ? [marked.engine,marked.status,marked.reason].join(" · ") : "";
  const message = planMessage || summary;
  if ($("planResult").textContent !== message) $("planResult").textContent = message;
  const signature = JSON.stringify([steps,!!prepared,marked?.index,marked?.status]);
  if ($("planSteps").dataset.signature !== signature) {
    $("planSteps").dataset.signature = signature;
    $("planSteps").replaceChildren(...steps.map((s,i) => {
      const li = document.createElement("li");
      li.textContent = (i+1) + ". " + s;
      if (!prepared && i === marked.index) li.setAttribute("aria-current","step");
      if (!prepared && (i < marked.index || marked.status === "complete")) li.className = "succeeded";
      return li;
    }));
  }
}
