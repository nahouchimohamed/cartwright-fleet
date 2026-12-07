// What the robot table says about a robot that is in trouble.

import { stuckReason } from "./events.js";

// The badge for a robot that has an order and is not getting anywhere, or null.
export function stuckNote(robot) {
  const stuck = robot.stuck;
  if (!stuck) return null;
  return {
    level: stuck.level,
    label: stuck.level === "critical" ? "stuck" : "slow",
    text: stuckReason({ ...stuck, node: robot.node }),
  };
}
