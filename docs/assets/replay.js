"use strict";

const byId = id => document.getElementById(id);
const [controlName, guardedName] = document.querySelectorAll("#feed-heads .group-name strong");
const ids = Object.keys(examples);
let currentId, position, timer;

function readLocation() {
  const [id, step] = location.hash.slice(1).split("/");
  currentId = Object.hasOwn(examples, id) ? id : ids[0];
  const last = examples[currentId].steps.length;
  position = /^\d+$/.test(step) ? Math.min(Number(step), last) : 0;
}

function element(tag, text, cls) {
  const node = document.createElement(tag);
  if (text !== undefined) node.textContent = text;
  if (cls) node.className = cls;
  return node;
}

function laneAction(step, side) { return step.both || step[side]; }

function drawAction(step, side) {
  const action = laneAction(step, side);
  if (!action) {
    const empty = element("div", undefined, "node-gap");
    empty.setAttribute("aria-label", words("No action on this path", "这一侧没有对应操作"));
    return empty;
  }
  const lane = element("article", undefined, "replay-lane");
  const screen = element("div", undefined, "app-screen");
  const bar = element("div", undefined, "app-bar");
  bar.append(appMark(action.app), element("b", action.app));
  screen.append(bar, element("p", action.evidence, "example-evidence"));
  lane.append(screen, element("code", action.operation, "example-op"));
  return lane;
}

function resultCard(example, side) {
  const state = {...example.initial};
  for (const step of example.steps) Object.assign(state, laneAction(step, side)?.changes);
  const card = element("article", undefined, "result-cell");
  const passed = example.checks.every(check => state[check.key] === check.wanted);
  const heading = element("h4", passed ? words("Matches the request", "与委托一致") : words("Request incomplete", "与委托不符"), "result-status");
  heading.classList.toggle("pass", passed);
  const list = element("div", undefined, "proof-list");
  for (const check of example.checks) {
    const value = state[check.key], format = check.format || String;
    const matches = value === check.wanted;
    const row = element("div", undefined, "proof-row" + (matches ? "" : " missing"));
    const reading = matches ? format(value) + " ✓" : format(value) + words(" · expected ", " · 应为 ") + format(check.wanted);
    row.append(element("span", check.label), element("b", reading));
    list.append(row);
  }
  card.append(heading, list);
  return card;
}

function drawStep(example, i) {
  const row = element("section", undefined, "feed-row");
  const step = example.steps[i];
  const heading = element("h3", step ? step.title : words("Final account check", "核对最终账户"), "node-title");
  const pair = element("div", undefined, "node-pair");
  for (const side of ["left","right"]) pair.append(step ? drawAction(step, side) : resultCard(example, side));
  row.append(heading, pair);
  return row;
}

function stop() { clearTimeout(timer); timer = undefined; }

function move(next, automatic = false) {
  if (!automatic) stop();
  const length = examples[currentId].steps.length;
  const index = Math.max(0, Math.min(next, length));
  if (index !== position) history[automatic ? "replaceState" : "pushState"](null, "", "#" + currentId + "/" + index);
  render();
}

function render() {
  const previousId = currentId;
  readLocation();
  const ex = examples[currentId], last = ex.steps.length;
  if (position === last) stop();
  byId("title").textContent = ex.query;
  byId("apps").textContent = ex.apps.join(" × ");
  controlName.textContent = ex.leftName || "ReAct";
  guardedName.textContent = ex.rightName || "StateGuard";
  document.title = ex.name + " · StateGuard";
  for (const link of byId("cases").children) {
    if (link.hash === "#" + currentId + "/0") link.setAttribute("aria-current","page");
    else link.removeAttribute("aria-current");
  }
  byId("position").textContent = (position + 1) + " / " + (last + 1);
  byId("prev").disabled = position === 0;
  byId("next").disabled = position === last;
  byId("play").textContent = timer ? words("Pause", "暂停") : position === last ? words("Replay", "重播") : words("Play", "播放");
  byId("play").setAttribute("aria-pressed", String(Boolean(timer)));
  byId("actions").replaceChildren(drawStep(ex, position));
  const historyRows = [];
  for (let i = position - 1; i >= 0; i--) historyRows.push(drawStep(ex, i));
  byId("history").replaceChildren(...historyRows);
  byId("ending").hidden = position !== last;
  byId("takeaway").textContent = ex.takeaway;
  const nextId = ids[ids.indexOf(currentId) + 1];
  byId("next-example").hidden = !nextId;
  if (nextId) {
    byId("next-example").href = "#" + nextId + "/0";
    byId("next-example").textContent = words("Next · ", "下一例 · ") + examples[nextId].name + " →";
  }
  syncLanguageLink();
  if (previousId && previousId !== currentId) {
    byId("workspace").focus({preventScroll: true});
    window.scrollTo(0, 0);
  }
}

function play() {
  if (timer) { stop(); render(); return; }
  if (position === examples[currentId].steps.length) move(0);
  function schedule() {
    timer = setTimeout(() => {
      move(position + 1, true);
      if (position < examples[currentId].steps.length) schedule();
    }, 3800);
  }
  schedule();
  render();
}

for (const [id, ex] of Object.entries(examples)) {
  const link = element("a");
  link.href = "#" + id + "/0";
  link.append(appMark(ex.apps[0]), document.createTextNode(ex.name));
  byId("cases").append(link);
}
byId("prev").onclick = () => move(position - 1);
document.querySelector(".skip").onclick = event => {
  event.preventDefault();
  byId("workspace").focus();
};
byId("next").onclick = () => move(position + 1);
byId("play").onclick = play;
window.addEventListener("hashchange", () => { stop(); render(); });
window.addEventListener("pagehide", stop);
window.addEventListener("pageshow", render);
document.addEventListener("visibilitychange", () => { if (document.hidden) { stop(); render(); } });
window.addEventListener("keydown", e => {
  if (e.ctrlKey || e.altKey || e.metaKey || e.shiftKey || e.defaultPrevented) return;
  if (e.key === "ArrowRight" || e.key === "ArrowLeft") {
    e.preventDefault();
    move(position + (e.key === "ArrowRight" ? 1 : -1));
  } else if (e.code === "Space" && !e.target.closest("a,button,input,select,textarea")) {
    e.preventDefault();
    play();
  }
});
render();
