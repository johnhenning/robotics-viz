# robotics-viz

Rerun recordings and robot telemetry visualization.

## Telemetry recording

`robotics_viz.recording` owns the `Recording` sink and `record` context manager.
Both remain available from `robotics_viz`. Rerun loads when the sink opens.
The geometry helpers live in `robotics_viz.uncertainty` and the browser server
lives in `robotics_viz.studio`.

Record poses, points, lines and scalars with the record context manager. Use seconds on the elapsed timeline and Z-up world coordinates. Inspect files with uv run rerun reports/scene.rrd. No display is needed to write or verify a file.

Extracted from johnhenning/slam-lab at 4ffd9d6 under its MIT license.

## Gaussian uncertainty overlays

Use separate entity names for the robot, map returns and tracks. Each call
replaces a whole batch at the current time. Supply means and covariances in
the same XY frame, in metres and square metres. Both overlays default to 95%
marginal probability. The position and yaw overlays do not encode their joint
correlations or measure calibration.

[View the example](examples/guide/uncertainty.py)

```sh
uv run --locked examples/guide/uncertainty.py
```

For each of N centers, pass a symmetric positive semidefinite 2×2 covariance.
The ellipse has squared Mahalanobis radius `-2 log(1 - level)` and 64 segments.
A rank-one covariance gives a central normal interval along its axis. Zero
covariance collapses to the mean. Relative to the largest entry magnitude of
each matrix, skew and negative eigenvalue magnitudes up to 1e-10 are tolerated
as roundoff and eigenvalues at most 1e-14 are treated as zero.

Heading takes yaw variance in radians squared. It draws the mean ray and the
central normal interval around the unwrapped yaw. Intervals spanning at least
one revolution show a full circle. Set `level` strictly between 0 and 1 and
`z` in metres. To avoid stale overlays after a dropout, send a shaped empty
batch or call `clear(name)` for that temporal entity. Children remain visible.

## Development

```sh
uv sync --locked
uv run --no-sync ruff check .
uv run --no-sync ruff format --check .
uv run --no-sync pyrefly check
uv run --no-sync pytest -q
uv build --wheel
```

With Chrome installed, run `uv run --locked --group browser pytest -q tests/test_browser.py`
to exercise live and recorded history navigation on loopback at desktop and phone widths.

Use NumPy 2 and Rerun SDK 0.33.1 with the matching locked CLI for recording
and verification. The pose transform and 0.1 m axes are logged together.


Import `robotics_viz` from Python 3.14. See [the executable examples](tests/test_baseline.py).
The [integration project](https://github.com/johnhenning/robotics-lab) coordinates
the stack. Keep the package usable without sibling checkouts. Research use only.

## Simulation Studio

`robotics_viz.studio.serve` accepts an episode factory and a private recording
directory. See [robotics-lab](https://github.com/johnhenning/robotics-lab) for
the MuJoCo integration. Run the loopback server on a trusted single-user host.
It listens on 127.0.0.1. Only use a trusted proxy that strips incoming identity
headers and supplies the authenticated Tailscale login. Set both `login` and
`origin` for that mode. The latter accepts an HTTPS URL including an optional
external path such as `https://lab.example/robolab`. Strip this prefix at the
proxy, preserve the Host header, and forward server-sent events without buffering.
All apps sharing that browser origin must be trusted.

Live controls affect one shared episode. Apply resets the scenario and seed.
Reset discards unsaved frames. Save run writes an immutable snapshot up to the
current tick, including the trajectory, scan samples, predictions and per-tick
compute. It does not pause the clock. Recordings are played, stepped, scrubbed
and downloaded independently in each browser. Reconnecting clients get the latest
state. The live trail shows frames observed since connecting. Use a recording
for a full trajectory. Saved files accumulate until removed by the operator.
Keep the library outside the web assets and use only trusted simulation logs.

The view is a schematic. The cart, pallet and agent are rendered at simulator
positions. The dashed path goes from the estimated pose to the current waypoint.
The outlined square marks the prior pallet position. Forecast dots represent
tracked objects at future horizons. Tick compute excludes network and drawing
time. Control requests are limited to the simulated episode.

### Self-driving scenes

Pass `driving=True, road_sensors=True` with a sensor-capable local **Mac mini**
worker to enable `city`, `highway`, `merge`, `crosswalk`, `braking` and `random`.
Choose the driver (`normal` or `cautious`), traffic (`standard` or `busy`) and
a seed. Random roads generates a repeatable layout and traffic for each seed.
With only `driving=True`, Studio retains the five ideal-state scenes for older workers.

The default `sensing` option is `fusion`. Perception shows the measured RGB
panorama and laser returns. Pick a track to inspect its uncertainty and
predicted positions 0.5, 1 and 2 seconds ahead. Toggle the truth layer for
comparison. The reference actors, light and clearance come from the simulator.
Use `camera-off` or `lidar-off` to test stopping with a missing stream.
The `oracle` baseline uses reference state and has no sensor estimates.

Each `road` snapshot confirms the configured mode, options, layout and C++
backend at 30 Hz, from tick 0 through goal, collision or tick 590. Pose,
tracks and paths use local map XY in metres. Scan coordinates use the car
frame (forward, left). Angles use radians and speed uses m/s, displayed
in km/h. The recorded 128×24 RGB preview and up to 120 laser points are
reduced for display. Replays retain each snapshot within the 20 MB file limit.

### Execution targets and sensor previews

Supply a trusted mapping of display names to factories via `targets` to
enable the multi-environment launcher. Each factory receives a scenario, seed
and validated options. Only server-configured targets can run code. A reset
constructs the new episode and checks its first frame before discarding the
old one. A lost worker requires a reset. Each recording includes its source
and settings. Warehouse is a custom navigation task. The additional articulated
body views use Gymnasium geometry and simulated inputs.

Set `body_controls=True` on `serve` only when the Mac mini target supports
both C++ and Python policies for Humanoid, Ant and Swimmer. The default
backend for these bodies is C++. The warehouse has its own method menu.
Every opted-in body frame must confirm the requested `backend` and policy
(`decision`). Control displays the cumulative return and signed forward
displacement when supplied. Ant and Swimmer also offer an experimental gait.
High effort may cause instability. Existing targets keep their previous
options when the feature is off.

With body controls enabled, set `heading_control=True` only if both local Ant
backends support the experimental `heading` policy. Studio then offers heading
feedback on the Mac mini. The policy uses torso orientation and angular velocity.
Start at 30% effort. Higher effort can increase lateral drift. The Control page
shows signed lateral displacement from the starting point when a live or
recorded frame supplies `lateral_m`. Older recordings omit that field.

Set `body_trials=True` alongside `body_controls=True` for a compatible Mac
mini worker. Select **Ant** or **Humanoid**, change the sliding friction
coefficient (0.4, 0.7, 1.0 or 1.3) or torso payload (0%, 2%, 5% or 10% of
unloaded mass) and choose **Load**. The defaults are 1.0 and no payload.
Humanoid also offers a single lateral impulse of −15 or +15 N·s at environment
step 40. Leave it off for an unperturbed comparison. On **Control**, compare
the requested **Y impulse** against **Applied Y** for the selected frame.
Only the frame containing the push shows a nonzero applied impulse. **Effort
RMS** summarizes actuator commands across all joints and steps up to the
cursor. These measurements are also available when replaying a recording.

To try Ant's experimental **Stride** feedback, set effort to 60% manually.
The policy uses heading and lateral motion to correct drift. Save a run, then
compare it with the original gait at the same seed, effort, friction and load.
The worker must report `friction`, `payload`, `payload_kg`, `control_rms`,
`impulse_y` and `applied_y` on each trial frame. Both impulse fields are zero
for Ant. Trial settings stay hidden on remote hosts and older installations.

With body trials enabled, set `locomotion=True` for a Mac mini worker supporting
the experimental **Sprint** gait. This unlocks an 80% effort setting for all
local Ant policies. Choose the same effort, surface, payload and seed when
comparing **Sprint** against **Stride**. Sprint can be slower on slick ground.
Switching to another body or host resets an 80% selection to the default 30%.

The optional `previews` directory contains trusted pairs of `<key>.json`
and `<key>.mp4`. Use lower-case letters, numbers and hyphens for keys. The
manifest contains key, title, sensors, count and fps. The server indexes them
at startup and supports HTTP byte ranges. Source datasets remain offline.
Playback is independent of the selected live machine.

## RoboLab inspectors

Open the root for mission control or choose a subsystem from the navigation.
Each inspector uses the current frame. Live charts cover received samples since
connection. Save a snapshot and open Recordings for every captured tick.
Benchmarks compares two prefixes by elapsed simulation time. The separate
dataset player keeps the simulation cursor while browsing paired sensor videos.

Use the matching robotics-lab worker for local warehouse experiments.
Apply noise, per-ray dropout, extra actuation delay, pallet position and
controller settings on reset. A paused edit applies to one simulation step.
The session is shared. Remote and body workers use baseline settings.
Missing observations in old logs appear as dashes. A* and Gaussian overlap
are diagnostic overlays. Server response includes scheduling delay and worker
round trip before serialization. Pauses, manual steps and resets are unscored.
The web clock resynchronizes after an overrun. Use robotics-runtime for
fixed-release benchmarks.

Pause or scrub a recording to pin the current frame in the URL fragment.
Reload the link with the same private access to reopen that frame on a
simulation inspector. Selecting Live clears the fragment. The dataset video
timeline is independent. A link does not grant access to the recording.

### Humanoid feedback policies

Pass installed actor names in `policies` when using the multi-target server.
The Humanoid-v5 launcher can offer TQC and PPO alongside the original
open-loop signals. Selecting Humanoid prefers TQC when installed. The server
requires the worker to report the requested policy and its tensor digest on
the initial frame. Switching to another environment clears the trained policy.
Use the Control page to inspect step count, return, forward displacement,
inference time and model revision. The viewer does not load weights itself.
See [the worker project](https://github.com/johnhenning/robotics-lab) for setup.

With `body_controls=True`, the Mac mini can additionally advertise
`tqc-ramp` alongside `tqc` in `policies`. Choose **TQC · Heading ramp** to
test a gradual rotation of the Humanoid observation over the first 200
environment steps. The experimental policy uses the same verified TQC
weights. Compare signed lateral displacement, forward travel and falls
against **TQC · Run** at the same seed. The original TQC remains the default.

With body trials enabled, advertise `tqc-soft`, `tqc-mirror` or `tqc-ballast` alongside
`tqc` to expose experimental variants. **TQC · Soft start** blends the
heading correction over 100 steps and reduces actions to 80% for the first
10 steps. **TQC · Payload compensation** estimates added torso mass from the
observation, adjusts inputs and scales actions. Compare against the original
TQC using identical conditions. All variants use the same verified weights.

**TQC · Mirror recovery** swaps the left and right sides of the policy when
measured lateral velocity drops below −0.85 m/s. With `locomotion=True`, add
`tqc-track` alongside `tqc` to offer **TQC · Recovery tracking**. It uses the
same recovery strategy and begins correcting estimated lateral drift at step
221. Compare both runs after a step-40 push. Check forward travel and whether
the robot finishes alongside the final lateral displacement.

The same locomotion setting enables 12.5% and 15% payloads for all local
Humanoid policies. Advertise `tqc-load` alongside `tqc` for experimental
**TQC · Load estimate**. It estimates centered ballast from position and
velocity during the first motion. Compare **Estimated payload** with
**Payload** in Control. The estimate appears when the worker reports a
finite `estimated_payload` fraction. Use this variant for loads around
12–15% of body mass. Use **TQC · Run** for the unloaded baseline.

### Registered depth playback

The dataset player can orbit and zoom an optical-frame point cloud synchronized
to the selected preview. Select Show 3D, then scrub or step the video. Precompute
the optional key.cloud directory beside the existing key.mp4 and key.json.
The server only serves numbered frames in an indexed sequence under the same
access controls. Each file starts with RDC1, a little-endian uint32 frame number
and two float64 capture timestamps in seconds (RGB then depth). Each following
point has three signed int16 camera coordinates in millimetres and three RGB
bytes. At most 4,800 points per frame. This is single-view geometry.

## Compare trajectory simplification

Run three headless CPU methods on the same simulated 30 Hz 3D trajectory.

```sh
uv run --locked robotics-viz methods
uv run --locked robotics-viz run --method adaptive --seed 41
uv run --locked robotics-viz compare --methods uniform arc-length adaptive --seed 41
uv run --locked robotics-viz benchmark --repeats 5
```

Pass `--config FILE` with JSON such as `{"samples":360,"vertices":32}`. Use
8–4096 samples and 2–256 vertices, up to the sample count. Each method keeps
both endpoints. Uniform selects by time, arc-length by distance, and adaptive
repeatedly splits the interval with the largest position error at a source time.

Each result pairs `details.geometry` (XYZ metres) with source frame
`details.indices`. Divide indices by `details.fps` for elapsed seconds.
Errors compare linear playback against all original samples at their timestamps.
Payload size measures compact JSON for those three fields. Elapsed time includes
path generation, simplification and scoring. No browser or GPU rendering is timed.

### Warehouse reasoning and safety

Enable `supervision=True` on `serve` or `Session` only with a Mac mini
warehouse worker that provides per-frame audits. The local default pairs
baseline reasoning with a supervised velocity filter. Select **Search agent**
to try bounded local decisions with mandatory supervision. Choose **Baseline**
and **Legacy** to compare the previous short-range check. Apply resets the
shared simulation. Remote workers, articulated bodies and older factories
retain their existing options.

On **Control**, compare the queued or manual request with the simulated
velocity applied over the interval ending at this frame. The next controller
request may differ because of delay or an intervention. On **Reasoning**,
inspect the decision history, policy, tools and expandable tool results.
Save and scrub a recording to inspect both views at one point in time.
Older recordings without an audit retain their original telemetry and show
the missing audit explicitly. Simulation checks provide no hardware guarantee.

For imported offline model runs, **Reasoning** and **Control** show the
recorded provider, model, status, cumulative call count and limit, and
input and output tokens through the selected frame. Check the reason and
tool results to distinguish a model decision from a fallback. Scrubbing
reads the recorded values locally. Studio has no live model selection and
does not contact providers. Older Apple recordings retain their on-device
label without inferred token counts.

### Select methods by subsystem

Open **Compare** on a subsystem page to run a separate local CPU benchmark.
Choose methods and a seed, then run and export the comparison. Studio remembers
valid selections and seeds per package in this browser when storage is enabled.
Results stay in memory for this page session. The **Benchmarks** page also
offers the full installed catalog. A benchmark uses its own synthetic inputs.
It never changes the live episode, processes the open dataset or invokes an
offline model.

For the shared Mac mini warehouse, edit live methods on the matching pages.
Choose **Apply and reset** to start a new paused episode with all pending
settings. Save first. Active settings come from the server. Each recording
retains its own choices and current telemetry.

| Page | Live warehouse setting | Independent benchmark |
| --- | --- | --- |
| SLAM | Wall registration | Synthetic inertial localization |
| Perception | Segmentation | Object separation |
| Prediction | Forecast | Trajectory error |
| Belief | Pose update | Causal filter and offline smoother |
| Planning | Detour strategy and crossing response | Geometric search |
| Control | Controller and safety | Tracking and braking |
| Reasoning | Baseline or search agent and safety | Recovery policies |
| Simulation | Existing environment and scenario controls | Corridor policies |
| Runtime | — | Scheduling and sensor synchronization |
| Compute | Existing execution host selector | Queue policies and job scheduling |
| Datasets | — | Timed 3D path simplification |

Supply `warehouse_methods` and `supervision=True` to `serve` to enable the five
new live options. The worker maps each field (`estimation`, `perception`,
`prediction`, `belief`, `planning`) to an ordered list of identifiers. The
first entry is the default. Studio advertises this catalog in state and
accepts selected names as flat reset options on the local warehouse only.
Every applicable frame must return `warehouse_methods` with those same selected
values. An unconfirmed reset leaves the previous session active. A mismatch
on a later step pauses the simulation with an error.

Recorded model decisions can include hold and replan probabilities and a
confidence score. These are displayed only on policy selection frames with
reported scores. They are model outputs without an independent calibration
guarantee. No network model is available as a live choice.

On compatible local workers, the Simulation page selects the warehouse
implementation for the next run. The worker advertises `backend` with
`cpp` first and `python` as the reference. The Belief page shows the
observed fixes, normalized innovations, planner margin and localization
gate. Recordings without this evidence keep the original uncertainty view.
