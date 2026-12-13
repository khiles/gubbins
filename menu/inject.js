// Adds a Gubbins button to UniFi's Settings pages. It relies only on the page
// address, not on UniFi's own page structure, which changes between versions.
(function () {
  "use strict";
  if (window.top !== window.self || window.__gubbins) return;
  window.__gubbins = true;

  var BASE = "/proxy/gubbins/";
  var admin = false, nextCheck = 0, button, drawer;

  function style(el, rules) {
    for (var key in rules) el.style[key] = rules[key];
    return el;
  }

  function make(tag, rules, text) {
    var el = style(document.createElement(tag), rules);
    if (text) el.textContent = text;
    return el;
  }

  function face() {
    var blob = make("span", {
      position: "relative", display: "inline-block", width: "18px", height: "15px",
      marginRight: "8px", borderRadius: "50% 50% 45% 45%", background: "#5aeb8c"
    });
    [4, 11].forEach(function (x) {
      blob.appendChild(make("span", {
        position: "absolute", top: "5px", left: x + "px", width: "3px", height: "4px",
        borderRadius: "50%", background: "#07090d"
      }));
    });
    return blob;
  }

  function open() {
    if (drawer) return close();
    drawer = make("div", {
      position: "fixed", top: "0", right: "0", bottom: "0", width: "min(420px, 100vw)",
      zIndex: "2147483001", display: "flex", flexDirection: "column", background: "#0d1117",
      borderLeft: "1px solid #2a323d", boxShadow: "-8px 0 24px rgba(0,0,0,.35)"
    });
    var bar = make("div", {
      display: "flex", alignItems: "center", justifyContent: "space-between",
      padding: "8px 8px 8px 16px", borderBottom: "1px solid #222933",
      color: "#e8edf4", font: "600 14px system-ui, sans-serif"
    });
    var shut = make("button", {
      background: "transparent", color: "#e8edf4", border: "0", cursor: "pointer",
      font: "20px system-ui, sans-serif", width: "32px", height: "32px"
    }, "×");
    shut.type = "button";
    shut.setAttribute("aria-label", "Close the Gubbins menu");
    shut.onclick = close;
    bar.appendChild(make("span", {}, "Gubbins"));
    bar.appendChild(shut);
    var frame = make("iframe", { flex: "1", width: "100%", border: "0" });
    frame.src = BASE;
    frame.title = "Gubbins menu";
    drawer.appendChild(bar);
    drawer.appendChild(frame);
    document.body.appendChild(drawer);
  }

  function close() {
    if (drawer) drawer.remove();
    drawer = null;
  }

  function show(wanted) {
    if (wanted && !button) {
      button = make("button", {
        position: "fixed", right: "16px", bottom: "88px", zIndex: "2147483000",
        display: "flex", alignItems: "center", padding: "10px 16px",
        borderRadius: "999px", border: "1px solid #2a323d", background: "#0d1117",
        color: "#e8edf4", cursor: "pointer", font: "600 13px system-ui, sans-serif",
        boxShadow: "0 4px 12px rgba(0,0,0,.3)"
      });
      button.type = "button";
      button.id = "gubbins-button";
      button.appendChild(face());
      button.appendChild(document.createTextNode("Gubbins"));
      button.onclick = open;
    }
    if (wanted && !button.isConnected) document.body.appendChild(button);
    if (!wanted) {
      if (button) button.remove();
      close();
    }
  }

  // While UniFi is open, tell Gubbins about updates UniFi says are waiting.
  // The screen shows them for six hours, so every ten minutes is plenty.
  var nextReport = 0, reporting = false;
  var APPS = ["network", "protect", "access", "talk", "connect", "innerspace"];

  function report() {
    if (reporting || Date.now() < nextReport) return;
    reporting = true;
    nextReport = Date.now() + 10 * 60 * 1000;
    var get = function (path) {
      return fetch(path, { credentials: "same-origin" }).then(function (r) {
        if (!r.ok) throw new Error(String(r.status));
        return r.json();
      });
    };
    Promise.all([get("/api/system"), get("/api/apps")]).then(function (both) {
      var sys = both[0] || {}, apps = both[1] || {};
      var unifiOS = (sys.devices && sys.devices.unifiOS && sys.devices.unifiOS[0]) || {};
      var status = String(unifiOS.firmwareStatus || "");
      var body = {
        firmware: !!sys.latestUpdate || (/update/i.test(status) && status !== "upToDate"),
        apps: (apps.controllers || []).filter(function (c) {
          return c && c.updateAvailable && APPS.indexOf(c.name) >= 0;
        }).map(function (c) { return c.name; })
      };
      return fetch(BASE + "api/pending", {
        method: "POST", credentials: "same-origin",
        headers: { "Content-Type": "application/json", "X-Gubbins": "1" },
        body: JSON.stringify(body)
      });
    }).catch(function () {
      nextReport = Date.now() + 60 * 1000;  // try again soon
    }).then(function () { reporting = false; });
  }

  function tick() {
    var settings = /\/settings(\/|$)/.test(location.pathname);
    if (!admin && Date.now() >= nextCheck) {
      nextCheck = Date.now() + (settings ? 15000 : 60000);
      fetch(BASE + "api/status", { credentials: "same-origin" }).then(function (r) {
        admin = r.ok;
        if (admin) tick();
      }).catch(function () {});
    }
    if (admin) report();
    show(settings && admin);
  }

  document.addEventListener("keydown", function (e) {
    if (e.key === "Escape") close();
  });
  setInterval(tick, 1000);
  tick();
})();
