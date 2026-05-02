// The task table: what is open, what a picker has to confirm, and a way to cancel work.

import { call } from "./api.js";

const GROUPS = {
  open: ["IN_PROGRESS", "ASSIGNED", "QUEUED"],
  done: ["DONE"],
  failed: ["FAILED"],
  cancelled: ["CANCELLED"],
};
const TERMINAL = new Set(["DONE", "FAILED", "CANCELLED"]);
const TRIPS = new Set(["CHARGE", "PARK"]);
const RANK = { IN_PROGRESS: 0, ASSIGNED: 1, QUEUED: 2 };
const ROW_LIMIT = 40;
const REFRESH_DELAY_MS = 400;

export const TASK_EVENTS = new Set([
  "task_state_changed",
  "task_priority_changed",
  "pick_requested",
  "pick_confirmed",
]);

function element(tag, className, text) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text !== undefined) node.textContent = text;
  return node;
}

export function orderTasks(tasks) {
  const open = tasks.filter((task) => !TERMINAL.has(task.state));
  const finished = tasks.filter((task) => TERMINAL.has(task.state));
  open.sort(
    (a, b) =>
      RANK[a.state] - RANK[b.state] || b.priority - a.priority || a.id.localeCompare(b.id),
  );
  finished.sort((a, b) => (b.finished_at_s ?? 0) - (a.finished_at_s ?? 0));
  return [...open, ...finished];
}

export function progressLabel(task) {
  if (task.awaiting_pick) {
    const stop = task.awaiting_pick;
    return `waiting for ${stop.qty} × ${stop.sku} at ${stop.location}`;
  }
  if (task.failure_reason) return task.failure_reason;
  return `stop ${Math.min(task.stop_index + 1, task.stops.length)} of ${task.stops.length}`;
}

export class TaskTable {
  constructor({ body, filter, trips, status, note }) {
    this.body = body;
    this.filter = filter;
    this.trips = trips;
    this.status = status;
    this.note = note;
    this.timer = null;
    this.shown = "";
    this.busy = new Set();
    filter.addEventListener("change", () => this.refresh());
    trips.addEventListener("change", () => this.refresh());
  }

  say(text) {
    this.status.textContent = text;
  }

  // Several events usually arrive together, so one refresh serves them all.
  schedule() {
    if (this.timer) return;
    this.timer = setTimeout(() => {
      this.timer = null;
      this.refresh();
    }, REFRESH_DELAY_MS);
  }

  async refresh() {
    let tasks;
    try {
      const lists = await Promise.all(
        GROUPS[this.filter.value].map((state) => call(`/v1/tasks?state=${state}&limit=200`)),
      );
      tasks = lists.flatMap((list) => list.items);
    } catch (error) {
      this.say(`The tasks could not be loaded: ${error.message}`);
      return;
    }
    if (!this.trips.checked) tasks = tasks.filter((task) => !TRIPS.has(task.kind));
    const ordered = orderTasks(tasks);
    // Rebuilding the rows under the pointer can swallow a click, so leave them alone when
    // nothing changed.
    const signature = JSON.stringify(ordered);
    if (signature === this.shown) return;
    this.shown = signature;
    this.render(ordered);
  }

  render(tasks) {
    this.body.replaceChildren();
    for (const task of tasks.slice(0, ROW_LIMIT)) this.body.append(this.row(task));
    if (tasks.length === 0) {
      const row = element("tr");
      const cell = element("td", "muted", "No tasks.");
      cell.colSpan = 8;
      row.append(cell);
      this.body.append(row);
    }
    this.note.textContent =
      tasks.length > ROW_LIMIT ? `Showing ${ROW_LIMIT} of ${tasks.length} tasks.` : "";
  }

  row(task) {
    const row = element("tr");
    row.append(element("td", "", task.id));
    row.append(element("td", "", task.kind.toLowerCase().replace("_", " ")));
    row.append(element("td", `state state-${task.state.toLowerCase()}`, this.stateLabel(task)));
    row.append(element("td", "num", String(task.priority)));
    row.append(element("td", "", task.external_ref || "—"));
    row.append(element("td", "", task.robot || "—"));
    row.append(element("td", "", progressLabel(task)));
    const actions = element("td", "actions");
    if (task.awaiting_pick) actions.append(this.button(task, "confirm", "Confirm pick"));
    if (!TERMINAL.has(task.state)) actions.append(this.button(task, "cancel", "Cancel"));
    row.append(actions);
    return row;
  }

  stateLabel(task) {
    return task.state.toLowerCase().replace("_", " ");
  }

  button(task, verb, label) {
    const button = element("button", `act-${verb}`, label);
    button.type = "button";
    button.disabled = this.busy.has(`${verb}:${task.id}`);
    button.addEventListener("click", () => this.act(task, verb));
    return button;
  }

  async act(task, verb) {
    if (verb === "cancel" && !window.confirm(`Cancel task ${task.id}?`)) return;
    const key = `${verb}:${task.id}`;
    this.busy.add(key);
    try {
      await call(`/v1/tasks/${encodeURIComponent(task.id)}/${verb}`, { method: "POST" });
      this.say("");
    } catch (error) {
      this.say(`Could not ${verb} ${task.id}: ${error.message}`);
    } finally {
      this.busy.delete(key);
    }
    await this.refresh();
  }
}
