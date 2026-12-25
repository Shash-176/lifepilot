/* What LifePilot's pages share: getting in, asking the server, and a few helpers. */
"use strict";
const LP = (() => {
  const KEY = "lifepilot-token";
  /**
   * What the address brings along is taken out of it at once: the token, and, inside the LifePilot app, what the app
   * can do. The app then does what's to be done on the phone, and this page only says so to the server. `shared` is a text
   * from another app, for the chat page.
   */
  let handed = "";
  function takeIn() {
    const given = {};
    const rest = location.hash.slice(1).split("&").filter((part) => {
      const [name, value] = [...new URLSearchParams(part)][0] ?? [];
      if (!["token", "device", "can", "shared"].includes(name)) return true;
      given[name] = value;
    }).join("&");
    if (given.token) localStorage.setItem(KEY, given.token);
    if (given.device) sessionStorage.setItem("lifepilot-app", JSON.stringify({ device: given.device, can: (given.can || "").split(",") }));
    if (Object.keys(given).length) history.replaceState(null, "", location.pathname + location.search + (rest && "#" + rest));
    if (given.shared) { handed = given.shared; dispatchEvent(new Event("handed")); }
    return new URLSearchParams(rest);
  }
  const hash = takeIn();
  addEventListener("hashchange", takeIn);
  const app = JSON.parse(sessionStorage.getItem("lifepilot-app"));

  const token = () => localStorage.getItem(KEY) || "";

  /** Your own devices get in by themselves: the computer LifePilot runs on, and any signed in to your Tailscale. */
  let pairing = null;
  function pair() {
    pairing ??= fetch("/v1/pair", { method: "POST", headers: { "X-LifePilot": "pair" } })
      .then((r) => (r.ok ? r.json() : null))
      .then((body) => { if (body) localStorage.setItem(KEY, body.token); return Boolean(body); })
      .catch(() => false)
      .finally(() => { pairing = null; });
    return pairing;
  }

  class Locked extends Error {}

  /** Ask the server. `json` is sent as the body. Fails with words that can be shown as they are, and the answer's status if
   *  there was one. */
  async function api(path, { json, ...options } = {}, again = true) {
    if (!token()) await pair();
    const headers = { Authorization: "Bearer " + token() };
    if (json !== undefined) { headers["Content-Type"] = "application/json"; options = { method: "POST", ...options, body: JSON.stringify(json) }; }
    let res;
    try { res = await fetch(path, { ...options, headers }); }
    catch (e) { if (e.name === "AbortError") throw e; throw new Error("LifePilot isn't reachable. Is the laptop on, and Tailscale?"); }
    if (res.status === 401) {
      if (again && await pair()) return api(path, { json, ...options }, false);
      if (again && await askForToken()) return api(path, { json, ...options }, false);
      throw new Locked("This browser isn't let in yet.");
    }
    if (!res.ok) {
      let detail = "";
      try { detail = (await res.json()).detail; } catch { /* not JSON */ }
      const away = !detail && res.status >= 502 && res.status <= 504;           // Tailscale answers, and nobody behind it
      throw Object.assign(new Error(typeof detail === "string" && detail ? detail
        : away ? "LifePilot isn't running on the laptop right now. If it's just starting, try again in a minute."
        : `That didn't work (${res.status}).`), { status: away ? 0 : res.status });
    }
    return res.json();
  }

  /** For a browser that isn't one of your own devices: paste the token once. */
  let asking = null;
  function askForToken() {
    asking ??= new Promise((resolve) => {
      const input = el("input", { type: "password", autocomplete: "off", "aria-label": "LifePilot token", required: true });
      const box = el("dialog", {}, el("form", { method: "dialog" },
        el("h2", {}, "Let this browser in"),
        el("p", { class: "dim" }, "Paste your LifePilot token. It's the line LIFEPILOT_API_TOKEN in the .env file on the laptop."),
        input, el("button", { class: "primary" }, "Continue")));
      box.addEventListener("close", () => {
        const given = input.value.trim();
        box.remove(); asking = null;
        if (given) localStorage.setItem(KEY, given);
        resolve(Boolean(given));
      });
      document.body.append(box);
      box.showModal();
    });
    return asking;
  }

  /** Build an element. Text is always text, never markup. */
  function el(tag, props = {}, ...children) {
    const node = document.createElement(tag);
    for (const [k, v] of Object.entries(props)) {
      if (v === undefined || v === null || v === false) continue;
      if (k.startsWith("on")) node.addEventListener(k.slice(2), v);
      else if (v === true) node.setAttribute(k, "");
      else node.setAttribute(k, v);
    }
    node.append(...children.flat().filter((c) => c !== null && c !== undefined && c !== false));
    return node;
  }

  /** A link only when it leads to a web page or this server. */
  const safe = (url) => (/^https?:\/\//i.test(url) || (url.startsWith("/") && !url.startsWith("//")) ? url : null);
  const host = (url) => { try { return new URL(url, location.href).hostname.replace(/^www\./, ""); } catch { return ""; } };

  // -------------------------------------------------- what this page can do for you (phone.py). The app can do more.
  const onPhone = /Android|iPhone|iPad/i.test(navigator.userAgent);
  const can = app ? app.can : ["open_link", "directions", "text_someone", "play", ...(onPhone ? ["phone_call"] : [])];
  const isNumber = (who) => /^[+\d][\d\s()-]{4,}$/.test(who.trim());
  const button = (label, href) => el("a", { class: "button primary", href, target: "_blank", rel: "noopener noreferrer" }, label);

  /** Do one step for LifePilot and say how it went. `show` puts a button on the page, for what needs a tap. */
  async function act({ action, args }, show) {
    const q = encodeURIComponent;
    let url = null, label = "Open";
    if (action === "text_someone") {
      const number = isNumber(args.who) ? args.who.replace(/\D/g, "") : "";
      if (args.app === "sms" && !onPhone) return { ok: false, message: "SMS needs their phone. WhatsApp works here." };
      const [name, href] = args.app === "sms" ? ["Messages", `sms:${number}?body=${q(args.text)}`]
        : ["WhatsApp", `https://wa.me/${number}?text=${q(args.text)}`];
      show(el("p", {}, `To ${args.who}: “${args.text}”`), button("Open in " + name, href));
      return { ok: true, message: `It's written and on their screen. They tap to open it${number ? "" : ", pick " + args.who} and send.`, data: { shown: true } };
    }
    if (action === "phone_call") {
      if (!isNumber(args.who)) return { ok: false, message: "This page can't see their contacts. The LifePilot app can, or they can say the number." };
      show(button("Call " + args.who, "tel:" + args.who.replace(/[^\d+]/g, "")));
      return { ok: true, message: "The number is on their screen; they tap to call.", data: { shown: true } };
    }
    if (action === "open_link") { url = safe(args.url); label = args.title ? `${args.title} (${host(args.url)})` : host(args.url); }
    if (action === "directions") {
      const by = { walking: "walking", cycling: "bicycling", transit: "transit" }[args.by] || "driving";
      url = `https://www.google.com/maps/dir/?api=1&destination=${q(args.place)}&travelmode=${by}`; label = "Directions to " + args.place;
    }
    if (action === "play") {
      const spotify = /spotify/i.test(args.app || "");
      url = spotify ? `https://open.spotify.com/search/${q(args.what)}` : `https://www.youtube.com/results?search_query=${q(args.what)}`;
      label = `${args.what} on ${spotify ? "Spotify" : "YouTube"}`;
    }
    if (!url) return { ok: false, message: "That can't be opened here." };
    const tab = window.open(url, "_blank");
    if (tab) { tab.opener = null; return { ok: true, message: "Opened in a new tab." }; }
    show(button(label, url));
    return { ok: true, message: "It's on their screen; they tap to open it.", data: { shown: true } };
  }

  let device = app ? app.device : localStorage.getItem("lifepilot-device");
  if (!device) localStorage.setItem("lifepilot-device", device = Array.from(crypto.getRandomValues(new Uint8Array(12)), (b) => b.toString(16).padStart(2, "0")).join(""));
  let writing = 0, helping = false;

  /** Say something in writing. Returns the new entries of the conversation; steps for this page are done meanwhile. */
  async function say(text, show, shared = "") {
    writing++;
    if (!helping && !app) help(show);
    try { return (await api("/v1/chat", { json: { text, shared, door: app ? "app" : "web", device, can } })).messages; }
    finally { writing--; }
  }
  async function help(show) {
    helping = true;
    try {
      while (writing) for (const step of await api("/v1/phone/do?device=" + device))
        await api("/v1/phone/did", { json: { device, id: step.id, ...await act(step, show) } });
    } catch { /* the answer itself says what went wrong */ } finally { helping = false; }
  }

  /** The text another app handed over, once. */
  function takeHanded() { const text = handed; handed = ""; return text; }

  return { api, el, pair, safe, host, hash, token, can, act, say, takeHanded, app, device, Locked };
})();
