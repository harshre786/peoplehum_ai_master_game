/* UI for the game. Uses the same /api/new and /api/turn endpoints the grader uses.
   All text is inserted with textContent, never innerHTML, so player or model text cannot inject markup. */
(() => {
  "use strict";
  const $ = (id) => document.getElementById(id);
  const store = {
    get(k) { try { return localStorage.getItem(k); } catch { return null; } },
    set(k, v) { try { localStorage.setItem(k, v); } catch { /* private mode */ } },
  };
  const newId = () => "web-" + Date.now().toString(36) + Math.random().toString(36).slice(2, 8);

  let sid = store.get("tidewatch.session") || newId();
  store.set("tidewatch.session", sid);
  let meta = { inventory_limit: 5, health_max: 10, examples: [] };
  let state = null, view = null, busy = false, previous = null;
  const history = [];
  let historyAt = 0;



  /* ---------- confetti (win) ---------- */
  function launchConfetti() {
    if (calm()) return;
    const canvas = $("confetti-canvas");
    if (!canvas) return;
    const ctx = canvas.getContext("2d");
    canvas.width = window.innerWidth;
    canvas.height = window.innerHeight;
    const colors = ["#e9b44c", "#7cc0b3", "#e08a7c", "#ffdf9e", "#f4c566", "#a3d9cf"];
    const pieces = Array.from({ length: 140 }, () => ({
      x: Math.random() * canvas.width,
      y: -20 - Math.random() * canvas.height * .5,
      w: 6 + Math.random() * 6, h: 8 + Math.random() * 8,
      vx: -1 + Math.random() * 2, vy: 2 + Math.random() * 3,
      rot: Math.random() * Math.PI, vr: -.1 + Math.random() * .2,
      c: colors[Math.floor(Math.random() * colors.length)],
    }));
    const t0 = performance.now();
    (function frame(t) {
      const el = t - t0;
      ctx.clearRect(0, 0, canvas.width, canvas.height);
      for (const p of pieces) {
        p.x += p.vx; p.y += p.vy; p.rot += p.vr;
        p.vx += Math.sin(t / 400 + p.y / 50) * .05;
        ctx.save();
        ctx.translate(p.x, p.y);
        ctx.rotate(p.rot);
        ctx.fillStyle = p.c;
        ctx.globalAlpha = Math.max(0, 1 - el / 6000);
        ctx.fillRect(-p.w / 2, -p.h / 2, p.w, p.h);
        ctx.restore();
      }
      if (el < 6000) requestAnimationFrame(frame);
      else ctx.clearRect(0, 0, canvas.width, canvas.height);
    })(t0);
  }


  /* ---------- helpers ---------- */
  function el(tag, props = {}, ...kids) {
    const node = document.createElement(tag);
    for (const [k, v] of Object.entries(props)) {
      if (v === undefined || v === null || v === false) continue;
      if (k === "class") node.className = v;
      else if (k === "text") node.textContent = v;
      else if (k.startsWith("on")) node.addEventListener(k.slice(2), v);
      else node.setAttribute(k, v === true ? "" : v);
    }
    node.append(...kids.filter(Boolean));
    return node;
  }

  async function api(path, body) {
    let res;
    try {
      res = await fetch(path, body ? { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) } : undefined);
    } catch {
      throw Object.assign(new Error("network"), { status: 0 });
    }
    const data = await res.json().catch(() => ({}));
    if (!res.ok) throw Object.assign(new Error(data.error || "request failed"), { status: res.status });
    return data;
  }

  function toast(msg) {
    const t = $("toast");
    t.textContent = msg;
    t.classList.add("show");
    clearTimeout(toast.timer);
    toast.timer = setTimeout(() => t.classList.remove("show"), 2600);
  }

  const calm = () => document.body.classList.contains("calm") || matchMedia("(prefers-reduced-motion: reduce)").matches;
  const scrollDown = () => { const s = $("story"); s.scrollTop = s.scrollHeight; };

  /* ---------- story ---------- */
  function narration(text, animate) {
    const box = el("div", { class: "narr" + (animate && !calm() ? " reveal" : "") });
    let n = 0;
    const total = text.split(/\s+/).length;
    const step = Math.min(28, 1600 / Math.max(total, 1));
    for (const para of text.split(/\n{2,}/)) {
      const p = el("p");
      if (animate && !calm()) {
        for (const word of para.split(/(\s+)/)) {
          if (!word.trim()) { p.append(word); continue; }
          const span = el("span", { text: word });
          span.style.animationDelay = `${Math.round(n++ * step)}ms`;
          p.append(span);
        }
      } else p.textContent = para;
      box.append(p);
    }
    box.addEventListener("click", () => box.classList.remove("reveal"));
    return box;
  }

  const pretty = (id) => String(id ?? "").replace(/_/g, " ");
  function actionTag(a) {
    const g = a.args || {};
    const what = [a.type === "trade" ? g.mode : a.type, pretty(g.item || g.direction || g.room || g.target || "")].join(" ").trim();
    return el("span", { class: "tag " + (a.valid ? "ok" : "no"), text: a.valid ? `✓ ${what}` : `✗ ${what} — ${pretty(a.reason)}` });
  }

  function addPlayer(text) {
    $("story").append(el("div", { class: "entry player" }, el("span", { text })));
    scrollDown();
  }

  function addNarrator(entry, animate = true) {
    const rejected = entry.rejected || (entry.actions || []).some((a) => !a.valid);
    const kind = entry.kind || "turn";
    const node = el("div", { class: ["entry", kind === "clarify" ? "clarify" : "", kind === "hint" ? "hint" : "", rejected ? "rejected" : "", rejected && (entry.actions || []).some((a) => a.valid) ? "partial" : ""].join(" ").trim() });
    if (kind === "clarify") node.append(el("p", { class: "kicker", text: "The storyteller asks — answer to continue" }));
    if (kind === "hint") node.append(el("p", { class: "kicker", text: "A whisper of advice" }));
    node.append(narration(entry.text, animate));
    if (entry.options && entry.options.length) {
      node.append(el("div", { class: "examples" }, ...entry.options.map((o) =>
        el("button", { type: "button", class: "chip", text: o, onclick: () => send(o) }))));
    }
    const acts = entry.actions || [];
    if (acts.length > 1 || rejected) node.append(el("div", { class: "tags" }, ...acts.map(actionTag)));
    $("story").append(node);
    scrollDown();
  }

  function addWelcome(text) {
    const [first, ...rest] = text.split("\n\n");
    $("story").append(el("div", { class: "entry welcome" },
      el("h2", { text: $("title").textContent }),
      narration(first, true),
      narration(rest.join("\n\n"), false),
      el("div", { class: "examples" }, el("small", { text: "Try one of these, or type anything you like:" }),
        ...meta.examples.map((c) => el("button", { type: "button", class: "chip", text: c, onclick: () => send(c) })))));
  }

  function renderTranscript(transcript) {
    $("story").replaceChildren();
    for (const e of transcript) {
      if (e.role === "player") addPlayer(e.text);
      else if (e.kind === "intro") addWelcome(e.text);
      else addNarrator(e, false);
    }
    addEnding();
    markAsking(transcript.length && transcript[transcript.length - 1].kind === "clarify");
    scrollDown();
  }

  function addEnding() {
    document.querySelector(".ending")?.remove();
    if (!state || state.status === "playing") return;
    const won = state.status === "won";
    $("story").append(el("div", { class: "entry ending" + (won ? "" : " lost") },
      el("h2", { text: won ? "🏆 Victory!" : "The adventure ends" }),
      el("p", { text: won ? "You won the game. Well played, adventurer!" : "You ran out of health. Try a different route." }),
      el("div", { class: "final" },
        el("span", { text: `📍 ${view.room_name}` }), el("span", { text: `❤️ ${state.health}` }),
        el("span", { text: `🪙 ${state.coins} coins` }), el("span", { text: `🎒 ${view.inventory.map((i) => i.name).join(", ") || "nothing"}` })),
      el("button", { type: "button", class: "primary", text: "New game", onclick: () => startNew() })));
    if (won) launchConfetti();
    scrollDown();
  }

  function markAsking(asking) {
    document.querySelector(".command-row").classList.toggle("asking", !!asking);
    $("input-label").textContent = asking ? "The storyteller is waiting for your answer" : "What do you do?";
  }

  /* ---------- state panel ---------- */
  function fill(text) {
    $("input").value = text;
    $("input").focus();
  }

  function chips(listId, items, empty) {
    $(listId).replaceChildren(...(items.length ? items.map((c) => el("li", {}, c)) : [el("li", { class: "empty", text: empty })]));
  }

  function renderState() {
    $("room-name").textContent = view.room_name;
    chips("exits", view.exits.map((e) => el("button", {
      type: "button", class: "chip" + (e.locked ? " locked" : ""), title: e.locked ? "Locked" : `To ${e.room_name}`,
      text: `${e.locked ? "🔒 " : ""}${e.direction}`, onclick: () => fill(`go ${e.direction}`),
    })), "No way out");
    chips("here", view.items.map((i) => el("button", {
      type: "button", class: "chip" + (i.portable ? "" : " fixture"), text: i.name,
      onclick: () => fill(i.portable ? `take the ${i.name}` : `look at the ${i.name}`),
    })), "Nothing of note");

    $("shop").hidden = !view.npc;
    if (view.npc) {
      $("shop-title").textContent = view.npc.name;
      $("stock").replaceChildren(...view.npc.stock.map((s) => el("li", {},
        el("span", { text: `${s.name} · ${s.price} coins` }),
        el("button", { type: "button", class: "chip", text: "Buy…", onclick: () => fill(`buy the ${s.name}`) }))));
    }

    const limit = view.inventory_limit;
    $("inv-count").textContent = `${view.inventory.length} / ${limit}`;
    const had = new Set(previous ? previous.inventory : state.inventory);
    $("inventory").replaceChildren(...Array.from({ length: limit }, (_, i) => {
      const item = view.inventory[i];
      if (!item) return el("li", { text: "empty" });
      return el("li", { class: "filled" + (had.has(item.id) ? "" : " new") }, el("span", { text: item.name }),
        el("button", { type: "button", text: "inspect", "aria-label": `Inspect ${item.name}`, onclick: () => fill(`look at the ${item.name}`) }));
    }));

    const max = view.health_max;
    const bar = $("health");
    if (bar.children.length !== max) bar.replaceChildren(...Array.from({ length: max }, () => el("i")));
    [...bar.children].forEach((pip, i) => pip.classList.toggle("on", i < state.health));
    bar.className = "health" + (state.health <= 3 ? " low" : state.health <= 6 ? " mid" : "");
    bar.setAttribute("aria-valuemax", max);
    bar.setAttribute("aria-valuenow", state.health);
    $("health-num").textContent = `${state.health} / ${max}`;
    if (previous && state.health < previous.health) restart(document.querySelector(".vitals"), "shake");

    $("coins").textContent = state.coins;
    if (previous && state.coins !== previous.coins) restart($("coins"), "bump");
    const st = $("status");
    st.textContent = state.status;
    st.className = "status " + state.status;
    document.body.classList.toggle("lit", state.status === "won" || !!state.flags.beacon_lit);

    const quick = ["look around", "what am I carrying?"];
    if (view.npc) quick.push(`ask ${view.npc.name.split(" ")[0]} what is for sale`);
    const open = view.exits.find((e) => !e.locked);
    if (open) quick.push(`go ${open.direction}`);
    $("quick").replaceChildren(...(state.status === "playing" ? quick : []).map((q) =>
      el("button", { type: "button", text: q, disabled: busy, onclick: () => send(q) })));
    setBusy(busy);
  }

  function restart(node, cls) {
    node.classList.remove(cls);
    void node.offsetWidth;
    node.classList.add(cls);
  }

  async function refresh() {
    const data = await api(`/api/view?session_id=${encodeURIComponent(sid)}`);
    previous = state;
    state = data.state;
    view = data.view;
    renderState();
    return data;
  }

  /* ---------- turns ---------- */
  let timer = null;
  function setBusy(on) {
    busy = on;
    const ended = state && state.status !== "playing";
    $("input").disabled = on || ended;
    $("send").disabled = on || ended;
    for (const b of document.querySelectorAll("#btn-hint, #btn-new, #btn-save, #btn-load, #quick button, .examples button")) b.disabled = on;
    $("btn-hint").disabled = on || ended;
    $("input").placeholder = ended ? "The game is over — start a new game" : "e.g. take the rope and head north";
  }

  function showThinking(on) {
    $("thinking").hidden = !on;
    clearInterval(timer);
    if (!on) return;
    const t0 = performance.now();
    $("elapsed").textContent = "0.0s";
    timer = setInterval(() => { $("elapsed").textContent = `${((performance.now() - t0) / 1000).toFixed(1)}s`; }, 100);
  }

  function showError(retry, status) {
    document.querySelector(".error-entry")?.remove();
    const msg = status === 0 ? "The game server can't be reached. Check that it's running, then try again."
      : "The storyteller lost their train of thought. Try again.";
    const node = el("div", { class: "entry error-entry" }, el("div", { class: "error-card", role: "alert" }, el("span", { text: msg }),
      el("button", { type: "button", class: "primary", text: "Retry", onclick: () => { node.remove(); retry(); } })));
    $("story").append(node);
    scrollDown();
  }

  async function send(text, isRetry = false) {
    text = text.trim();
    if (!text || busy || (state && state.status !== "playing")) return;
    document.querySelector(".error-entry")?.remove();
    if (!isRetry) { addPlayer(text); history.push(text); historyAt = history.length; }
    $("input").value = "";
    setBusy(true);
    showThinking(true);
    try {
      const res = await api("/api/turn", { session_id: sid, input: text });
      showThinking(false);
      // The side-panel view also carries UI-only extras (hint styling, clarification options).
      const last = (await refresh()).transcript.at(-1);
      const kind = res.needs_clarification ? "clarify" : last?.kind === "hint" ? "hint" : "turn";
      addNarrator({ text: res.narration, actions: res.actions, kind, options: res.needs_clarification ? last?.options : null }, true);
      markAsking(res.needs_clarification);
      addEnding();
    } catch (e) {
      showThinking(false);
      if (e.status === 404) { toast("That game no longer exists. Starting a new one."); busy = false; await startNew(true); return; }
      $("input").value = text;
      showError(() => send(text, true), e.status);
    } finally {
      showThinking(false);
      setBusy(false);
      refreshDebug();
      if (!$("input").disabled) $("input").focus();
    }
  }

  async function startNew(skipConfirm) {
    if (!skipConfirm && state && state.status === "playing" && $("story").querySelector(".player")) {
      $("dlg-confirm").showModal();
      return;
    }
    setBusy(true);
    try {
      await api("/api/new", { session_id: sid });
      state = null;
      previous = null;
      const data = await refresh();
      renderTranscript(data.transcript);
      $("story").scrollTop = 0;
    } catch (e) {
      showError(() => startNew(true), e.status);
    } finally {
      setBusy(false);
      refreshDebug();
      $("input").focus();
    }
  }

  /* ---------- debug panel ---------- */
  const pre = (v) => el("pre", { text: typeof v === "string" ? v : JSON.stringify(v, null, 2) });
  const section = (title, ...kids) => [el("h4", { text: title }), ...kids];
  const fold = (title, body) => el("details", {}, el("summary", { text: title }), el("div", { class: "body" }, body));

  async function refreshDebug() {
    if ($("debug").hidden) return;
    let turns = [];
    try { turns = (await api(`/api/debug?session_id=${encodeURIComponent(sid)}`)).turns; } catch { return; }
    const list = $("debug-list");
    if (!turns.length) { list.replaceChildren(el("p", { class: "debug-note", text: "No turns yet." })); return; }
    list.replaceChildren(...turns.slice().reverse().map((t, i) => {
      const p = t.parser || {}, n = t.narrator || {};
      const body = el("div", { class: "body" });
      body.append(...section("Timings",
        pre(`parser model : ${p.model_ms ?? 0} ms\nnarrator model: ${n.model_ms ?? 0} ms\nrule engine  : ${t.engine_ms ?? 0} ms\ntotal        : ${t.total_ms ?? 0} ms`)));
      body.append(...section(`Parser — source: ${p.source || "n/a"}${p.prompt_chars ? `, prompt ${p.prompt_chars} chars` : ""}`));
      body.append(...section("Raw model output", pre(p.raw_outputs?.length ? p.raw_outputs.join("\n--- retry ---\n") : "(no model call)")));
      if (p.schema_errors?.length) body.append(...section("Schema errors", pre(p.schema_errors.join("\n"))));
      body.append(...section("Parsed actions", pre(p.raw_actions ?? [])));
      const rows = (t.results || t.actions || []).map((a) => el("tr", {},
        el("td", { text: a.type }), el("td", { text: JSON.stringify(a.args) }),
        el("td", {}, el("span", { class: "tag " + (a.valid ? "ok" : "no"), text: a.valid ? "accepted" : "rejected: " + a.reason }))));
      body.append(...section("Engine verdicts", rows.length
        ? el("table", {}, el("tr", {}, el("th", { text: "type" }), el("th", { text: "args" }), el("th", { text: "verdict" })), ...rows)
        : pre(t.clarification ? t.clarification : "(no actions run)")));
      if (t.narrator) {
        body.append(...section(`Narrator — source: ${n.source}`));
        if (n.raw_output) body.append(pre(n.raw_output));
        if (n.guard_problems?.length) body.append(...section("Truth guard rejected the model text", pre(n.guard_problems.join("\n"))));
      }
      if (t.error) body.append(...section("Error", pre(t.error)));
      if (t.violations) body.append(...section("Invariant violations", pre(t.violations)));
      if (p.prompt) body.append(fold("Parser prompt", pre(p.prompt.map((m) => `[${m.role}]\n${m.content}`).join("\n\n"))));
      if (n.prompt) body.append(fold("Narrator prompt", pre(n.prompt.map((m) => `[${m.role}]\n${m.content}`).join("\n\n"))));
      body.append(fold("State before → after", pre({ before: t.state_before, after: t.state_after })));
      return el("details", { open: i === 0 }, el("summary", { text: `#${t.turn} · ${t.input}` }), body);
    }));
  }

  function toggleDebug(on) {
    $("debug").hidden = !on;
    $("layout").classList.toggle("with-debug", on);
    $("btn-debug").setAttribute("aria-pressed", String(on));
    store.set("tidewatch.debug", on ? "1" : "0");
    refreshDebug();
  }

  /* ---------- save / load ---------- */
  async function openLoad() {
    const list = $("save-list");
    try {
      const { saves } = await api(`/api/saves?session_id=${encodeURIComponent(sid)}`);
      list.replaceChildren(...(saves.length ? saves.map((s) => el("li", {},
        el("div", {}, el("strong", { text: s.slot }),
          el("small", { text: `${pretty(s.room)} · turn ${s.turn} · health ${s.health} · ${s.coins} coins · ${new Date(s.created_at * 1000).toLocaleString()}` })),
        el("div", { class: "acts" },
          el("button", { type: "button", class: "primary", text: "Load", onclick: () => load(s.slot) }),
          el("button", { type: "button", text: "Delete", "aria-label": `Delete save ${s.slot}`, onclick: async () => {
            await api("/api/delete_save", { session_id: sid, slot: s.slot }); openLoad(); } }))))
        : [el("li", { class: "empty", text: "No saved games yet. Use Save first." })]));
      if (!$("dlg-load").open) $("dlg-load").showModal();
    } catch { toast("Couldn't read your saves. Try again."); }
  }

  async function load(slot) {
    try {
      await api("/api/load", { session_id: sid, slot });
      state = null;
      previous = null;
      const data = await refresh();
      renderTranscript(data.transcript);
      $("dlg-load").close();
      toast(`Loaded “${slot}”`);
      refreshDebug();
      $("input").focus();
    } catch { toast("That save couldn't be loaded."); }
  }

  /* ---------- wiring ---------- */
  $("form").addEventListener("submit", (e) => { e.preventDefault(); send($("input").value); });
  $("input").addEventListener("keydown", (e) => {
    if (e.key !== "ArrowUp" && e.key !== "ArrowDown") return;
    e.preventDefault();
    historyAt = Math.max(0, Math.min(history.length, historyAt + (e.key === "ArrowUp" ? -1 : 1)));
    $("input").value = history[historyAt] || "";
  });
  $("btn-new").addEventListener("click", () => startNew());
  $("confirm-yes").addEventListener("click", () => { $("dlg-confirm").close(); startNew(true); });
  $("btn-hint").addEventListener("click", () => send("hint"));
  $("btn-save").addEventListener("click", () => {
    $("slot").value = `${view.room_name.replace(/[^\w .-]/g, "")} turn ${$("story").querySelectorAll(".player").length}`.slice(0, 40);
    $("dlg-save").showModal();
    $("slot").select();
  });
  $("save-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    try {
      await api("/api/save", { session_id: sid, slot: $("slot").value });
      toast("Game saved");
    } catch { toast("Couldn't save. Use letters, numbers, spaces, dots or dashes."); }
    $("dlg-save").close();
  });
  $("btn-load").addEventListener("click", openLoad);
  for (const b of document.querySelectorAll("[data-close]")) b.addEventListener("click", () => b.closest("dialog").close());
  for (const d of document.querySelectorAll("dialog")) d.addEventListener("close", () => { if (!$("input").disabled) $("input").focus(); });
  $("btn-debug").addEventListener("click", () => toggleDebug($("debug").hidden));
  $("debug-close").addEventListener("click", () => { toggleDebug(false); $("input").focus(); });
  $("btn-calm").addEventListener("click", () => {
    const on = document.body.classList.toggle("calm");
    $("btn-calm").setAttribute("aria-pressed", String(on));
    store.set("tidewatch.calm", on ? "1" : "0");
  });
  document.addEventListener("keydown", (e) => {
    if (e.key === "Escape" && !$("debug").hidden && !document.querySelector("dialog[open]")) { toggleDebug(false); $("input").focus(); }
  });

  /* ---------- boot ---------- */
  async function boot() {
    if (store.get("tidewatch.calm") === "1") $("btn-calm").click();
    try {
      meta = await api("/api/meta");
      $("title").textContent = meta.title;
      document.title = meta.title;
      $("model-badge").textContent = meta.mock ? "Mock mode — no model" : meta.model;
      try {
        const data = await refresh();
        renderTranscript(data.transcript);
      } catch (e) {
        if (e.status !== 404) throw e;
        await startNew(true);
      }
      if (store.get("tidewatch.debug") === "1") toggleDebug(true);
      setBusy(false);
      $("input").focus();
    } catch (e) {
      showError(() => { $("story").replaceChildren(); boot(); }, e.status);
    }
  }
  boot();
})();
