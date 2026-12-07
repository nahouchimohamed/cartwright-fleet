// Draws the warehouse and the robots on a canvas.

const STATION_COLORS = {
  charger: "#2e9e5b",
  standby: "#8a8f98",
  dock: "#c97a1a",
  pick_bay: "#3b6fd4",
};
const STATION_LETTERS = { charger: "C", standby: "S", dock: "D", pick_bay: "P" };
export const STATUS_COLORS = {
  idle: "#7b8aa0",
  working: "#3b6fd4",
  charging: "#2e9e5b",
  error: "#d94f4f",
  quarantined: "#8a5cd0",
  offline: "#555b66",
};
const DIRECTIONS = { E: [1, 0], S: [0, 1], W: [-1, 0], N: [0, -1] };
const NODE = /^x(\d+)y(\d+)$/;
const SHELF = "#";

export function parseNode(id) {
  const match = NODE.exec(id || "");
  return match ? [Number(match[1]), Number(match[2])] : null;
}

export function batteryColor(level) {
  if (level < 0.25) return "#d94f4f";
  if (level < 0.5) return "#c97a1a";
  return "#2e9e5b";
}

export class MapView {
  constructor(canvas) {
    this.canvas = canvas;
    this.ctx = canvas.getContext("2d");
    this.map = null;
    this.robots = [];
    this.blocks = [];
    this.selected = null;
    this.cell = 24;
    this.onSelect = null;
    new ResizeObserver(() => this.draw()).observe(canvas.parentElement);
    canvas.addEventListener("click", (event) => this.click(event));
  }

  setMap(map) {
    this.map = map;
    this.draw();
  }

  setRobots(robots) {
    this.robots = robots;
    this.draw();
  }

  setBlocks(blocks) {
    this.blocks = blocks;
    this.draw();
  }

  select(serial) {
    this.selected = serial;
    this.draw();
  }

  fit() {
    const { width, height } = this.map;
    const panel = this.canvas.parentElement;
    const room = panel.clientWidth - 24;
    this.cell = Math.max(8, Math.floor(room / width));
    const ratio = window.devicePixelRatio || 1;
    this.canvas.style.width = `${this.cell * width}px`;
    this.canvas.style.height = `${this.cell * height}px`;
    this.canvas.width = Math.round(this.cell * width * ratio);
    this.canvas.height = Math.round(this.cell * height * ratio);
    this.ctx.setTransform(ratio, 0, 0, ratio, 0, 0);
  }

  draw() {
    if (!this.map) return;
    this.fit();
    const { ctx, cell, map } = this;
    ctx.fillStyle = "#f4f5f7";
    ctx.fillRect(0, 0, map.width * cell, map.height * cell);
    this.drawShelves();
    this.drawBlocked();
    this.drawOneWay();
    this.drawStations();
    this.drawClosed();
    this.drawRobots();
  }

  drawShelves() {
    const { ctx, cell, map } = this;
    ctx.fillStyle = "#9aa1ad";
    map.grid.forEach((row, y) => {
      for (let x = 0; x < row.length; x += 1) {
        if (row[x] === SHELF) ctx.fillRect(x * cell + 1, y * cell + 1, cell - 2, cell - 2);
      }
    });
  }

  drawBlocked() {
    const { ctx, cell, map } = this;
    ctx.fillStyle = "rgba(217, 79, 79, 0.35)";
    for (const node of map.blocked) {
      const at = parseNode(node);
      if (at) ctx.fillRect(at[0] * cell, at[1] * cell, cell, cell);
    }
  }

  drawOneWay() {
    const { ctx, cell, map } = this;
    ctx.fillStyle = "#98a2b3";
    for (const rule of map.one_way) {
      const [x0, y0, x1, y1] = rule.rect;
      const [dx, dy] = DIRECTIONS[rule.direction];
      for (let y = y0; y <= y1; y += 1) {
        for (let x = x0; x <= x1; x += 1) {
          if (map.grid[y][x] === SHELF) continue;
          this.arrow((x + 0.5) * cell, (y + 0.5) * cell, dx, dy);
        }
      }
    }
  }

  arrow(cx, cy, dx, dy) {
    const { ctx, cell } = this;
    const size = cell * 0.16;
    ctx.beginPath();
    ctx.moveTo(cx + dx * size, cy + dy * size);
    ctx.lineTo(cx - dx * size - dy * size, cy - dy * size + dx * size);
    ctx.lineTo(cx - dx * size + dy * size, cy - dy * size - dx * size);
    ctx.closePath();
    ctx.fill();
  }

  drawStations() {
    const { ctx, cell, map } = this;
    ctx.textAlign = "center";
    ctx.textBaseline = "middle";
    ctx.font = `bold ${Math.round(cell * 0.4)}px system-ui, sans-serif`;
    for (const station of map.stations) {
      const at = parseNode(station.node);
      if (!at) continue;
      ctx.fillStyle = STATION_COLORS[station.kind] || "#8a8f98";
      const pad = cell * 0.12;
      ctx.fillRect(at[0] * cell + pad, at[1] * cell + pad, cell - 2 * pad, cell - 2 * pad);
      ctx.fillStyle = "#ffffff";
      ctx.fillText(
        STATION_LETTERS[station.kind] || "?",
        (at[0] + 0.5) * cell,
        (at[1] + 0.55) * cell,
      );
    }
  }

  // Nodes an operator closed, or that a robot reported an obstacle on. The map's own blocked
  // cells are drawn red; these are amber and crossed.
  drawClosed() {
    const { ctx, cell } = this;
    ctx.save();
    ctx.fillStyle = "rgba(201, 122, 26, 0.25)";
    ctx.strokeStyle = "#c97a1a";
    ctx.lineWidth = 2;
    for (const block of this.blocks) {
      const at = parseNode(block.node);
      if (!at) continue;
      const left = at[0] * cell;
      const top = at[1] * cell;
      const pad = cell * 0.2;
      ctx.fillRect(left, top, cell, cell);
      ctx.beginPath();
      ctx.moveTo(left + pad, top + pad);
      ctx.lineTo(left + cell - pad, top + cell - pad);
      ctx.moveTo(left + cell - pad, top + pad);
      ctx.lineTo(left + pad, top + cell - pad);
      ctx.stroke();
    }
    ctx.restore();
  }

  drawRobots() {
    const { ctx, cell } = this;
    ctx.textAlign = "center";
    ctx.textBaseline = "middle";
    ctx.font = `bold ${Math.round(cell * 0.36)}px system-ui, sans-serif`;
    for (const robot of this.robots) {
      const at = parseNode(robot.node);
      if (!at) continue;
      const cx = (at[0] + 0.5) * cell;
      const cy = (at[1] + 0.5) * cell;
      const radius = cell * 0.34;
      ctx.globalAlpha = robot.online ? 1 : 0.5;
      if (robot.battery != null) {
        ctx.strokeStyle = batteryColor(robot.battery);
        ctx.lineWidth = 2;
        ctx.beginPath();
        ctx.arc(cx, cy, radius + 3, -Math.PI / 2, -Math.PI / 2 + 2 * Math.PI * robot.battery);
        ctx.stroke();
      }
      ctx.fillStyle = STATUS_COLORS[robot.status] || STATUS_COLORS.idle;
      ctx.beginPath();
      ctx.arc(cx, cy, radius, 0, 2 * Math.PI);
      ctx.fill();
      ctx.lineWidth = robot.serial === this.selected ? 3 : 1.5;
      ctx.strokeStyle = robot.serial === this.selected ? "#1d2430" : "#ffffff";
      ctx.stroke();
      ctx.fillStyle = "#ffffff";
      ctx.fillText(robot.serial.slice(-2), cx, cy + 0.5);
      ctx.globalAlpha = 1;
    }
  }

  click(event) {
    if (!this.map || !this.onSelect) return;
    const box = this.canvas.getBoundingClientRect();
    const x = (event.clientX - box.left) / this.cell;
    const y = (event.clientY - box.top) / this.cell;
    let best = null;
    let bestDistance = 0.6;
    for (const robot of this.robots) {
      const at = parseNode(robot.node);
      if (!at) continue;
      const distance = Math.hypot(at[0] + 0.5 - x, at[1] + 0.5 - y);
      if (distance < bestDistance) {
        best = robot.serial;
        bestDistance = distance;
      }
    }
    this.onSelect(best);
  }
}
