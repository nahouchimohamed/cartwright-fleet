// How the live feed words what happened.

export function clockLabel(seconds) {
  if (seconds > 1e9) return new Date(seconds * 1000).toLocaleTimeString();
  return `${Math.round(seconds)} s`;
}

// Why a robot is stuck, from a robot_stuck event or the stuck part of a robot.
export function stuckReason(info) {
  const detail = info.detail ? ` (${info.detail})` : "";
  switch (info.reason) {
    case "offline":
      return `not reporting${info.node ? `, last seen at ${info.node}` : ""}`;
    case "error":
      return `reports an error${detail}`;
    case "obstacle":
      return `something is in its way${detail}`;
    case "closed_node":
      return `${info.detail} ahead is closed`;
    case "blocked":
      return `waiting for ${info.detail}`;
    default:
      return info.stuck_s == null ? "no progress" : `no progress for ${Math.round(info.stuck_s)} s`;
  }
}

// "45 s", "12 min" or "3 h".
export function span(seconds) {
  if (seconds < 120) return `${Math.round(seconds)} s`;
  if (seconds < 7200) return `${Math.round(seconds / 60)} min`;
  return `${Math.round(seconds / 3600)} h`;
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
    case "robot_stuck":
      return `${event.serial} is stuck (${event.level}) on ${event.task_id}: ${stuckReason(event)}`;
    case "robot_recovered":
      return `${event.serial} is moving again after ${Math.round(event.stuck_s)} s`;
    case "robot_quarantined":
      return event.reason === "operator"
        ? `${event.serial} taken out of service by an operator`
        : `${event.serial} taken out of service after ${event.faults} fatal errors`;
    case "robot_released":
      return `${event.serial} back in service after ${span(event.quarantined_s)}`;
    default:
      return event.kind.replaceAll("_", " ");
  }
}
