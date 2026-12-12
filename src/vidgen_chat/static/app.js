// vidgen chat UI. Vanilla JS, no build step. Talks to /auth, /api (core) and /chat/api (this plugin).
"use strict";

const $ = (sel) => document.querySelector(sel);
const state = { user: null, projects: [], project: null, conversations: [], conversation: null, lastId: 0, stream: null };

// ---------------------------------------------------------------- helpers

function h(tag, attrs = {}, ...children) {
  const el = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs)) {
    if (v == null || v === false) continue;
    if (k.startsWith("on")) el.addEventListener(k.slice(2), v);
    else if (k === "class") el.className = v;
    else el.setAttribute(k, v === true ? "" : v);
  }
  for (const c of children.flat()) if (c != null) el.append(c instanceof Node ? c : String(c));
  return el;
}

async function api(method, path, body) {
  const res = await fetch(path, {
    method, credentials: "same-origin",
    headers: body ? { "Content-Type": "application/json" } : {},
    body: body ? JSON.stringify(body) : undefined,
  });
  if (res.status === 401) { showLogin(); throw new Error("not signed in"); }
  const data = res.status === 204 ? null : await res.json().catch(() => null);
  if (!res.ok) throw new Error((data && (typeof data.detail === "string" ? data.detail : JSON.stringify(data.detail))) || res.statusText);
  return data;
}

const mediaUrl = (m) => (m ? `/api/media/${m.id}` : null);
const isVideo = (m) => m && m.mime_type.startsWith("video/");
const isImage = (m) => m && m.mime_type.startsWith("image/");
const money = (x) => (x == null ? "?" : `$${Number(x).toFixed(2)}`);

// ---------------------------------------------------------------- auth

function showLogin() {
  $("#app").classList.add("hidden");
  $("#login").classList.remove("hidden");
}

$("#login-form").addEventListener("submit", async (ev) => {
  ev.preventDefault();
  const f = new FormData(ev.target);
  try {
    state.user = await api("POST", "/auth/login", { email: f.get("email"), display_name: f.get("display_name") || "" });
    await enterApp();
  } catch (e) { $("#login-error").textContent = e.message; }
});

$("#logout").addEventListener("click", async () => {
  await api("POST", "/auth/logout");
  closeStream();
  state.user = null;
  showLogin();
});

async function enterApp() {
  $("#login").classList.add("hidden");
  $("#app").classList.remove("hidden");
  $("#whoami").textContent = state.user.email;
  await Promise.all([loadModels(), loadProjects()]);
}

// ---------------------------------------------------------------- projects

async function loadModels() {
  const models = await api("GET", "/api/models");
  for (const [kind, sel] of [["image", "image_model"], ["video", "video_model"]]) {
    const select = $(`#project-form [name=${sel}]`);
    select.replaceChildren(h("option", { value: "" }, "Default"),
      ...models.filter((m) => m.kind === kind).map((m) => {
        const price = kind === "video" ? `${money(m.cost_per_second)}/s` : `${money(m.cost_per_image)}/image`;
        return h("option", { value: m.model_id }, `${m.display_name} (${price}${m.native_audio ? ", audio" : ""})`);
      }));
  }
}

async function loadProjects() {
  state.projects = await api("GET", "/api/projects");
  $("#projects").replaceChildren(...state.projects.map((p) =>
    h("li", { class: state.project && p.id === state.project.id ? "active" : "", onclick: () => selectProject(p) }, p.name)));
  if (!state.projects.length) $("#new-project").open = true;
}

$("#project-form").addEventListener("submit", async (ev) => {
  ev.preventDefault();
  const f = new FormData(ev.target);
  try {
    const project = await api("POST", "/api/projects", {
      name: f.get("name"),
      auto_approve: f.get("auto_approve") === "on",
      render_settings: {
        aspect_ratio: f.get("aspect_ratio"), resolution: f.get("resolution"),
        generate_audio: f.get("generate_audio") === "on",
        image_model: f.get("image_model") || null, video_model: f.get("video_model") || null,
      },
      style_guide: { visual_style: f.get("visual_style") || "" },
    });
    ev.target.reset();
    $("#project-error").textContent = "";
    $("#new-project").open = false;
    await loadProjects();
    await selectProject(project);
  } catch (e) { $("#project-error").textContent = e.message; }
});

async function selectProject(p) {
  state.project = p;
  await loadProjects();
  $("#conversations-block").classList.remove("hidden");
  await loadConversations();
  if (state.conversations.length) await selectConversation(state.conversations[0]);
  else clearChat();
}

// ---------------------------------------------------------------- conversations

async function loadConversations() {
  state.conversations = await api("GET", `/chat/api/conversations?project_id=${state.project.id}`);
  $("#conversations").replaceChildren(...state.conversations.map((c) =>
    h("li", { class: state.conversation && c.id === state.conversation.id ? "active" : "", onclick: () => selectConversation(c) }, c.title)));
}

$("#new-conversation").addEventListener("click", async () => {
  const c = await api("POST", "/chat/api/conversations", { project_id: state.project.id });
  await loadConversations();
  await selectConversation(c);
});

function clearChat() {
  closeStream();
  state.conversation = null;
  $("#messages").classList.add("hidden");
  $("#composer").classList.add("hidden");
  $("#empty").classList.remove("hidden");
}

async function selectConversation(c) {
  closeStream();
  state.conversation = c;
  state.lastId = 0;
  await loadConversations();
  $("#empty").classList.add("hidden");
  $("#messages").classList.remove("hidden");
  $("#composer").classList.remove("hidden");
  $("#messages").replaceChildren();
  const msgs = await api("GET", `/chat/api/conversations/${c.id}/messages`);
  msgs.forEach(appendMessage);
  openStream();
}

function openStream() {
  const c = state.conversation;
  state.stream = new EventSource(`/chat/api/conversations/${c.id}/stream?after=${state.lastId}`);
  state.stream.onmessage = (ev) => {
    if (!state.conversation || state.conversation.id !== c.id) return;
    appendMessage(JSON.parse(ev.data));
  };
}

function closeStream() {
  if (state.stream) state.stream.close();
  state.stream = null;
}

$("#composer").addEventListener("submit", async (ev) => {
  ev.preventDefault();
  const ta = ev.target.content;
  const content = ta.value.trim();
  if (!content) return;
  ta.value = "";
  const button = ev.target.querySelector("button");
  button.disabled = true;
  try {
    const msgs = await api("POST", `/chat/api/conversations/${state.conversation.id}/messages`, { content });
    msgs.forEach(appendMessage);
    await loadConversations(); // the title changes on the first message
  } catch (e) {
    appendMessage({ id: state.lastId, role: "assistant", content: `Error: ${e.message}`, refs: [] }, true);
  } finally { button.disabled = false; }
});

$("#composer textarea").addEventListener("keydown", (ev) => {
  if (ev.key === "Enter" && !ev.shiftKey) { ev.preventDefault(); $("#composer").requestSubmit(); }
});

// ---------------------------------------------------------------- messages

function appendMessage(m, force = false) {
  if (!force && m.id <= state.lastId) return; // the stream and the POST response can both deliver a message
  state.lastId = Math.max(state.lastId, m.id);
  const ref = (type) => (m.refs.find((r) => r.type === type) || {}).id;
  const el = h("div", { class: `msg ${m.role}` }, m.content);
  if (m.role === "event" && ref("review")) {
    el.classList.add("has-card");
    el.append(h("div", { class: "review-card" }, "Loading…"));
    renderReview(el.lastChild, ref("review"), ref("screenplay"));
  } else if (m.role === "event" && ref("video")) {
    el.classList.add("has-card");
    el.append(h("div", { class: "review-card" }, "Loading…"));
    renderFinal(el.lastChild, ref("video"));
  } else if (m.role === "event" && ref("pipeline_run") && /went wrong/.test(m.content)) {
    el.append(h("div", { class: "actions" }, h("button", { class: "secondary", onclick: async (ev) => {
      ev.target.disabled = true;
      try { await api("POST", `/api/runs/${ref("pipeline_run")}/retry`); ev.target.textContent = "Retrying…"; }
      catch (e) { ev.target.textContent = e.message; }
    } }, "Retry")));
  }
  const box = $("#messages");
  const atBottom = box.scrollHeight - box.scrollTop - box.clientHeight < 80;
  box.append(el);
  if (atBottom || m.role === "user") box.scrollTop = box.scrollHeight;
}

// ---------------------------------------------------------------- review cards

const REVIEW_TITLES = { screenplay: "Screenplay", designs: "Characters, props & locations", keyframes: "Storyboard", final: "Final video" };
const DESIGN_KINDS = [["character", "characters"], ["prop", "props"], ["location", "locations"]];

async function renderReview(box, review, screenplayId) {
  const sp = await api("GET", `/api/screenplays/${screenplayId}`);
  const open = sp.review === review;  // the same review can open again after "request changes": only the live card acts
  const refresh = () => renderReview(box, review, screenplayId);
  const body = { screenplay: screenplayBody, designs: designsBody, keyframes: keyframesBody, final: finalBody }[review](sp, open, refresh);
  box.replaceChildren(
    h("h3", {}, REVIEW_TITLES[review], h("span", { class: `badge ${open ? "pending" : "approved"}` }, open ? "waiting for you" : "done")),
    sp.title ? h("div", {}, h("strong", {}, sp.title), sp.logline ? ` — ${sp.logline}` : "") : null,
    body,
    open ? decisionActions(sp, review, refresh) : null,
  );
}

function decisionActions(sp, review, refresh) {
  const ta = h("textarea", { rows: 2, placeholder: "What should change?" });
  const err = h("p", { class: "error" });
  const act = (path, payload) => async (ev) => {
    ev.target.disabled = true;
    try { await api("POST", `/api/screenplays/${sp.id}/${path}`, payload()); await refresh(); }
    catch (e) { err.textContent = e.message; ev.target.disabled = false; }
  };
  const est = sp.run && sp.run.est_cost != null && review !== "final" ? ` (est. ${money(sp.run.est_cost)} left)` : "";
  const buttons = [
    h("button", { onclick: act("approve", () => ({})) }, `Approve${est}`),
    ta,
    h("button", { class: "secondary", onclick: act("request-changes", () => ({ comment: ta.value.trim() || "Please revise." })) }, "Request changes"),
  ];
  if (sp.parent_id && sp.run) {  // a change to a finished video can be dropped; the video stays as it was
    buttons.push(h("button", { class: "secondary", onclick: async (ev) => {
      ev.target.disabled = true;
      try { await api("POST", `/api/runs/${sp.run.id}/cancel`); await refresh(); } catch (e) { err.textContent = e.message; }
    } }, "Cancel this change"));
  }
  return h("div", {}, h("div", { class: "actions" }, ...buttons), err);
}

function editable(text, save, open) {
  const view = h("div", {}, text);
  if (!open) return view;
  const wrap = h("div", {}, view);
  const edit = h("button", { class: "link", onclick: () => {
    const ta = h("textarea", { rows: 3 }, text);
    const err = h("p", { class: "error" });
    wrap.replaceChildren(ta, h("div", { class: "actions" },
      h("button", { onclick: async () => { try { await save(ta.value.trim()); } catch (e) { err.textContent = e.message; } } }, "Save"),
      h("button", { class: "secondary", onclick: () => wrap.replaceChildren(view, edit) }, "Cancel")), err);
  } }, "Edit");
  wrap.append(edit);
  return wrap;
}

function changePlan(sp) {
  if (!sp.change_plan) return null;
  const plan = sp.change_plan.plan, work = sp.change_plan.work || {};
  const details = [
    ...plan.shot_edits.map((e) => `Shot ${e.shot_number}: ${e.description}`),
    ...plan.design_edits.map((e) => `${e.key}: ${e.description}`),
    ...plan.frame_redos.map((f) => `Frame ${f.position}: ${f.note}`),
    ...plan.clip_redos.map((c) => `Shot ${c.shot_number} motion: ${c.note}`),
  ];
  return h("div", { class: "shot" },
    h("p", {}, h("em", {}, `“${sp.request}”`), " — ", plan.summary),
    h("p", { class: "muted" }, `Redoes ${work.designs || 0} design image(s), ${work.keyframes || 0} frame(s) and ${work.clips || 0} of ${sp.shots.length} clip(s); the rest is reused.`),
    details.length ? h("details", {}, h("summary", {}, "Exact edits"), h("ul", {}, ...details.map((d) => h("li", {}, d)))) : null);
}

function screenplayBody(sp, open, refresh) {
  const cast = (s) => [
    s.location ? `📍 ${s.location.name}` : null,
    ...s.characters.map((c) => `👤 ${c.name}${c.note ? ` (${c.note})` : ""}`),
    ...s.props.map((p) => `🔑 ${p.name}${p.note ? ` (${p.note})` : ""}`),
  ].filter(Boolean).join(" · ");
  return h("div", {},
    changePlan(sp),
    sp.synopsis ? h("p", { class: "muted" }, sp.synopsis) : null,
    ...sp.shots.map((s) => h("div", { class: "shot" },
      h("div", { class: "meta" }, `Shot ${s.position + 1} · ${s.duration_s}s · ${s.label}`),
      editable(s.description, async (text) => { await api("PATCH", `/api/shots/${s.id}`, { description: text }); await refresh(); }, open),
      h("div", { class: "muted" }, `Camera: ${s.camera} · Lighting: ${s.lighting}`),
      cast(s) ? h("div", { class: "muted" }, cast(s)) : null)),
    ...DESIGN_KINDS.flatMap(([kind, list]) => sp[list].length ? [
      h("h4", {}, list[0].toUpperCase() + list.slice(1)),
      ...sp[list].map((d) => h("div", { class: "shot" },
        h("div", { class: "meta" }, d.name),
        editable(d.description, async (text) => { await api("PATCH", `/api/${kind}s/${d.id}`, { description: text }); await refresh(); }, open))),
    ] : []));
}

function designsBody(sp, open) {
  return h("div", { class: "grid" }, ...DESIGN_KINDS.flatMap(([kind, list]) => sp[list].map((d) => {
    const note = h("input", { placeholder: "What to change (optional)" });
    return h("div", { class: "tile" },
      isImage(d.image) ? h("img", { src: mediaUrl(d.image), alt: d.name }) : h("img", { alt: "" }),
      h("div", { class: "body" }, h("strong", {}, d.name), h("span", { class: "muted" }, kind),
        open ? note : null,
        open ? h("button", { class: "secondary", onclick: async (ev) => {
          ev.target.disabled = true;
          await api("POST", `/api/${kind}s/${d.id}/regenerate`, { note: note.value.trim() || null });
          ev.target.textContent = "Redrawing… (a new review will follow)";
        } }, "Redo image") : null));
  })));
}

function keyframesBody(sp, open) {
  return h("div", {},
    h("div", { class: "grid" }, ...sp.keyframes.map((k) => {
      const note = h("input", { placeholder: "What to change (optional)" });
      return h("div", { class: "tile" },
        isImage(k.image) ? h("img", { src: mediaUrl(k.image), alt: `Frame ${k.position}` }) : h("img", { alt: "" }),
        h("div", { class: "body" }, h("strong", {}, `Frame ${k.position}`), h("span", { class: "muted" }, k.description),
          open ? note : null,
          open ? h("button", { class: "secondary", onclick: async (ev) => {
            ev.target.disabled = true;
            await api("POST", `/api/keyframes/${k.id}/regenerate`, { note: note.value.trim() || null });
            ev.target.textContent = "Redrawing… (a new review will follow)";
          } }, "Redo frame") : null));
    })));
}

function finalBody(sp, open) {
  const player = isVideo(sp.media) ? h("video", { class: "player", src: mediaUrl(sp.media), controls: true }) : animatic(sp);
  if (!open) return player;
  const shot = h("select", {}, ...sp.shots.map((s) => h("option", { value: s.id }, `Shot ${s.position + 1}`)));
  const note = h("input", { placeholder: "Motion note, e.g. slower, camera pushes in" });
  return h("div", {}, player, h("div", { class: "actions" }, shot, note,
    h("button", { class: "secondary", onclick: async (ev) => {
      ev.target.disabled = true;
      await api("POST", `/api/shots/${shot.value}/regenerate-clip`, { note: note.value.trim() || null });
      ev.target.textContent = "Re-animating… (a new review will follow)";
    } }, "Redo clip")));
}

async function renderFinal(box, screenplayId) {
  const sp = await api("GET", `/api/screenplays/${screenplayId}`);
  const parts = [h("h3", {}, sp.title || "Your video", h("span", { class: "badge approved" }, `v${sp.version}`)), finalBody(sp, false)];
  if (sp.parent_id) {
    const d = await api("GET", `/api/screenplays/${sp.id}/diff?against=${sp.parent_id}`);
    parts.push(h("p", { class: "muted" }, `Changed from v${d.base_version}: ${d.changed_shots} shot(s) re-made, ${d.reused_shots} reused.`),
      h("ul", {}, ...d.shots.filter((s) => s.change !== "unchanged").map((s) =>
        h("li", {}, `Shot ${s.position + 1} (${s.changed.join(", ")}): ${(s.after || s.before).description}`)),
        ...d.designs.map((e) => h("li", {}, `${e.name}: ${e.after_description || e.change}`))));
  }
  parts.push(h("p", { class: "muted" }, "Want something different? Just say it, e.g. “at 0:12 make it night” or “shot 2: she smiles”."));
  box.replaceChildren(...parts);
}

// Mock providers produce no real video; show the storyboard frames on the shot timeline instead.
function animatic(sp) {
  const frames = sp.shots.map((s) => ({ kf: sp.keyframes.find((k) => k.position === s.position), shot: s }))
    .filter((f) => f.kf && isImage(f.kf.image));
  if (!frames.length) return h("p", { class: "muted" }, "No preview available.");
  const img = h("img", { alt: "" });
  const caption = h("div", { class: "caption" });
  let i = 0;
  const show = () => {
    const f = frames[i % frames.length];
    img.src = mediaUrl(f.kf.image);
    caption.textContent = `Shot ${f.shot.position + 1}/${sp.shots.length} · ${f.shot.description}`;
    setTimeout(() => { i += 1; if (img.isConnected) show(); }, Math.min(f.shot.duration_s, 4) * 1000);
  };
  show();
  return h("div", {}, h("div", { class: "animatic" }, img, caption),
    h("p", { class: "muted" }, "Preview from storyboard frames (the mock provider makes no real video)."));
}

// ---------------------------------------------------------------- boot

(async () => {
  try {
    state.user = await api("GET", "/auth/me");
    await enterApp();
  } catch { showLogin(); }
})();
