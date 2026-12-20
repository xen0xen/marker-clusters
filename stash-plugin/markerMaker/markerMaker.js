// Marker Maker – make scene markers from the Stash player.
// Start / end are set at the player's current time with shortcuts (keyboard keys or mouse buttons such as the side
// buttons) or the panel's buttons; the range shows on the seek bar and its ends can be dragged. The primary tag is
// picked from chips (most markers first, ignored tags left out); an empty title takes the primary tag's name.
// Save creates the marker and starts Stash's generate task for it.
(function () {
  "use strict";

  const PLUGIN_ID = "markerMaker";
  const LOG = "[Marker Maker]";
  const DEFAULTS = {
    defaultLength: 20,
    keyStart: "key:KeyZ",
    keyEnd: "key:KeyX",
    keySave: "key:Shift+KeyX",
    skipGenerate: false,
    ignoredTags: [],
    mcButton: false,
    mcUrl: "",
  };
  // Stash lists a plugin's settings in the alphabetical order of their keys: the numbers put start, end, save in
  // that order. 1.0 / 1.1 kept them as keyStart, keyEnd, keySave (still read, and dropped at the next save).
  const STORE = { keyStart: "key1Start", keyEnd: "key2End", keySave: "key3Save" };
  const CHIPS_SHOWN = 60; // chips drawn without a search (the list scrolls); a search shows up to 150

  // ---------- GraphQL ----------
  async function gql(query, variables) {
    const res = await fetch("/graphql", {
      method: "POST",
      credentials: "same-origin",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ query, variables: variables || {} }),
    });
    if (!res.ok) throw new Error("Stash answered " + res.status);
    const json = await res.json();
    if (json.errors && json.errors.length) throw new Error(json.errors.map((e) => e.message).join("; "));
    return json.data;
  }

  // ---------- Settings (kept in Stash's plugin configuration) ----------
  let raw = {}; // the plugin's whole configuration map, as Stash has it
  const cfg = Object.assign({}, DEFAULTS);

  function applyRaw() {
    const n = Number(raw.defaultLength);
    cfg.defaultLength = n > 0 ? n : DEFAULTS.defaultLength;
    ["keyStart", "keyEnd", "keySave"].forEach((k) => {
      const v = typeof raw[STORE[k]] === "string" ? raw[STORE[k]] : raw[k];
      cfg[k] = typeof v === "string" ? v.trim() : DEFAULTS[k];
    });
    cfg.skipGenerate = raw.skipGenerate === true;
    cfg.mcButton = raw.mcButton === true;
    cfg.mcUrl = typeof raw.mcUrl === "string" ? raw.mcUrl.trim() : "";
    try {
      const ig = JSON.parse(raw.ignoredTags || "[]");
      cfg.ignoredTags = Array.isArray(ig) ? ig.map(String) : [];
    } catch (e) {
      cfg.ignoredTags = [];
    }
  }

  async function loadConfig() {
    let data;
    try {
      data = await gql(`query { configuration { plugins(include: ["${PLUGIN_ID}"]) } }`);
    } catch (e) {
      data = await gql(`query { configuration { plugins } }`); // older Stash: no include argument
    }
    const all = (data && data.configuration && data.configuration.plugins) || {};
    raw = Object.assign({}, all[PLUGIN_ID] || {});
    applyRaw();
  }

  async function saveConfig(patch) {
    const p = {};
    Object.keys(patch).forEach((k) => (p[STORE[k] || k] = patch[k]));
    raw = Object.assign({}, raw, p);
    Object.keys(STORE).forEach((k) => {
      if (raw[STORE[k]] === undefined && typeof raw[k] === "string") raw[STORE[k]] = raw[k]; // carry over the old names
      delete raw[k];
    });
    applyRaw();
    await gql(`mutation($input: Map!) { configurePlugin(plugin_id: "${PLUGIN_ID}", input: $input) }`, { input: raw });
  }

  // The marker options of Settings → Tasks → Generate (what Stash would make for a marker), read once
  let genOpts = null;
  async function generateOptions() {
    if (genOpts) return genOpts;
    let g = null;
    try {
      const d = await gql(`query { configuration { defaults { generate { markers markerImagePreviews markerScreenshots } } } }`);
      g = d.configuration.defaults.generate;
    } catch (e) {
      g = null;
    }
    genOpts = {
      markers: !!(g && g.markers),
      markerImagePreviews: !!(g && g.markerImagePreviews),
      markerScreenshots: !!(g && g.markerScreenshots),
    };
    if (!genOpts.markers && !genOpts.markerImagePreviews && !genOpts.markerScreenshots) {
      genOpts.markers = true; // nothing chosen there: the video preview and the screenshot
      genOpts.markerScreenshots = true;
    }
    return genOpts;
  }

  // ---------- Marker Clusters ----------
  // Its address: this plugin's own setting, the Marker Clusters plugin's setting, or what that plugin says it
  // found (mode "where", plugin 1.5 and later); else its default port. "127.0.0.1" / "localhost" in it means the PC
  // that runs Stash, which this browser reaches under the name it uses for Stash.
  let mcBase = null;
  async function mcAddress() {
    if (mcBase) return mcBase;
    let url = cfg.mcUrl;
    if (!url) {
      try {
        const d = await gql(`query { configuration { plugins } }`);
        const p = (d.configuration.plugins || {})["marker-clusters"] || {};
        url = typeof p.mcUrl === "string" ? p.mcUrl.trim() : "";
      } catch (e) {}
    }
    if (!url) {
      try {
        const d = await gql(`mutation { runPluginOperation(plugin_id: "marker-clusters", args: { mode: "where" }) }`);
        const o = d && d.runPluginOperation;
        const u = o && (o.url || (o.output && o.output.url));
        if (typeof u === "string") url = u;
      } catch (e) {}
    }
    if (!url) url = "http://127.0.0.1:8766";
    if (/^\d+$/.test(url)) url = "http://127.0.0.1:" + url; // just a port
    if (!/^https?:\/\//.test(url)) url = "http://" + url;
    try {
      const u = new URL(url); // throws on something that is not an address: the menu says so
      if (/^(127\.0\.0\.1|localhost|0\.0\.0\.0|\[::1\])$/.test(u.hostname)) u.hostname = location.hostname;
      mcBase = u.origin;
    } catch (e) {
      throw new Error("Not an address: " + url);
    }
    return mcBase;
  }
  // They open in this tab (Marker Clusters opens Stash in a new one: players would pile up), so what is entered and
  // not saved is kept for the way back. from=stash: Marker Clusters (1.48.170 and later) comes back in this tab too
  const DRAFT = "markerMaker.draft";
  function keepDraft() {
    const ti = root && root.querySelector(".mm-title");
    if (ti) S.title = ti.value;
    try {
      if (S.start == null && !S.title) return sessionStorage.removeItem(DRAFT);
      const { scene, start, end, startSet, endSet, title, tagId } = S;
      sessionStorage.setItem(DRAFT, JSON.stringify({ scene, start, end, startSet, endSet, title, tagId }));
    } catch (e) {}
  }
  function takeDraft() {
    try {
      const d = JSON.parse(sessionStorage.getItem(DRAFT) || "null");
      sessionStorage.removeItem(DRAFT);
      if (d && d.scene === S.scene) Object.assign(S, d, { open: true });
    } catch (e) {}
  }
  // back to this very page, as the browser kept it: the draft is still in it
  window.addEventListener("pageshow", (e) => {
    if (!e.persisted) return;
    try {
      sessionStorage.removeItem(DRAFT);
    } catch (er) {}
  });
  // The menu's items are real links, made once the address is known: a window opened by script after waiting for the
  // address is no longer "the user's tap" to the browser (Safari blocks it or leaves an empty tab)
  let mcError = "";
  function openMcMenu() {
    S.mcMenu = true;
    mcError = "";
    const ready = !!mcBase;
    render();
    if (!ready)
      mcAddress()
        .catch((e) => (mcError = e.message))
        .then(() => S.mcMenu && render());
  }
  function mcMenuHtml() {
    if (!mcBase) return `<span class="mm-menu" role="menu"><span class="mm-mcaddr">${esc(mcError || "Finding Marker Clusters…")}</span></span>`;
    const id = encodeURIComponent(S.scene);
    // Stash keeps the scene's queue (the filtered list it was opened from) in its address: handed over, so that Marker
    // Clusters' link back to this scene has it again
    const q = location.search.slice(1).split("&").filter((x) => /^(q[a-z]*|continue)=/.test(x));
    const queue = q.some((x) => /^(qfp|qs)=/.test(x)) ? "&queue=" + encodeURIComponent(q.join("&")) : "";
    const link = (path, text) => `<a role="menuitem" data-a="mc-go" href="${esc(mcBase + path + id + "&from=stash" + queue)}">${text}</a>`;
    return `<span class="mm-menu" role="menu">${link("/scenes?open=", "Scene details")}${link("/scene?id=", "Scene sprite")}
            <span class="mm-mcaddr" title="Where these links go: Settings → Its address">${esc(mcBase.replace(/^http:\/\//, ""))}</span></span>`;
  }

  // ---------- Tags ----------
  let tags = null; // [{ id, name, aliases, markers, scenes }], most markers first
  let tagsLoading = null;
  function loadTags(force) {
    if (tags && !force) return Promise.resolve(tags);
    if (tagsLoading) return tagsLoading;
    tagsLoading = gql(`query { findTags(filter: { per_page: -1 }) { tags { id name aliases scene_marker_count scene_count } } }`)
      .then((d) => {
        tags = d.findTags.tags.map((t) => ({
          id: String(t.id),
          name: t.name,
          aliases: (t.aliases || []).join(" "),
          markers: t.scene_marker_count || 0,
          scenes: t.scene_count || 0,
        }));
        sortTags();
        return tags;
      })
      .finally(() => (tagsLoading = null));
    return tagsLoading;
  }
  function sortTags() {
    tags.sort((a, b) => b.markers - a.markers || b.scenes - a.scenes || a.name.localeCompare(b.name));
  }

  // ---------- Shortcuts ----------
  // "key:Shift+KeyX" (modifiers in the order Ctrl, Alt, Shift, Meta, then KeyboardEvent.code) or "mouse:N"
  // (MouseEvent.button: 1 middle, 3 back side button, 4 forward side button)
  const MOUSE_OK = [1, 3, 4];
  function comboOfKey(e) {
    const m = [];
    if (e.ctrlKey) m.push("Ctrl");
    if (e.altKey) m.push("Alt");
    if (e.shiftKey) m.push("Shift");
    if (e.metaKey) m.push("Meta");
    m.push(e.code);
    return "key:" + m.join("+");
  }
  const isModifier = (code) => /^(Shift|Control|Alt|Meta|OS)(Left|Right)?$/.test(code);
  function keyName(code) {
    if (/^Key[A-Z]$/.test(code)) return code.slice(3);
    if (/^Digit\d$/.test(code)) return code.slice(5);
    if (/^Numpad/.test(code)) return "Num " + code.slice(6);
    const names = {
      BracketLeft: "[", BracketRight: "]", Backslash: "\\", Semicolon: ";", Quote: "'", Comma: ",", Period: ".",
      Slash: "/", Minus: "-", Equal: "=", Backquote: "`", Space: "Space", Enter: "Enter", Escape: "Esc",
      ArrowLeft: "←", ArrowRight: "→", ArrowUp: "↑", ArrowDown: "↓", Insert: "Ins", Delete: "Del",
      PageUp: "PgUp", PageDown: "PgDn", Home: "Home", End: "End",
    };
    return names[code] || code;
  }
  function comboLabel(c) {
    if (!c) return "none";
    if (c.startsWith("mouse:")) {
      const b = Number(c.slice(6));
      return { 1: "Middle button", 3: "Mouse back", 4: "Mouse forward" }[b] || "Mouse " + b;
    }
    const parts = c.slice(4).split("+");
    const code = parts.pop();
    return parts.concat([keyName(code)]).join("+");
  }
  function actionFor(combo) {
    if (combo === cfg.keyStart) return "start";
    if (combo === cfg.keyEnd) return "end";
    if (combo === cfg.keySave) return "save";
    return null;
  }

  // ---------- Page and player ----------
  const sceneId = () => {
    const m = location.pathname.match(/^\/scenes\/(\d+)(?:\/|$)/);
    return m ? m[1] : null;
  };
  const playerEl = () => document.querySelector(".video-js");
  // video.js keeps its player on the element. Its time is the scene's time (Stash shifts the <video> element's
  // own clock when it transcodes from a start point), so the <video> element is only a fallback.
  function vjs() {
    const el = playerEl();
    return el && el.player && typeof el.player.currentTime === "function" ? el.player : null;
  }
  const videoEl = () => document.querySelector(".video-js video") || document.querySelector("video");
  function now() {
    const p = vjs();
    if (p) return p.currentTime() || 0;
    const v = videoEl();
    return v ? v.currentTime || 0 : 0;
  }
  function duration() {
    const p = vjs();
    const d = p ? p.duration() : videoEl() ? videoEl().duration : 0;
    return isFinite(d) && d > 0 ? d : 0;
  }
  function seek(t) {
    const p = vjs();
    if (p) p.currentTime(t);
    else if (videoEl()) videoEl().currentTime = t;
  }
  function play() {
    const p = vjs();
    if (p) p.play();
    else if (videoEl()) videoEl().play();
  }
  function pause() {
    const p = vjs();
    if (p) p.pause();
    else if (videoEl()) videoEl().pause();
  }

  // ---------- State ----------
  const S = {
    scene: null,
    start: null,
    end: null,
    endSet: false, // the end was set by hand (otherwise it follows the start at the default length)
    startSet: false,
    tagId: null,
    search: "",
    view: "main", // main | settings | ignore
    open: false,
    saving: false,
    capture: null, // which shortcut waits for a key or button
    previewTo: null,
    edge: "start", // the end of the range that the small steps move: start | end
    tools: false, // zoom buttons and small steps shown under the zoomed bar
  };

  function clamp(t) {
    const d = duration();
    return Math.max(0, d ? Math.min(d, t) : t);
  }
  function setStart(t) {
    S.start = clamp(t);
    S.startSet = true;
    if (!S.endSet || S.end == null || S.end <= S.start) {
      S.end = clamp(S.start + cfg.defaultLength);
      S.endSet = false;
    }
    S.open = true;
    S.edge = "start";
    zoomShow();
    render();
  }
  function setEnd(t) {
    S.end = clamp(t);
    S.endSet = true;
    if (!S.startSet || S.start == null || S.start >= S.end) {
      if (S.start != null && S.start > S.end) {
        // the end went before the start: swap them
        const s = S.start;
        S.start = S.end;
        S.end = s;
      } else {
        S.start = clamp(S.end - cfg.defaultLength);
        S.startSet = false;
      }
    }
    S.open = true;
    S.edge = "end";
    zoomShow();
    render();
  }
  function clearRange() {
    S.start = S.end = null;
    S.startSet = S.endSet = false;
    S.previewTo = null;
    render();
  }

  function fmt(t) {
    if (t == null) return "–";
    const neg = t < 0;
    t = Math.abs(t);
    const h = Math.floor(t / 3600);
    const m = Math.floor((t % 3600) / 60);
    const s = t % 60;
    const ss = s.toFixed(1).padStart(4, "0");
    return (neg ? "-" : "") + (h ? h + ":" + String(m).padStart(2, "0") : String(m)) + ":" + ss;
  }
  const esc = (s) =>
    String(s).replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c]);

  // ---------- Panel ----------
  let root = null; // the panel's element
  let rangeEl = null; // the range on the seek bar
  let status = { text: "", kind: "" };

  function setStatus(text, kind) {
    status = { text, kind: kind || "" };
    const el = root && root.querySelector(".mm-status");
    if (el) {
      el.textContent = text;
      el.className = "mm-status" + (kind ? " is-" + kind : "");
    }
  }

  function mount() {
    if (root) return;
    root = document.createElement("div");
    root.className = "mm-root";
    root.addEventListener("click", onPanelClick);
    root.addEventListener("input", onPanelInput);
    root.addEventListener("keydown", onPanelKey);
    root.addEventListener("pointerdown", onDragDown);
    root.addEventListener("pointerdown", onZoomDown);
    root.addEventListener("click", swallowClickAfterDrag, true);
    place();
    render();
  }
  function unmount() {
    if (zoomDrag) zoomDrag.stop();
    if (root) root.remove();
    root = null;
    if (rangeEl) rangeEl.remove();
    rangeEl = null;
  }
  // In full screen only the full-screen element is shown, so the panel moves into it
  function place() {
    if (!root) return;
    const host = document.fullscreenElement || document.webkitFullscreenElement || document.body;
    if (root.parentNode !== host) host.appendChild(root);
    root.classList.toggle("is-fs", host !== document.body);
    applyPos();
  }

  // ---------- Where the panel sits: dragged by its header (or the closed button), remembered in this browser ----------
  // Kept as the distance from the nearest corner (the one the panel was dropped closest to), so the panel and the
  // closed button stay in that corner when the window changes size. Full screen has its own place.
  const posKey = () => "markerMaker.pos" + (root && root.classList.contains("is-fs") ? ".fs" : "");
  function savedPos() {
    try {
      const p = JSON.parse(localStorage.getItem(posKey()) || "null");
      return p && typeof p.x === "number" ? p : null;
    } catch (e) {
      return null;
    }
  }
  const hostBox = () =>
    root.parentNode === document.body
      ? { left: 0, top: 0, right: window.innerWidth, bottom: window.innerHeight, width: window.innerWidth, height: window.innerHeight }
      : root.parentNode.getBoundingClientRect();
  function setEdges(p) {
    const host = hostBox();
    const x = Math.round(Math.max(0, Math.min(host.width - root.offsetWidth, p.x)));
    const y = Math.round(Math.max(0, Math.min(host.height - root.offsetHeight, p.y)));
    root.style.left = p.h === "left" ? x + "px" : "auto";
    root.style.right = p.h === "left" ? "auto" : x + "px";
    root.style.top = p.v === "top" ? y + "px" : "auto";
    root.style.bottom = p.v === "top" ? "auto" : y + "px";
  }
  function applyPos() {
    if (!root) return;
    const p = savedPos();
    if (!p) {
      root.style.left = root.style.top = root.style.right = root.style.bottom = "";
      return;
    }
    setEdges(p);
  }
  // the panel's box (left/top in the host) → distances from the corner it is nearest to
  function posOf(left, top) {
    const host = hostBox();
    const w = root.offsetWidth;
    const hh = root.offsetHeight;
    const h = left + w / 2 < host.width / 2 ? "left" : "right";
    const v = top + hh / 2 < host.height / 2 ? "top" : "bottom";
    return { h, v, x: h === "left" ? left : host.width - left - w, y: v === "top" ? top : host.height - top - hh };
  }
  let drag = null;
  let dragged = false;
  function onDragDown(e) {
    if (e.button !== 0) return;
    const grip = e.target.closest(".mm-head, .mm-launch");
    if (!grip || (e.target.closest("button, input") && !e.target.closest(".mm-launch"))) return;
    const rect = root.getBoundingClientRect();
    const host = hostBox();
    drag = { x: e.clientX, y: e.clientY, left: rect.left - host.left, top: rect.top - host.top, moved: false };
    dragged = false;
    window.addEventListener("pointermove", onDragMove, true);
    window.addEventListener("pointerup", onDragUp, true);
  }
  function onDragMove(e) {
    if (!drag) return;
    const dx = e.clientX - drag.x;
    const dy = e.clientY - drag.y;
    if (!drag.moved && Math.abs(dx) + Math.abs(dy) < 5) return;
    drag.moved = true;
    root.classList.add("is-dragging");
    setEdges({ h: "left", v: "top", x: drag.left + dx, y: drag.top + dy });
    e.preventDefault();
  }
  function onDragUp() {
    window.removeEventListener("pointermove", onDragMove, true);
    window.removeEventListener("pointerup", onDragUp, true);
    if (drag && drag.moved) {
      dragged = true; // the click that follows the release is not a click on the button
      root.classList.remove("is-dragging");
      const host = hostBox();
      const r = root.getBoundingClientRect();
      const p = posOf(r.left - host.left, r.top - host.top);
      try {
        localStorage.setItem(posKey(), JSON.stringify(p));
      } catch (e) {}
      setEdges(p);
    }
    drag = null;
  }
  function swallowClickAfterDrag(e) {
    if (!dragged) return;
    dragged = false;
    e.stopPropagation();
    e.preventDefault();
  }
  function resetPos() {
    try {
      localStorage.removeItem("markerMaker.pos");
      localStorage.removeItem("markerMaker.pos.fs");
    } catch (e) {}
    applyPos();
  }
  window.addEventListener("resize", () => applyPos());

  function shortcutHint(c) {
    return c ? `<kbd>${esc(comboLabel(c))}</kbd>` : "";
  }

  const rangeText = () =>
    `${fmt(S.start)} → ${fmt(S.end)}${S.start != null && S.end != null ? ` <i>${(S.end - S.start).toFixed(1)} s</i>` : ""}`;

  function render() {
    if (!root) return;
    if (zoomDrag) {
      if (S.start != null) return void (zoomDrag.render = true); // new elements would end the touch: after the drag
      zoomDrag.stop();
    }
    drawRange();
    if (S.open && !tags && !tagsLoading) loadTags().then(render, (er) => setStatus("Tags not loaded: " + er.message, "err"));
    if (!S.open) {
      root.className = "mm-root is-closed";
      root.innerHTML = `<button type="button" class="mm-launch" data-a="open" title="Marker Maker (drag to move)">${ICON_MARK}<span>Marker</span></button>`;
      return applyPos();
    }
    root.className =
      "mm-root" + (document.fullscreenElement ? " is-fs" : "") + (S.view === "main" && S.start != null && duration() ? (S.tools ? " has-bar has-tools" : " has-bar") : "");
    if (S.view === "settings") {
      renderSettings();
      return applyPos();
    }
    const tag = tags && tags.find((t) => t.id === S.tagId);
    const ignoring = S.view === "ignore";
    root.innerHTML = `
      <div class="mm-head">
        ${ignoring || S.start == null ? `<b title="Drag here to move the panel">${ignoring ? "Tags to ignore" : "New marker"}</b>` : ""}
        <span class="mm-range-text" title="Drag here to move the panel">${ignoring ? "Tap tags to hide or show them" : rangeText()}</span>
        ${ignoring ? "" : `<button type="button" class="mm-icon" data-a="settings" title="Settings">${ICON_GEAR}</button>`}
        <button type="button" class="mm-icon" data-a="${ignoring ? "ignore-done" : "close"}" title="${ignoring ? "Done" : "Hide"}">${ignoring ? ICON_CHECK : ICON_X}</button>
      </div>
      ${ignoring ? "" : `
      <div class="mm-row">
        <button type="button" class="mm-btn${S.startSet ? " is-set" : ""}" data-a="start" title="Set the start at the current time">Start ${shortcutHint(cfg.keyStart)}</button>
        <button type="button" class="mm-btn${S.endSet ? " is-set" : ""}" data-a="end" title="Set the end at the current time">End ${shortcutHint(cfg.keyEnd)}</button>
        <button type="button" class="mm-btn mm-sq" data-a="preview" title="Play the range" ${S.start == null ? "disabled" : ""}>${ICON_PLAY}</button>
        <button type="button" class="mm-btn mm-sq" data-a="clear" title="Clear the range" ${S.start == null ? "disabled" : ""}>${ICON_X}</button>
      </div>
      ${zoomHtml()}
      <input class="mm-input mm-title" type="text" placeholder="${esc(tag ? "Title: " + tag.name : "Title (empty: the primary tag's name)")}" spellcheck="false">`}
      <input class="mm-input mm-search" type="search" placeholder="Find a tag" value="${esc(S.search)}" spellcheck="false">
      <div class="mm-chips">${chipsHtml()}</div>
      ${ignoring ? "" : `
      <div class="mm-foot">
        <span class="mm-status${status.kind ? " is-" + status.kind : ""}">${esc(status.text)}</span>
        ${cfg.mcButton ? `<span class="mm-mcwrap">
          <button type="button" class="mm-btn mm-mc" data-a="mc-menu" title="Open this scene in Marker Clusters">MC ${ICON_DOWN}</button>
          ${S.mcMenu ? mcMenuHtml() : ""}</span>` : ""}
        <button type="button" class="mm-btn mm-save" data-a="save" ${S.saving ? "disabled" : ""}>${S.saving ? "Saving…" : "Save"} ${shortcutHint(cfg.keySave)}</button>
      </div>`}`;
    const ti = root.querySelector(".mm-title");
    if (ti) ti.value = S.title || "";
    drawZoom();
    applyPos();
  }

  function chipsHtml() {
    if (!tags) return `<span class="mm-muted">Loading tags…</span>`;
    const ignoring = S.view === "ignore";
    const q = S.search.trim().toLowerCase();
    const ig = new Set(cfg.ignoredTags);
    let list = tags.filter((t) => (ignoring || !ig.has(t.id) || t.id === S.tagId) && (!q || (t.name + " " + t.aliases).toLowerCase().includes(q)));
    const more = list.length - (q ? 150 : CHIPS_SHOWN);
    list = list.slice(0, q ? 150 : CHIPS_SHOWN);
    if (!list.length) return `<span class="mm-muted">${q ? "No tag matches" : "No tags"}</span>`;
    return (
      list
        .map((t) => {
          const cls = ["mm-chip"];
          if (!ignoring && t.id === S.tagId) cls.push("is-on");
          if (ignoring && ig.has(t.id)) cls.push("is-ignored");
          return `<button type="button" class="${cls.join(" ")}" data-tag="${esc(t.id)}" title="${esc(t.name)}: ${t.markers} markers, ${t.scenes} scenes">${esc(t.name)}<small>${t.markers}</small></button>`;
        })
        .join("") + (more > 0 ? `<span class="mm-muted">+${more} more: type to find</span>` : "")
    );
  }

  function renderSettings() {
    const ignored = cfg.ignoredTags.length;
    root.innerHTML = `
      <div class="mm-head"><b>Marker Maker settings</b><span class="mm-range-text"></span>
        <button type="button" class="mm-icon" data-a="back" title="Back">${ICON_CHECK}</button></div>
      <label class="mm-set"><span>Default length</span><input class="mm-input mm-len" type="number" min="1" step="1" value="${esc(cfg.defaultLength)}"> s</label>
      <div class="mm-set"><span>Set start</span>${keyButton("keyStart")}</div>
      <div class="mm-set"><span>Set end</span>${keyButton("keyEnd")}</div>
      <div class="mm-set"><span>Save</span>${keyButton("keySave")}</div>
      <p class="mm-muted mm-help">${S.capture ? "Press a key or a mouse button (middle or side buttons). Esc cancels, Backspace removes the shortcut." : "Click a shortcut to change it. Mouse side buttons work as they are; buttons mapped to keys by the mouse's software work too."}</p>
      <label class="mm-set mm-check"><input type="checkbox" class="mm-gen" ${cfg.skipGenerate ? "" : "checked"}><span>Generate the preview after saving</span></label>
      <label class="mm-set mm-check"><input type="checkbox" class="mm-mcon" ${cfg.mcButton ? "checked" : ""}><span>Marker Clusters button next to Save</span></label>
      ${cfg.mcButton ? `<label class="mm-set"><span>Its address</span><input class="mm-input mm-mcurl" type="text" placeholder="from its plugin" value="${esc(cfg.mcUrl)}" spellcheck="false"></label>` : ""}
      <div class="mm-set"><span>Ignored tags</span><button type="button" class="mm-btn" data-a="ignore">${ignored ? ignored + " ignored · edit" : "Choose"}</button></div>
      <div class="mm-foot"><span class="mm-status${status.kind ? " is-" + status.kind : ""}">${esc(status.text)}</span>
        <button type="button" class="mm-btn" data-a="reset-pos" title="Back to the bottom right corner">Reset position</button>
        <button type="button" class="mm-btn" data-a="reload-tags" title="Read the tags from Stash again">Reload tags</button></div>`;
  }
  function keyButton(k) {
    const on = S.capture === k;
    return `<button type="button" class="mm-btn mm-key${on ? " is-capture" : ""}" data-a="capture" data-k="${k}">${on ? "Press…" : esc(comboLabel(cfg[k]))}</button>`;
  }

  // ---------- Range on the seek bar ----------
  function drawRange() {
    const holder = document.querySelector(".video-js .vjs-progress-holder");
    const d = duration();
    if (!holder || S.start == null || !d) {
      if (rangeEl) rangeEl.remove();
      rangeEl = null;
      return;
    }
    if (!rangeEl || rangeEl.parentNode !== holder) {
      if (rangeEl) rangeEl.remove();
      rangeEl = document.createElement("div");
      rangeEl.className = "mm-bar";
      rangeEl.innerHTML = `<span class="mm-h mm-h-start" data-h="start"></span><span class="mm-h mm-h-end" data-h="end"></span>`;
      ["pointerdown", "mousedown", "touchstart"].forEach((ev) => rangeEl.addEventListener(ev, onHandleDown, true));
      holder.appendChild(rangeEl);
    }
    const a = (S.start / d) * 100;
    const b = ((S.end != null ? S.end : S.start) / d) * 100;
    rangeEl.style.left = a + "%";
    rangeEl.style.width = Math.max(0, b - a) + "%";
  }
  // Dragging an end of the range moves it (and the picture, to see where it is)
  function onHandleDown(e) {
    const h = e.target.closest && e.target.closest(".mm-h");
    if (!h) return;
    e.stopPropagation(); // the seek bar must not take it
    e.preventDefault();
    if (e.type !== "pointerdown") return;
    const which = h.dataset.h;
    const holder = rangeEl.parentNode;
    const p = vjs();
    const wasPlaying = p ? !p.paused() : videoEl() && !videoEl().paused;
    if (wasPlaying) pause();
    let last = 0;
    const stop = () => {
      window.removeEventListener("pointermove", move, true);
      window.removeEventListener("pointerup", up, true);
    };
    const move = (ev) => {
      if (S.start == null) return stop(); // emptied meanwhile (Esc, a save that ended, another scene)
      const r = holder.getBoundingClientRect();
      const t = clamp(((ev.clientX - r.left) / r.width) * duration());
      if (which === "start") {
        S.start = Math.min(t, S.end != null ? S.end - 0.1 : t);
        S.startSet = true;
      } else {
        S.end = Math.max(t, S.start + 0.1);
        S.endSet = true;
      }
      drawRange();
      const n = Date.now();
      if (n - last > 120) {
        last = n;
        seek(which === "start" ? S.start : S.end);
      }
    };
    const up = () => {
      stop();
      if (S.start == null) return;
      seek(which === "start" ? S.start : S.end);
      S.edge = which;
      zoomShow();
      render();
    };
    window.addEventListener("pointermove", move, true);
    window.addEventListener("pointerup", up, true);
  }

  // ---------- The zoomed bar in the panel ----------
  // A part of the scene (Z.from, Z.span seconds) across the panel's width: on a scene of hours the seek bar has many
  // seconds in one pixel. Drag an end, drag the white line (the player), drag the range as a whole, drag beside it to
  // move the view, tap to go there.
  const Z = { from: 0, span: 0 };
  const ZOOM_MIN = 5;
  let nowAt = null; // where the white line is held during its drag (the player follows a little later)
  let zoomDrag = null; // { stop, render } while a finger or the mouse is down on the bar
  const rangeEnd = () => (S.end != null ? S.end : S.start);
  function zoomSet(from, span) {
    const d = duration();
    Z.span = Math.min(Math.max(span, Math.min(ZOOM_MIN, d)), d);
    Z.from = Math.max(0, Math.min(d - Z.span, from));
  }
  function zoomFit() {
    if (S.start == null) return;
    const span = Math.max(30, (rangeEnd() - S.start) * 3);
    zoomSet((S.start + rangeEnd()) / 2 - span / 2, span);
  }
  // after a change from outside the bar: the same view when the whole range is in it, else around the range
  function zoomShow() {
    const pad = Z.span * 0.04;
    if (!Z.span || S.start < Z.from + pad || rangeEnd() > Z.from + Z.span - pad) zoomFit();
  }
  function zoomBy(f) {
    const at = S.edge === "start" ? S.start : rangeEnd();
    zoomSet(at - (Z.span * f) / 2, Z.span * f);
    drawZoom();
  }
  function zoomHtml() {
    if (S.start == null || !duration()) return "";
    if (!Z.span) zoomFit();
    const knob = (k, name) => `<span class="mm-zh mm-zh-${k}" data-z="${k}" role="slider" tabindex="0" aria-label="${name} of the range" title="Drag, or ← / → (Shift: 1 s)"></span>`;
    const step = (d, text) => `<button type="button" class="mm-btn" data-a="nudge" data-d="${d}" aria-label="${text} seconds">${text}</button>`;
    return `
      <div class="mm-zrow">
        <div class="mm-zoom" title="Drag the white line to move the player, drag beside the range to move this view, click to go there"><span class="mm-zclip"><span class="mm-zrange"></span></span>${knob("start", "Start")}${knob("end", "End")}<span class="mm-znow"></span></div>
        <button type="button" class="mm-btn mm-sq${S.tools ? " is-open" : ""}" data-a="tools" aria-expanded="${S.tools}" title="Zoom and small steps" aria-label="Zoom and small steps">±</button>
      </div>${S.tools ? `
      <div class="mm-zhead"><span class="mm-zfrom"></span>
        <button type="button" class="mm-btn mm-sq" data-a="zoom-out" title="Show more" aria-label="Zoom out">−</button>
        <button type="button" class="mm-btn mm-zspan" data-a="zoom-fit" title="Width of this bar. Click to show the whole range"></button>
        <button type="button" class="mm-btn mm-sq" data-a="zoom-in" title="Show less, larger" aria-label="Zoom in">+</button>
        <span class="mm-zto"></span></div>
      <div class="mm-row mm-nudge">${step(-1, "−1")}${step(-0.1, "−0.1")}<button type="button" class="mm-btn mm-edge" data-a="edge" title="Which end these buttons move"></button>${step(0.1, "+0.1")}${step(1, "+1")}</div>` : ""}`;
  }
  const spanText = (s) => (s < 90 ? Math.round(s) + " s" : s < 5400 ? Math.round(s / 60) + " min" : (s / 3600).toFixed(1) + " h");
  function drawZoom() {
    const bar = root && root.querySelector(".mm-zoom");
    if (!bar || S.start == null || !Z.span) return;
    const x = (t) => ((t - Z.from) / Z.span) * 100;
    const a = x(S.start);
    const b = x(rangeEnd());
    const r = bar.querySelector(".mm-zrange");
    r.style.left = a + "%";
    r.style.width = Math.max(0, b - a) + "%";
    [["start", a, S.start], ["end", b, rangeEnd()]].forEach(([k, p, t]) => {
      const h = bar.querySelector(".mm-zh-" + k);
      h.style.left = p + "%";
      h.classList.toggle("is-out", p < -0.5 || p > 100.5);
      h.classList.toggle("is-on", S.edge === k);
      h.setAttribute("aria-valuemin", "0");
      h.setAttribute("aria-valuemax", duration().toFixed(1));
      h.setAttribute("aria-valuenow", t.toFixed(1));
      h.setAttribute("aria-valuetext", fmt(t));
    });
    drawNow();
    if (!S.tools) return;
    root.querySelector(".mm-zfrom").textContent = fmt(Z.from);
    root.querySelector(".mm-zto").textContent = fmt(Z.from + Z.span);
    root.querySelector(".mm-zspan").textContent = spanText(Z.span);
    root.querySelector(".mm-edge").textContent = (S.edge === "start" ? "Start" : "End") + " ⇄";
  }
  function drawNow() {
    const el = root && root.querySelector(".mm-znow");
    if (!el || !Z.span) return;
    const p = (((nowAt != null ? nowAt : now()) - Z.from) / Z.span) * 100;
    el.style.left = p + "%";
    el.classList.toggle("is-out", p < -0.5 || p > 100.5);
  }
  // the range has changed: everything that shows it, without making the panel anew
  function rangeChanged() {
    drawRange();
    drawZoom();
    const el = root && root.querySelector(".mm-range-text");
    if (el && S.view === "main") el.innerHTML = rangeText();
    ["start", "end"].forEach((k) => {
      const b = root && root.querySelector(`.mm-row [data-a="${k}"]`);
      if (b) b.classList.toggle("is-set", S[k + "Set"]);
    });
  }
  function moveEdge(k, t) {
    if (k === "start") S.start = Math.max(0, Math.min(t, rangeEnd() - 0.1));
    else S.end = Math.max(clamp(t), S.start + 0.1);
    S[k + "Set"] = true;
  }
  function nudge(by) {
    if (S.start == null) return;
    S.previewTo = null;
    pause();
    moveEdge(S.edge, (S.edge === "start" ? S.start : rangeEnd()) + by);
    const t = S.edge === "start" ? S.start : S.end;
    if (t < Z.from || t > Z.from + Z.span) zoomSet(t - Z.span / 2, Z.span);
    rangeChanged();
    seek(t);
  }
  // Is the white line meant at x (px from the bar's left side)? It wins over the range and the view near it, and over an
  // end when it is at least as close as the end's mark (which lies outside the range). A short range keeps room to be dragged.
  function onNowLine(x, width, mouse, knob) {
    const px = (t) => ((t - Z.from) / Z.span) * width;
    const line = px(now());
    if (line < -1 || line > width + 1) return false;
    const a = px(S.start);
    const b = px(rangeEnd());
    const off = Math.abs(x - line);
    let reach = mouse ? 10 : 22;
    if (!knob && x >= a && x <= b) reach = Math.min(reach, Math.max(8, (b - a) / 3));
    if (off > reach) return false;
    if (!knob) return true;
    const mark = knob === "start" ? [a - 8, a] : [b, b + 8];
    return off <= Math.max(mark[0] - x, x - mark[1], 0) + 1;
  }
  function onZoomDown(e) {
    const bar = e.target.closest && e.target.closest(".mm-zoom");
    if (!bar || e.button !== 0 || zoomDrag || S.start == null) return;
    e.preventDefault();
    const part = e.target.closest("[data-z]");
    const box = () => bar.getBoundingClientRect();
    const timeAt = (x) => Z.from + ((x - box().left) / box().width) * Z.span;
    const x0 = e.clientX;
    const t0 = timeAt(x0);
    const line = onNowLine(x0 - box().left, box().width, e.pointerType === "mouse", part && part.dataset.z);
    const kind = line ? "now" : part ? part.dataset.z : t0 >= S.start && t0 <= rangeEnd() ? "both" : "view";
    const from0 = Z.from;
    const len = rangeEnd() - S.start;
    const held = t0 - (line ? now() : kind === "end" ? rangeEnd() : S.start); // keeps what is held where it was under the finger
    let resume = false;
    let x = x0;
    let moved = false;
    let last = 0;
    const edgeTime = () => (line ? nowAt : kind === "end" ? S.end : S.start);
    const apply = () => {
      if (kind === "view") {
        zoomSet(from0 - ((x - x0) / box().width) * Z.span, Z.span);
        return drawZoom();
      }
      const t = timeAt(x) - held;
      if (line) {
        nowAt = Math.max(Z.from, Math.min(Z.from + Z.span, t));
        drawZoom();
      } else if (kind === "both") {
        S.start = Math.max(0, Math.min(duration() - len, t));
        S.end = S.start + len;
        S.startSet = S.endSet = true;
        rangeChanged();
      } else {
        moveEdge(kind, t);
        rangeChanged();
      }
      if (Date.now() - last > 150) {
        last = Date.now();
        seek(edgeTime());
      }
    };
    const move = (ev) => {
      if (ev.pointerId !== e.pointerId) return;
      if (S.start == null) return render(); // emptied meanwhile: render() ends the drag
      x = ev.clientX;
      if (!moved && Math.abs(x - x0) < 4) return;
      if (!moved && kind !== "view") {
        const p = vjs();
        resume = line && S.previewTo == null && !(p ? p.paused() : !videoEl() || videoEl().paused);
        S.previewTo = null;
        pause();
      }
      moved = true;
      ev.preventDefault();
      apply();
    };
    // held near an end of the bar, the view moves on
    const scroll = setInterval(() => {
      if (!moved || kind === "view" || S.start == null) return;
      const r = box();
      const near = Math.min(24, r.width / 8);
      const over = x < r.left + near ? (x - r.left - near) / near : x > r.right - near ? (x - r.right + near) / near : 0;
      if (!over || over * (x - x0) <= 0) return; // only towards that side: what is picked up there stays put
      const was = Z.from;
      zoomSet(Z.from + Math.max(-1.5, Math.min(1.5, over)) * Z.span * 0.02, Z.span);
      if (Z.from !== was) apply();
    }, 50);
    const stop = () => {
      clearInterval(scroll);
      window.removeEventListener("pointermove", move, true);
      window.removeEventListener("pointerup", up, true);
      window.removeEventListener("pointercancel", up, true);
      zoomDrag = null;
      nowAt = null;
    };
    const up = (ev) => {
      if (ev.pointerId !== e.pointerId) return;
      const again = zoomDrag && zoomDrag.render;
      const to = edgeTime();
      stop();
      if (S.start == null) return render();
      if (kind !== "view" && moved) seek(to);
      else if (!moved && kind !== "start" && kind !== "end" && ev.type === "pointerup") seek(clamp(timeAt(x0)));
      if (resume) play();
      if (again) render();
      else drawZoom();
      if (kind === "start" || kind === "end") {
        const h = root && root.querySelector(".mm-zh-" + kind);
        if (h) h.focus({ preventScroll: true }); // ← / → go on from here
      }
    };
    zoomDrag = { stop, render: false };
    if (kind === "start" || kind === "end") S.edge = kind;
    drawZoom();
    window.addEventListener("pointermove", move, true);
    window.addEventListener("pointerup", up, true);
    window.addEventListener("pointercancel", up, true);
  }

  // ---------- Actions ----------
  function act(a) {
    if (a === "start") setStart(now());
    else if (a === "end") setEnd(now());
    else if (a === "save") save();
  }

  // render() makes the panel's fields anew: keep the cursor where the user is typing (a key would be a shortcut else)
  function renderKeepFocus() {
    const el = document.activeElement;
    const cls = root && root.contains(el) && ["mm-title", "mm-search"].find((c) => el.classList.contains(c));
    const at = cls ? [el.selectionStart, el.selectionEnd] : null;
    render();
    const again = cls && root && root.querySelector("." + cls);
    if (!again) return;
    again.focus({ preventScroll: true });
    again.setSelectionRange(at[0], at[1]);
  }
  async function save() {
    if (S.saving) return;
    S.open = true;
    if (S.start == null) {
      render();
      return setStatus("Set a start first", "err");
    }
    const tag = tags && tags.find((t) => t.id === S.tagId);
    if (!tag) {
      if (S.view !== "main") S.view = "main";
      render();
      return setStatus("Pick a primary tag", "err");
    }
    const ti = root && root.querySelector(".mm-title");
    if (ti) S.title = ti.value;
    const title = (S.title || "").trim() || tag.name;
    const from = Math.min(S.start, S.end != null ? S.end : S.start);
    const to = S.end != null && Math.abs(S.end - S.start) > 0.05 ? Math.max(S.start, S.end) : null;
    // What is being saved. Saving takes a moment: the user may go on to another scene or start the next range meanwhile
    const sent = { scene: S.scene, start: S.start, end: S.end, title: S.title };
    S.saving = true;
    render();
    setStatus("Saving…");
    try {
      const d = await gql(
        `mutation($input: SceneMarkerCreateInput!) { sceneMarkerCreate(input: $input) { id } }`,
        { input: { scene_id: sent.scene, title, seconds: round(from), end_seconds: to != null ? round(to) : null, primary_tag_id: tag.id, tag_ids: [] } }
      );
      const id = d.sceneMarkerCreate.id;
      tag.markers++;
      sortTags();
      let msg = `Saved “${title}” ${fmt(from)}${to != null ? "–" + fmt(to) : ""}`;
      if (!cfg.skipGenerate) {
        try {
          const g = await generateOptions();
          const run = (which) =>
            gql(`mutation($input: GenerateMetadataInput!) { metadataGenerate(input: $input) }`, {
              input: Object.assign(which, { overwrite: false }, g),
            });
          // only this marker; a Stash without markerIDs gets the scene (its markers that lack files)
          await run({ markerIDs: [id] }).catch((e) => (/markerIDs/.test(e.message) ? run({ sceneIDs: [sent.scene] }) : Promise.reject(e)));
          msg += " · generating";
        } catch (e) {
          console.warn(LOG, "generate", e);
          msg += " · preview not started: " + e.message;
        }
      }
      // empty only what was saved, not what was entered since
      if (S.scene === sent.scene) {
        if (S.start === sent.start && S.end === sent.end) {
          S.start = S.end = null;
          S.startSet = S.endSet = false;
        }
        if (S.title === sent.title) S.title = "";
      }
      S.saving = false;
      renderKeepFocus();
      setStatus(msg, "ok");
      refreshStash();
    } catch (e) {
      S.saving = false;
      renderKeepFocus();
      setStatus("Not saved: " + e.message, "err");
    }
  }
  const round = (t) => Math.round(t * 1000) / 1000;

  // The scene page reads its markers through Stash's own client: ask it to read the scene again
  function refreshStash() {
    try {
      const svc = window.PluginApi && window.PluginApi.utils && window.PluginApi.utils.StashService;
      const client = svc && svc.getClient && svc.getClient();
      if (client && client.refetchQueries) client.refetchQueries({ include: ["FindScene"] });
    } catch (e) {
      console.warn(LOG, "refresh", e);
    }
  }

  function preview() {
    if (S.start == null) return;
    S.previewTo = S.end != null && S.end > S.start ? S.end : null;
    seek(S.start);
    play();
  }

  // ---------- Panel events ----------
  document.addEventListener("click", (e) => {
    if (S.mcMenu && !(e.target.closest && e.target.closest(".mm-mcwrap"))) {
      S.mcMenu = false;
      render();
    }
  });
  function onPanelClick(e) {
    const chip = e.target.closest(".mm-chip");
    if (chip) {
      const id = chip.dataset.tag;
      if (S.view === "ignore") {
        const set = new Set(cfg.ignoredTags);
        set.has(id) ? set.delete(id) : set.add(id);
        saveConfig({ ignoredTags: JSON.stringify([...set]) }).catch((er) => setStatus("Not saved: " + er.message, "err"));
        if (set.has(id) && S.tagId === id) S.tagId = null;
      } else {
        S.tagId = S.tagId === id ? null : id;
        const ti = root.querySelector(".mm-title");
        if (ti) S.title = ti.value;
      }
      return render();
    }
    const b = e.target.closest("[data-a]");
    if (!b) return;
    const a = b.dataset.a;
    if (a === "open") {
      S.open = true;
      loadTags().then(render, (er) => setStatus("Tags not loaded: " + er.message, "err"));
      return render();
    }
    if (a === "close") {
      S.open = false;
      return render();
    }
    if (a === "start" || a === "end") return act(a);
    if (a === "save") return save();
    if (a === "clear") return clearRange();
    if (a === "preview") return preview();
    if (a === "settings") {
      S.view = "settings";
      setStatus("");
      return render();
    }
    if (a === "back") {
      S.view = "main";
      S.capture = null;
      setStatus("");
      return render();
    }
    if (a === "ignore") {
      S.view = "ignore";
      S.search = "";
      return render();
    }
    if (a === "ignore-done") {
      S.view = "settings";
      S.search = "";
      return render();
    }
    if (a === "capture") {
      S.capture = S.capture === b.dataset.k ? null : b.dataset.k;
      return render();
    }
    if (a === "tools") {
      S.tools = !S.tools;
      if (root.querySelector(".mm-title")) S.title = root.querySelector(".mm-title").value;
      return render();
    }
    if (a === "nudge") return nudge(Number(b.dataset.d));
    if (a === "edge") {
      S.edge = S.edge === "start" ? "end" : "start";
      const t = S.edge === "start" ? S.start : rangeEnd();
      if (t < Z.from || t > Z.from + Z.span) zoomSet(t - Z.span / 2, Z.span);
      return drawZoom();
    }
    if (a === "zoom-in") return zoomBy(0.5);
    if (a === "zoom-out") return zoomBy(2);
    if (a === "zoom-fit") {
      zoomFit();
      return drawZoom();
    }
    if (a === "mc-menu") {
      if (!S.mcMenu) return openMcMenu();
      S.mcMenu = false;
      return render();
    }
    if (a === "mc-go") {
      S.mcMenu = false;
      if (!e.ctrlKey && !e.metaKey && !e.shiftKey) keepDraft(); // with those it opens elsewhere and this page stays
      setTimeout(render, 0); // after the browser has followed the link
      return;
    }
    if (a === "reset-pos") {
      resetPos();
      return setStatus("Back in the corner", "ok");
    }
    if (a === "reload-tags") {
      setStatus("Reading tags…");
      return loadTags(true).then(
        () => setStatus(tags.length + " tags", "ok"),
        (er) => setStatus("Tags not loaded: " + er.message, "err")
      );
    }
  }
  let mcUrlTimer = 0;
  function onPanelInput(e) {
    const t = e.target;
    if (t.classList.contains("mm-search")) {
      S.search = t.value;
      const box = root.querySelector(".mm-chips");
      if (box) box.innerHTML = chipsHtml();
    } else if (t.classList.contains("mm-title")) {
      S.title = t.value;
    } else if (t.classList.contains("mm-len")) {
      const n = Number(t.value);
      if (n > 0) saveConfig({ defaultLength: n }).catch((er) => setStatus("Not saved: " + er.message, "err"));
    } else if (t.classList.contains("mm-mcon")) {
      saveConfig({ mcButton: t.checked }).then(render, (er) => setStatus("Not saved: " + er.message, "err"));
    } else if (t.classList.contains("mm-mcurl")) {
      // saved once typing stops: a save per key could arrive out of order and leave half an address
      mcBase = null;
      cfg.mcUrl = t.value.trim();
      const url = cfg.mcUrl;
      clearTimeout(mcUrlTimer);
      mcUrlTimer = setTimeout(() => {
        saveConfig({ mcUrl: url }).catch((er) => setStatus("Not saved: " + er.message, "err"));
      }, 400);
    } else if (t.classList.contains("mm-gen")) {
      saveConfig({ skipGenerate: !t.checked }).catch((er) => setStatus("Not saved: " + er.message, "err"));
    }
  }
  // Enter in the title saves; Esc leaves the field (so the player's keys work again)
  function onPanelKey(e) {
    if (!e.target.classList) return;
    if (e.target.classList.contains("mm-title") && e.key === "Enter") {
      e.preventDefault();
      save();
    } else if (e.key === "Escape" && (e.target.classList.contains("mm-title") || e.target.classList.contains("mm-search"))) {
      e.target.blur();
    }
  }

  // ---------- Global shortcuts ----------
  const typing = (el) =>
    el && (el.isContentEditable || /^(INPUT|TEXTAREA|SELECT)$/.test(el.tagName)) && !(el.type === "checkbox" || el.type === "button");

  function setCapture(combo) {
    const k = S.capture;
    S.capture = null;
    if (combo === null) return render();
    // a shortcut used by another action moves here
    const patch = { [k]: combo };
    ["keyStart", "keyEnd", "keySave"].forEach((o) => {
      if (o !== k && cfg[o] === combo) patch[o] = "";
    });
    saveConfig(patch).then(
      () => setStatus("Shortcut saved", "ok"),
      (er) => setStatus("Not saved: " + er.message, "err")
    );
    render();
  }

  function onKey(e) {
    if (!root) return;
    if (S.capture) {
      if (isModifier(e.code)) return;
      e.preventDefault();
      e.stopImmediatePropagation();
      if (e.code === "Escape") return setCapture(null);
      if (e.code === "Backspace") return setCapture("");
      return setCapture(comboOfKey(e));
    }
    if (typing(e.target)) return;
    const knob = e.target.closest && e.target.closest(".mm-zh");
    if (knob && (e.code === "ArrowLeft" || e.code === "ArrowRight") && !e.ctrlKey && !e.altKey && !e.metaKey) {
      e.preventDefault();
      e.stopImmediatePropagation();
      S.edge = knob.dataset.z;
      return nudge((e.code === "ArrowLeft" ? -1 : 1) * (e.shiftKey ? 1 : 0.1));
    }
    const a = actionFor(comboOfKey(e));
    if (!a) {
      if (e.code === "Escape" && S.open && S.start != null) clearRange();
      return;
    }
    e.preventDefault();
    e.stopImmediatePropagation(); // Stash's own keys must not act on it too
    act(a);
  }

  // Mouse buttons: act on the press; the release and auxclick are swallowed too, so the side buttons don't go
  // back or forward in the browser and the middle button doesn't scroll or open a link
  function onMouse(e) {
    if (!root || !MOUSE_OK.includes(e.button)) return;
    const combo = "mouse:" + e.button;
    if (S.capture) {
      if (e.type === "mousedown") {
        e.preventDefault();
        e.stopImmediatePropagation();
        setCapture(combo);
      } else {
        e.preventDefault();
      }
      return;
    }
    const a = actionFor(combo);
    if (!a) return;
    e.preventDefault();
    e.stopImmediatePropagation();
    if (e.type === "mousedown") act(a);
  }

  // ---------- Preview stop, page changes ----------
  function tick() {
    if (S.previewTo != null && now() >= S.previewTo) {
      S.previewTo = null;
      pause();
    }
    drawNow();
  }
  setInterval(tick, 100);

  let ready = null;
  async function check() {
    const id = sceneId();
    if (!id) {
      if (root) unmount();
      S.scene = null;
      return;
    }
    if (!playerEl()) return; // the player comes a moment after the page
    const other = S.scene !== id;
    if (other) {
      Z.span = 0;
      S.scene = id;
      S.start = S.end = null;
      S.startSet = S.endSet = false;
      S.title = "";
      S.previewTo = null;
      status = { text: "", kind: "" };
      takeDraft();
    }
    if (!ready) ready = loadConfig().catch((e) => console.warn(LOG, "settings", e));
    await ready;
    mount();
    place();
    if (other) render(); // the panel may still show the scene before
    else if (S.open && S.view === "main" && S.start != null && duration() && !root.querySelector(".mm-zoom")) renderKeepFocus(); // a kept draft: the video's length was not known yet
    else drawRange();
  }
  setInterval(check, 1000);
  if (window.PluginApi && window.PluginApi.Event && window.PluginApi.Event.addEventListener) {
    window.PluginApi.Event.addEventListener("stash:location", () => setTimeout(check, 50));
  }
  window.addEventListener("keydown", onKey, true);
  ["mousedown", "mouseup", "auxclick"].forEach((ev) => window.addEventListener(ev, onMouse, true));
  document.addEventListener("fullscreenchange", () => {
    place();
    render();
  });
  // Tags only matter once the panel is open or a shortcut is used: read them in the background after the first mount
  setTimeout(() => {
    if (sceneId()) loadTags().then(() => root && render(), () => {});
  }, 1500);

  // ---------- Icons (Tabler, MIT) ----------
  const svg = (d) =>
    `<svg viewBox="0 0 24 24" width="16" height="16" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">${d}</svg>`;
  const ICON_MARK = svg('<path d="M15 4v16l-3-3-3 3V4z"/>');
  const ICON_GEAR = svg('<path d="M10.325 4.317c.426-1.756 2.924-1.756 3.35 0a1.724 1.724 0 0 0 2.573 1.066c1.543-.94 3.31.826 2.37 2.37a1.724 1.724 0 0 0 1.065 2.572c1.756.426 1.756 2.924 0 3.35a1.724 1.724 0 0 0-1.066 2.573c.94 1.543-.826 3.31-2.37 2.37a1.724 1.724 0 0 0-2.572 1.065c-.426 1.756-2.924 1.756-3.35 0a1.724 1.724 0 0 0-2.573-1.066c-1.543.94-3.31-.826-2.37-2.37a1.724 1.724 0 0 0-1.065-2.572c-1.756-.426-1.756-2.924 0-3.35a1.724 1.724 0 0 0 1.066-2.573c-.94-1.543.826-3.31 2.37-2.37 1 .608 2.296.07 2.572-1.065z"/><circle cx="12" cy="12" r="3"/>');
  const ICON_X = svg('<path d="M18 6 6 18M6 6l12 12"/>');
  const ICON_CHECK = svg('<path d="m5 12 5 5L20 7"/>');
  const ICON_PLAY = svg('<path d="M7 4v16l13-8z"/>');
  const ICON_DOWN = svg('<path d="m6 9 6 6 6-6"/>');
})();
