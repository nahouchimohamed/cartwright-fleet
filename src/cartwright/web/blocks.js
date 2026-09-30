// The closed nodes: who closed them, until when, and a way to close or open one.

import { call } from "./api.js";
import { clockLabel } from "./events.js";

const MINUTE_S = 60;

export function blockReason(block) {
  return block.source.startsWith("robot:")
    ? `${block.source.slice(6)} reported an obstacle`
    : "closed by an operator";
}

// An end time, not a countdown: the list is only rebuilt when a node is added or removed.
export function blockUntil(block) {
  return block.expires_s == null ? "until opened" : `until ${clockLabel(block.expires_s)}`;
}

function element(tag, className, text) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text !== undefined) node.textContent = text;
  return node;
}

export class BlockPanel {
  constructor({ list, form, node, minutes, status }) {
    this.list = list;
    this.node = node;
    this.minutes = minutes;
    this.status = status;
    this.shown = "";
    form.addEventListener("submit", (event) => {
      event.preventDefault();
      this.close();
    });
    this.render([]);
  }

  say(text) {
    this.status.textContent = text;
  }

  // Snapshots arrive every tick. Rebuilding the rows under the pointer can swallow a click, so
  // the list is left alone when nothing changed.
  render(blocks) {
    const signature = JSON.stringify(blocks);
    if (signature === this.shown) return;
    this.shown = signature;
    this.list.replaceChildren();
    for (const block of blocks) this.list.append(this.row(block));
    if (blocks.length === 0) this.list.append(element("li", "muted", "Nothing is closed."));
  }

  row(block) {
    const row = element("li");
    row.append(element("span", "node", block.node));
    row.append(element("span", "why", `${blockReason(block)}, ${blockUntil(block)}`));
    const button = element("button", "act-open", "Open");
    button.type = "button";
    button.addEventListener("click", () => this.open(block.node));
    row.append(button);
    return row;
  }

  async refresh() {
    try {
      this.render((await call("/v1/map/blocks")).items);
    } catch (error) {
      this.say(`The closed nodes could not be loaded: ${error.message}`);
    }
  }

  async close() {
    const node = this.node.value.trim();
    if (!node) return;
    const body = { node };
    const typed = this.minutes.value.trim();
    if (typed !== "") {
      const minutes = Number(typed);
      if (!(minutes > 0)) {
        this.say("Minutes must be more than zero. Leave it empty to keep the node closed.");
        return;
      }
      body.ttl_s = minutes * MINUTE_S;
    }
    try {
      await call("/v1/map/blocks", { method: "POST", body });
      this.node.value = "";
      this.minutes.value = "";
      this.say("");
    } catch (error) {
      this.say(`Could not close ${node}: ${error.message}`);
      return;
    }
    await this.refresh();
  }

  async open(node) {
    try {
      await call(`/v1/map/blocks/${encodeURIComponent(node)}`, { method: "DELETE" });
      this.say("");
    } catch (error) {
      this.say(`Could not open ${node}: ${error.message}`);
    }
    await this.refresh();
  }
}
