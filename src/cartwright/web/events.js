// How the live feed words what happened.

export function clockLabel(seconds) {
  if (seconds > 1e9) return new Date(seconds * 1000).toLocaleTimeString();
  return `${Math.round(seconds)} s`;
}

export function describe(event) {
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
    case "blockage_added": {
      const robot = event.source.startsWith("robot:") ? event.source.slice(6) : null;
      return `${event.node} closed ${robot ? `after ${robot} reported an obstacle` : "by an operator"}`;
    }
    case "blockage_expired":
      return event.removed ? `${event.node} reopened by an operator` : `${event.node} open again`;
    default:
      return event.kind.replaceAll("_", " ");
  }
}
