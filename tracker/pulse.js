/*! Pulse privacy analytics tracker - cookieless, no persistent identifiers. */
(function () {
  "use strict";
  var script = document.currentScript;
  if (!script) {
    return;
  }
  var site = script.getAttribute("data-site");
  if (!site) {
    return;
  }
  var source = script.src || "";
  var start = source.indexOf("://");
  var cut = start > 0 ? source.indexOf("/", start + 3) : -1;
  var endpoint =
    script.getAttribute("data-endpoint") ||
    (cut > 0 ? source.slice(0, cut) : source) + "/collect";
  function clip(value, limit) {
    return typeof value === "string" ? value.slice(0, limit) : "";
  }
  function utmTags() {
    var tags = {};
    var params = new URLSearchParams(window.location.search);
    var keys = ["source", "medium", "campaign", "term", "content"];
    for (var index = 0; index < keys.length; index++) {
      var value = params.get("utm_" + keys[index]);
      if (value) {
        tags[keys[index]] = clip(value, 64);
      }
    }
    return tags;
  }
  function send(kind, name, props) {
    var body = JSON.stringify({
      site: site,
      kind: kind,
      path: clip(window.location.pathname, 512) || "/",
      name: name,
      referrer: clip(document.referrer, 1024) || null,
      title: clip(document.title, 120) || null,
      utm: utmTags(),
      viewport:
        Math.floor((window.screen.width || 0) / 200) * 200 +
        "x" +
        Math.floor((window.screen.height || 0) / 200) * 200,
      lang: clip(navigator.language, 16) || null,
      props: props || {}
    });
    if (navigator.sendBeacon) {
      var blob = new Blob([body], { type: "text/plain;charset=UTF-8" });
      if (navigator.sendBeacon(endpoint, blob)) {
        return;
      }
    }
    if (window.fetch) {
      window.fetch(endpoint, {
        method: "POST",
        body: body,
        keepalive: true,
        mode: "cors",
        headers: { "Content-Type": "text/plain;charset=UTF-8" }
      });
    }
  }
  window.pulse = function (name, props) {
    if (typeof name === "string" && name) {
      send("event", clip(name, 64), props);
    }
  };
  var current = window.location.pathname;
  function view() {
    if (window.location.pathname !== current) {
      current = window.location.pathname;
      send("pageview", null, null);
    }
  }
  if (window.history && window.history.pushState) {
    var push = window.history.pushState;
    window.history.pushState = function () {
      var result = push.apply(this, arguments);
      view();
      return result;
    };
    window.addEventListener("popstate", view);
  }
  send("pageview", null, null);
})();
