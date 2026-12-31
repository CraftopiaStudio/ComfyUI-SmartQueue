<p align="center">
  <img src="assets/banner.svg" alt="Smart Queue for ComfyUI" width="100%">
</p>

# Smart Queue

Pause your ComfyUI queue, or let your GPU do it for you. Smart Queue watches temperature, VRAM and job count, holds the queue when a limit is hit and picks up again where it left off.

> A [CraftopiaStudio](https://github.com/CraftopiaStudio) extension.

| Running, history as a list | Paused, history as a grid |
|---|---|
| ![Smart Queue sidebar panel while running, with the history as a list](docs/images/panel_list.png) | ![Smart Queue sidebar panel while paused, with the history as a thumbnail grid](docs/images/panel_grid.png) |

> **GPU support:** temperature- and VRAM-based autopilot need an NVIDIA GPU and driver, read via NVML. The manual pause button, the queue/history panel, drag-reorder, and the job-count autopilot rule all work on any GPU (or CPU-only). See [Compatibility & known limitations](#compatibility--known-limitations) for the full breakdown.

## ⏸️ Pause and resume

One click next to **Run**, or in the sidebar panel. Every job that has not started yet is held back and returns in the same order on resume, also after a ComfyUI restart. A job that is already running is never interrupted.

| Running, 7 jobs active | Paused, the waiting jobs are held |
|---|---|
| ![Toolbar while running: the pause button next to Run and a queue with 7 active jobs](docs/images/toolbar_running.png) | ![Toolbar while paused: the pause button highlighted blue, with a notice that 4 jobs are waiting](docs/images/toolbar_pause_button.png) |

Handy when you have 50 renders queued and need to try one other setting first: pause, run your test, resume.

## 🌡️ Autopilot

Three rules, each off until you turn it on:

- **Temperature**: pause above a limit, resume once the GPU has cooled down.
- **VRAM**: pause when another app takes the memory your job needs.
- **Job count**: take a break after a number of jobs in a row.

The panel shows the temperature and VRAM meters and tells you why the queue is paused.

## 📋 Queue and history

- **Drag** a waiting job to change what runs next, **double-click** to rename it.
- **Ctrl** or **Shift** to select several, **right-click** to cancel or requeue them.
- **List** or **Grid** history with a thumbnail size slider. Click a thumbnail to get its workflow back.
- **Clear** empties the list; your output files stay on disk.
- Job names come from the workflow itself, and you see how long is left for the whole queue.

## ❄️ Smart Cooldown & Pause node

Put it in your graph, typically before **Save**: wait a fixed time or until the GPU is cool, free VRAM, get a sound or popup, or stop until you press **▶ Continue**.

| Collapsed | Expanded |
|---|---|
| ![Smart Cooldown & Pause node, collapsed](docs/images/node_collapsed.png) | ![Smart Cooldown & Pause node, expanded](docs/images/node_expanded.png) |

<details>
<summary><b>All node inputs</b></summary>

It has two independent passthrough lanes, so one pause point can carry for example an image and its mask together.

| Input | Default | What it does |
|---|---|---|
| `fixed_delay_seconds` | 30 | Always-applied delay before continuing |
| `wait_for_temp` | on | Polls GPU temperature until it drops under `target_temp_c` (capped by `max_wait_seconds`) |
| `target_temp_c` | 65 | Target temperature for the wait above |
| `poll_interval_seconds` | 5 | How often to re-check the temperature |
| `max_wait_seconds` | 300 | Safety cap so a stuck GPU reading can't wait forever |
| `notify_popup` | off | ComfyUI popup when the node finishes waiting |
| `notify_sound` | off | Plays a short tone (Default / Chime / Alert, or a custom file you place in `web/sounds/custom/`) |
| `unload_models` | off | Drops model references from VRAM before waiting |
| `clear_cache` | off | Actually reclaims that VRAM back to the OS/driver (pairs with `unload_models`: this is the step that moves the needle in Task Manager or any GPU monitor) |
| `wait_for_click` | off | Blocks after the cooldown behind on-node **▶ Continue** / **✕ Cancel** buttons |
| `passthrough`, `passthrough_2` | none | Two independent pass-through sockets (any type) so the node can sit in-line without breaking your graph |

</details>

<details>
<summary><b>Example workflows</b></summary>

Two ready-to-load examples live in [`workflow-templates/`](workflow-templates/): drag either `.json` straight onto the ComfyUI canvas (or use **Workflows → Open**):

- **[`cooldown-between-renders.json`](workflow-templates/cooldown-between-renders.json)**: a standard txt2img graph with the Cooldown node between `VAE Decode` and `Save Image`, set to wait for the GPU to drop under 68°C before finishing. Good for long unattended batches.
- **[`manual-pause-wait-for-click.json`](workflow-templates/manual-pause-wait-for-click.json)**: the same graph with `wait_for_click` enabled instead, so every render stops and waits for you to hit **▶ Continue** on the node before it's considered done: useful for reviewing an output before it gets saved, or gating a batch step by step.

Both reference a placeholder checkpoint: swap the **Load Checkpoint** node for your own model after loading.

</details>

## 📦 Installation

**Via ComfyUI Manager** (recommended): search for `Smart Queue` and install.

**Manual**

```bash
cd ComfyUI/custom_nodes
git clone https://github.com/CraftopiaStudio/ComfyUI-SmartQueue.git
pip install nvidia-ml-py
```

Restart ComfyUI. The one dependency, `nvidia-ml-py`, is a binding onto the NVIDIA driver's own library, so nothing is downloaded at runtime. ComfyUI Manager installs it for you.

## More

<details>
<summary><b>Autopilot settings</b></summary>

Under **Settings → Smart Queue**, grouped into sections:

1. **Autopilot**: master on/off. Turning this off is a true node-only mode: the sidebar panel and toolbar pause button are removed entirely (not just hidden), and all background queue tracking stops. Only the Smart Cooldown & Pause node keeps working. Flip it back on here and everything returns within ~10 seconds, no restart needed.
2. **Temperature**: pause above N °C, resume below a lower threshold (hysteresis).
3. **VRAM**: pause when free VRAM drops under a threshold.
4. **Job count**: pause for a configurable cooldown break after N jobs have run back-to-back.
5. **History**: delete entries older than N days (default 30, 0 = never).
6. **Cooldown Node**: `AlwaysToastOnWait`, a fallback popup for a Cooldown node waiting somewhere off-screen.

Every individual rule defaults to **off**: installing this pack for the queue panel alone won't make your renders start pausing themselves without you opting in. The master Autopilot toggle stays on by default so the GPU readout works out of the box.

</details>

<details>
<summary><b>How it works</b></summary>

- Everything rides on ComfyUI's existing aiohttp server: no separate REST server, no hijacking of native routes. The queue-pause mechanism is a middleware registered additively on `POST /prompt`; it's a no-op with zero overhead when autopilot is turned off.
- State (queue, history, held items, manual pause) is kept in a local SQLite database (`smart_queue.sqlite3`), stored under ComfyUI's own `user/` directory (`folder_paths.get_system_user_directory("smart_queue")`) so it survives a restart, an extension update, or a git pull: with a one-time automatic migration from the pre-existing in-extension location if it finds one.
- GPU metrics come from NVML via `nvidia-ml-py`, an in-process ctypes binding onto the driver's own library: no subprocess, no GPU vendor lock-in beyond what NVML itself requires.

</details>

## Compatibility & known limitations

<details>
<summary><b>ComfyUI versions, GPUs, custom sounds and more</b></summary>

#### ComfyUI version

Built and tested against a current (2026) ComfyUI checkout. The autopilot and queue-hold logic read ComfyUI's in-memory `PromptQueue` directly (`get_current_queue_volatile()`, tuple-shaped queue/history entries) because ComfyUI has no stable public API for queue introspection: a future core refactor of that internal shape could break hold/reorder behavior.

Smart Queue checks this shape once at startup and logs a specific warning if it no longer matches, instead of failing silently: if autopilot or the sidebar panel stop reflecting the real queue after a ComfyUI update, check the ComfyUI console log for a `[Smart Queue]` warning first.

#### Nodes 2.0

The Smart Cooldown & Pause node works with both the classic renderer and Nodes 2.0.

#### GPU vendor and selection

NVIDIA-only (via NVML).

On a multi-GPU machine, Smart Queue asks torch which device ComfyUI itself is running on and matches it to the NVML device by UUID, so both agree on which card is "the" GPU without either side reading an environment variable; it falls back to the first NVML device whenever torch, CUDA, or the UUID match is unavailable.

AMD, Intel, and CPU-only installs have no NVML device to find: autopilot's temperature/VRAM rules disable themselves (fail-open) rather than erroring; job-count-based autopilot still works since it doesn't need GPU metrics.

#### A custom notification sound needs one manual step

Drop your audio file (wav, mp3, ogg, flac, m4a, aac, opus or webm) into the extension's `web/sounds/custom/` folder, press R in ComfyUI to refresh node definitions, then pick it from the node's `custom_sound_path` dropdown.

It has to live under `web/` because a page served over http:// is not allowed to load a `file://` subresource, so a raw path from elsewhere on disk can never play.

There is no Browse button, because a native file dialog needs an HTTP endpoint that spawns a system process, which security scanners flag. The built-in Default / Chime / Alert sounds need no setup.

#### The cooldown node blocks its branch of the graph while waiting

This covers the fixed delay, the temperature wait and the manual continue/cancel gate. That's the intended behavior for a gate node, but it means a workflow shouldn't rely on other work happening on that same branch concurrently while it waits.

</details>

<details>
<summary><b>Testing</b></summary>

269 unit tests cover the autopilot rule engine, persistence, queue-hold logic, routes, and the Smart Cooldown node's frozen widget/socket order, as pure functions with no GPU or running ComfyUI instance required:

```bash
pytest tests/ -q -p no:warnings
```

Pure frontend logic (duration and ETA formatting, the status text, and the API paths) has automated tests via Node's built-in test runner, no npm dependency required:

```bash
node --test tests_web/test_format_duration.js tests_web/test_api_paths.js
```

The rest of the frontend (the panel, drag-reorder, the node's widgets, notifications) is verified by hand against a running ComfyUI instance.

</details>

## Support

Smart Queue is free. If it saves you a night of rendering, you can buy me a coffee.

[![GitHub Sponsors](https://img.shields.io/badge/Sponsor-GitHub-EA4AAA?logo=githubsponsors&logoColor=white)](https://github.com/sponsors/CraftopiaStudio)
[![Ko-fi](https://img.shields.io/badge/Ko--fi-Buy%20a%20coffee-FF5E5B?logo=kofi&logoColor=white)](https://ko-fi.com/craftopiastudio)
[![PayPal](https://img.shields.io/badge/PayPal-Donate-0070BA?logo=paypal&logoColor=white)](https://paypal.me/craftopiastudios)

## License

See [LICENSE](LICENSE).
