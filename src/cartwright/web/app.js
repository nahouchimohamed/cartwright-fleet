// The live dashboard: the map, the robots, the task counts and the event feed.

import { ApiError, apiKey, call, eventsUrl, setApiKey } from "./api.js";
import { MapView, batteryColor } from "./map.js";
import { TASK_EVENTS, TaskTable } from "./tasks.js";

const MAX_EVENTS = 60;
const TASK_STATES = ["QUEUED", "ASSIGNED", "IN_PROGRESS", "DONE", "FAILED", "CANCELLED"];

const $ = (id) => document.getElementById(id);
const view = new MapView($("map"));
const state = { robots: [], tasks: {}, tick: 0, selected: null };
const taskTable = new TaskTable({
  body: $("tasks"),
  filter: $("task-filter"),
  trips: $("task-trips"),
  status: $("task-status"),
  note: $("task-note"),
});
let socket = null;
let retryMs = 1000;
let retryTimer = null;

function element(tag, className, text) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text !== undefined) node.textContent = text;
  return node;
}

function setLink(text, kind) {
  const link = $("link");
  link.textContent = text;
  link.className = `pill pill-${kind}`;
}

function notice(text) {
  const box = $("notice");
  box.hidden = !text;
  box.textContent = text || "";
}

function clockLabel(seconds) {
  if (seconds > 1e9) return new Date(seconds * 1000).toLocaleTimeString();
  return `${Math.round(seconds)} s`;
}

// -- map --------------------------------------------------------------------------------------

async function loadMap() {
  try {
    const map = await call("/v1/map");
    view.setMap(map);
    $("map-name").textContent = `${map.name} · ${map.width}×${map.height}`;
    notice("");
  } catch (error) {
    if (error instanceof ApiError && (error.status === 401 || error.status === 403)) {
      notice("The API key is missing or not accepted. Use the API key button.");
    } else {
      notice(`The map could not be loaded: ${error.message}`);
    }
  }
}

// -- robots and tasks -------------------------------------------------------------------------

function renderRobots() {
  const body = $("robots");
  body.replaceChildren();
  const robots = [...state.robots].sort((a, b) => a.serial.localeCompare(b.serial));
  for (const robot of robots) {
    const row = element("tr", robot.serial === state.selected ? "selected" : "");
    row.dataset.serial = robot.serial;
    row.append(element("td", "", robot.serial));
    row.append(element("td", `status status-${robot.status}`, robot.status));
    const level = robot.battery == null ? null : Math.round(robot.battery * 100);
    const cell = element("td");
    if (level !== null) {
      const bar = element("span", "battery");
      const fill = element("i");
      fill.style.width = `${level}%`;
      fill.style.background = batteryColor(robot.battery);
      bar.append(fill);
      cell.append(bar, `${level}%`);
    } else {
      cell.textContent = "—";
    }
    row.append(cell);
    row.append(element("td", "", robot.task_id || "—"));
    row.addEventListener("click", () => select(robot.serial));
    body.append(row);
  }
}

function renderCounts() {
  const box = $("task-counts");
  box.replaceChildren();
  for (const name of TASK_STATES) {
    const item = element("div", "count");
    item.append(element("b", "", String(state.tasks[name] ?? 0)));
    item.append(element("span", "", name.toLowerCase().replace("_", " ")));
    box.append(item);
  }
}

function select(serial) {
  state.selected = state.selected === serial ? null : serial;
  view.select(state.selected);
  renderRobots();
}

view.onSelect = (serial) => {
  if (serial) select(serial);
};

// -- events -----------------------------------------------------------------------------------

function describe(event) {
  switch (event.kind) {
    case "task_state_changed": {
      const where = event.robot ? ` on ${event.robot}` : "";
      return `${event.task_id} ${event.old.toLowerCase()} → ${event.new.toLowerCase()}${where}`;
    }
    case "task_priority_changed":
      return `${event.task_id} priority ${event.old} → ${event.new}`;
    case "robot_state_changed":
      return `${event.serial} ${event.old} → ${event.new}`;
    case "pick_requested":
      return `${event.robot} waits for ${event.qty} × ${event.sku} at ${event.location}`;
    case "pick_confirmed":
      return `${event.robot} pick confirmed at ${event.location}`;
    case "deadlock_detected":
      return `deadlock between ${event.robots.join(", ")}`;
    case "deadlock_resolved":
      return `${event.victim} stepped aside to ${event.bay} for ${event.partner}`;
    case "deadlock_unresolved":
      return `deadlock not resolved: ${event.robots.join(", ")}`;
    default:
      return event.kind.replaceAll("_", " ");
  }
}

function addEvent(event) {
  const item = element("li", event.kind === "deadlock_unresolved" ? "warn" : "");
  item.append(element("span", "at", clockLabel(event.at_s)), describe(event));
  const list = $("events");
  list.prepend(item);
  while (list.children.length > MAX_EVENTS) list.lastElementChild.remove();
}

// -- live feed --------------------------------------------------------------------------------

function handle(message) {
  if (message.type === "snapshot") {
    state.robots = message.robots;
    state.tasks = message.tasks;
    state.tick = message.tick;
    $("clock").textContent = `tick ${message.tick}`;
    view.setRobots(state.robots);
    renderRobots();
    renderCounts();
  } else if (message.type === "event") {
    addEvent(message.event);
    if (TASK_EVENTS.has(message.event.kind)) taskTable.schedule();
  }
}

function connect() {
  clearTimeout(retryTimer);
  setLink("connecting", "off");
  socket = new WebSocket(eventsUrl());
  socket.onopen = () => {
    retryMs = 1000;
    setLink("live", "on");
    taskTable.refresh();
  };
  socket.onmessage = (message) => {
    try {
      handle(JSON.parse(message.data));
    } catch (error) {
      console.error("bad message from the server", error);
    }
  };
  socket.onclose = (closed) => {
    const refused = closed.code === 1008;
    setLink(refused ? "key needed" : "offline", refused ? "bad" : "off");
    retryTimer = setTimeout(connect, retryMs);
    retryMs = Math.min(retryMs * 2, 10000);
  };
}

// -- API key ----------------------------------------------------------------------------------

$("key-button").addEventListener("click", () => {
  $("key-input").value = apiKey();
  $("key-dialog").showModal();
});

$("key-dialog").addEventListener("close", () => {
  if ($("key-dialog").returnValue !== "save") return;
  setApiKey($("key-input").value.trim());
  loadMap();
  taskTable.refresh();
  if (socket) {
    socket.onclose = null;
    socket.close();
  }
  retryMs = 1000;
  connect();
});

renderCounts();
loadMap();
connect();
setInterval(() => {
  if (!document.hidden) taskTable.refresh();
}, 5000);
