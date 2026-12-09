"use strict";

function syncLanguageLink() {
  const link = document.querySelector(".language-switch");
  const destination = new URL(link.href);
  destination.search = location.search;
  destination.hash = location.hash;
  const budget = document.querySelector("#budget-picker input:checked");
  if (budget) {
    if (budget.value === "40") destination.searchParams.set("budget", "40");
    else destination.searchParams.delete("budget");
  }
  link.href = destination.href;
}
window.addEventListener("hashchange", syncLanguageLink);
window.addEventListener("pageshow", syncLanguageLink);
