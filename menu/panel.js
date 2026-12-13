"use strict";
const $ = (id) => document.getElementById(id);
const NAMES = {
  ghost: "Lose internet", alert: "Service down", stranger: "New device", vpn: "VPN visitor",
  shield: "Shield up", shielddown: "Shield down", newip: "New address", report: "Daily report",
  party: "New record", santa: "Santa hat", halloween: "Halloween", newyear: "New Year",
  birthday: "Birthday", egg: "Egg", night: "Night mode", boot: "Wake up",
  update: "Update", fresh: "New firmware"
};
let loaded = null;
let toastTimer;

function toast(text, bad) {
  const box = $("toast");
  box.textContent = text;
  box.className = bad ? "bad" : "";
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => { box.textContent = ""; }, bad ? 7000 : 3500);
}

function blocked(text) {
  $("menu").hidden = true;
  $("blocked").hidden = false;
  $("blocked").textContent = text;
}

async function api(route, body) {
  const options = { credentials: "same-origin", cache: "no-store" };
  if (body) {
    options.method = "POST";
    options.headers = { "Content-Type": "application/json", "X-Gubbins": "1" };
    options.body = JSON.stringify(body);
  }
  let reply;
  try {
    reply = await fetch("api/" + route, options);
  } catch (e) {
    throw new Error("Can't reach the gateway.");
  }
  const data = await reply.json().catch(() => ({}));
  if (reply.status === 401) blocked("Sign in to UniFi, then reload this page.");
  if (reply.status === 403 && !body) blocked(data.error);
  if (!reply.ok) throw new Error(data.error || "The menu service isn't answering (" + reply.status + ").");
  return data;
}

async function send(route, body) {
  try {
    toast((await api(route, body)).message);
    return true;
  } catch (e) {
    toast(e.message, true);
    return false;
  }
}

function element(tag, props, ...children) {
  const el = Object.assign(document.createElement(tag), props);
  el.append(...children);
  return el;
}

function showState(data) {
  $("state").textContent = data.running ? "He's on the screen"
    : data.starting ? "He's waking up. About a minute." : "He's off. Normal screen.";
  $("state").className = data.running ? "state on" : "state";
  $("start").hidden = data.running || data.starting;
  $("restart").hidden = !data.running;
  $("stop").hidden = !(data.running || data.starting);
  $("problem").hidden = !data.problem;
  $("problem").textContent = data.problem || "";
}

function showSkins(data) {
  $("skins").replaceChildren(...data.skins.map((name) => {
    const button = element("button", { type: "button" },
      element("img", { src: "api/skin.png?name=" + encodeURIComponent(name), alt: "" }), name);
    button.setAttribute("aria-pressed", String(name === data.skin));
    button.onclick = async () => {
      if (!(await send("skin", { name }))) return;
      for (const other of $("skins").children) other.setAttribute("aria-pressed", String(other === button));
    };
    return button;
  }));
}

function showTests(data) {
  $("tests").replaceChildren(...data.tests.map((name) => element("button", {
    type: "button", textContent: NAMES[name] || name, onclick: () => send("test", { name })
  })));
}

function showSettings(settings) {
  for (const [key, value] of Object.entries(settings)) {
    const field = $("settings").elements[key];
    if (!field) continue;
    if (field.type === "checkbox") field.checked = value;
    else field.value = value;
  }
}

function serviceRow(service) {
  const name = element("input", { className: "name", maxLength: 14, placeholder: "NAS", value: service.name || "" });
  name.setAttribute("aria-label", "Name");
  const kind = element("select", { className: "check" },
    ...[["ping", "Ping"], ["tcp", "TCP"], ["http", "Web"]].map(([value, text]) => new Option(text, value)));
  kind.value = service.check || "ping";
  kind.setAttribute("aria-label", "Kind of check");
  const target = element("input", { className: "target", placeholder: "192.168.1.10", value: service.target || "" });
  target.setAttribute("aria-label", "Target");
  const row = element("div", { className: "service" });
  const remove = element("button", { type: "button", textContent: "×", onclick: () => row.remove() });
  remove.setAttribute("aria-label", "Remove");
  row.append(name, kind, remove, target);
  return row;
}

async function load() {
  try {
    loaded = await api("status");
  } catch (e) {
    if ($("blocked").hidden) blocked(e.message);
    return;
  }
  $("menu").hidden = false;
  $("blocked").hidden = true;
  showState(loaded);
  showSkins(loaded);
  showTests(loaded);
  showSettings(loaded.settings);
  $("services").replaceChildren(...loaded.services.map(serviceRow));
  refreshScreen();
}

function refreshScreen() {
  if (document.hidden || $("menu").hidden) return;
  const next = new Image();
  next.onload = () => { $("screen").src = next.src; };
  next.src = "api/screen.png?t=" + Date.now();
}

$("say").onsubmit = async (e) => {
  e.preventDefault();
  if (await send("say", { text: $("words").value })) $("words").value = "";
};

$("settings").onsubmit = async (e) => {
  e.preventDefault();
  const changes = {};
  for (const [key, old] of Object.entries(loaded.settings)) {
    const field = $("settings").elements[key];
    if (!field) continue;
    let value = field.value;
    if (field.type === "checkbox") value = field.checked;
    else if (field.type === "number" || field.type === "range") value = Number(value);
    // a slider snaps to its steps, so only count it if it was really moved
    if (field.type === "range" && Math.abs(value - old) < 0.026) continue;
    if (value !== old) changes[key] = value;
  }
  if (!Object.keys(changes).length) return toast("Nothing changed.");
  if (await send("settings", changes)) Object.assign(loaded.settings, changes);
};

$("add").onclick = () => $("services").append(serviceRow({}));
$("keep").onclick = () => send("services", {
  services: [...$("services").children].map((row) => ({
    name: row.querySelector(".name").value,
    check: row.querySelector(".check").value,
    target: row.querySelector(".target").value
  }))
});

for (const button of document.querySelectorAll("[data-power]")) {
  button.onclick = async () => {
    await send("power", { action: button.dataset.power });
    setTimeout(checkState, 1500);
  };
}

async function checkState() {
  if (document.hidden || $("menu").hidden) return;
  try {
    showState(await api("status"));
  } catch (e) { /* the next check will say */ }
}

setInterval(refreshScreen, 1500);
setInterval(checkState, 8000);
load();
