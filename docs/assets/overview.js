"use strict";

const budgetPicker = document.getElementById("budget-picker");
const budgetFields = Array.from(document.querySelectorAll("#results [data-original]"), element => ({
  element, retest: element.textContent
}));
if (new URLSearchParams(location.search).get("budget") === "40") {
  budgetPicker.querySelector('[value="40"]').checked = true;
}
function showBudget() {
  const original = budgetPicker.querySelector("input:checked").value === "40";
  for (const {element, retest} of budgetFields) {
    element.textContent = original ? element.dataset.original : retest;
  }
  syncLanguageLink();
}
budgetPicker.addEventListener("change", showBudget);
window.addEventListener("pageshow", showBudget);
showBudget();
budgetPicker.hidden = false;

for (const app of document.querySelectorAll("[data-app]")) {
  app.prepend(appMark(app.dataset.app));
}

const directory = document.getElementById("case-directory");
for (const [id, info] of Object.entries(examples)) {
  const link = document.createElement("a");
  link.href = "replay.html#" + id + "/0";
  const apps = document.createElement("small"), title = document.createElement("h4"), cue = document.createElement("p");
  for (const app of info.apps) apps.append(appMark(app));
  apps.append(info.apps.join(" × "));
  title.textContent = info.name;
  cue.textContent = info.cue;
  link.append(apps, title, cue);
  directory.append(link);
}

const chapters = Array.from(document.querySelectorAll(".contents a"), link => ({
  link, section: document.getElementById(link.hash.slice(1))
}));

function markChapter() {
  const nearEnd = window.innerHeight + window.scrollY >= document.documentElement.scrollHeight - 2;
  let current = chapters[0];
  for (const chapter of chapters) {
    if (nearEnd || chapter.section.getBoundingClientRect().top <= Math.min(120, window.innerHeight / 5)) {
      current = chapter;
    }
  }
  for (const chapter of chapters) {
    if (chapter === current) chapter.link.setAttribute("aria-current", "location");
    else chapter.link.removeAttribute("aria-current");
  }
}

function followFragment() {
  if (location.hash === "#more-cases") {
    document.getElementById("showcases").scrollIntoView();
  }
  markChapter();
}
window.addEventListener("hashchange", followFragment);
window.addEventListener("scroll", markChapter, {passive: true});
window.addEventListener("resize", markChapter);
followFragment();
