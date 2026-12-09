const $ = (id) => document.getElementById(id);
const scrollArea = $("message-scroll-area");
const welcome = $("welcome-screen");
const list = $("message-list");
const input = $("chat-input");
const sendBtn = $("send-btn");
let history = [];
let pending = null; // AbortController of the answer being streamed

const escapeHtml = (s) =>
  s.replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
// Answers may quote document text, so only plain formatting survives: no forms, images or styles.
const SANITIZE = {
  FORBID_TAGS: ["form", "input", "button", "textarea", "select", "img", "picture", "video", "audio", "iframe", "style", "svg", "math"],
  FORBID_ATTR: ["style"],
};
// Remove citation markers like [1] or [2][3] (the sources are listed below each answer).
const stripCites = (text) => text.replace(/ ?\[\d+\](?:\s*\[\d+\])*/g, "");
const md = (raw) => {
  const text = stripCites(raw);
  return window.marked && window.DOMPurify ? DOMPurify.sanitize(marked.parse(text), SANITIZE) : `<p>${escapeHtml(text)}</p>`;
};
const ANSWER_TIMEOUT_MS = 90_000;
const SORRY = "Sorry, I couldn't get an answer just now. Please try again.";
const now = () => new Date().toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });
const scrollToBottom = () => (scrollArea.scrollTop = scrollArea.scrollHeight);

function el(tag, className, text) {
  const node = document.createElement(tag);
  node.className = className;
  if (text !== undefined) node.textContent = text;
  return node;
}
const timeStamp = () => el("span", "font-label text-label-sm text-light-on-surface-variant tabular-nums px-gutter-xs", now());

function addUserMessage(text) {
  const row = el("div", "flex flex-col items-end gap-gutter-xs");
  const bubble = el("article", "msg-bubble px-gutter-md py-gutter-sm rounded-lg rounded-tr-sm bg-light-primary text-light-on-primary shadow-sm text-body-md whitespace-pre-wrap", text);
  row.append(bubble, timeStamp());
  list.appendChild(row);
}

function addBotMessage() {
  const row = el("div", "flex items-start gap-gutter-sm");
  const avatar = el("div", "shrink-0 w-8 h-8 rounded-full bg-white border border-light-outline-variant p-0.5 mt-0.5");
  const img = el("img", "w-full h-full object-contain");
  img.src = "/static/logo.png";
  img.alt = "Assistant";
  avatar.appendChild(img);
  const column = el("div", "flex flex-col items-start gap-gutter-xs min-w-0 flex-1");
  const bubble = el("article", "msg-bubble px-gutter-md py-gutter-sm rounded-lg rounded-tl-sm bg-light-surface-container-low border border-light-outline-variant text-body-md");
  const content = el("div", "bot-markdown");
  content.innerHTML = '<span aria-label="Assistant is typing"><span class="typing-dot"></span><span class="typing-dot"></span><span class="typing-dot"></span></span>';
  bubble.appendChild(content);
  column.appendChild(bubble);
  row.append(avatar, column);
  list.appendChild(row);
  return { column, bubble, content };
}

function renderSources(bubble, sources) {
  if (!sources.length) return;
  const details = el("details", "mt-gutter-sm text-label-sm text-light-on-surface-variant");
  details.appendChild(el("summary", "cursor-pointer text-light-primary", `${sources.length} source${sources.length > 1 ? "s" : ""}`));
  for (const s of sources) {
    const item = el("div", "border-l-2 border-light-primary pl-gutter-sm mt-gutter-sm");
    item.append(
      el("b", "text-light-on-surface", `[${s.n}] ${s.source}`),
      el("p", "whitespace-pre-wrap max-h-32 overflow-auto", s.text)
    );
    details.appendChild(item);
  }
  bubble.appendChild(details);
}

function updateSendButton() {
  sendBtn.disabled = !input.value.trim() || pending !== null;
}

function resizeInput() {
  input.style.height = "auto";
  input.style.height = Math.min(input.scrollHeight + 2, 144) + "px";
  updateSendButton();
}

async function ask(question) {
  question = question.trim();
  if (!question || pending) return;
  const controller = (pending = new AbortController());

  welcome.hidden = true;
  list.hidden = false;
  input.value = "";
  resizeInput();
  addUserMessage(question);
  const { column, bubble, content } = addBotMessage();
  scrollToBottom();

  let answer = "";
  let sources = [];
  let finished = false;
  let timedOut = false;
  const timer = setTimeout(() => {
    timedOut = true;
    controller.abort();
  }, ANSWER_TIMEOUT_MS);
  try {
    const res = await fetch("/api/chat", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        message: question,
        history: history.slice(-10).map((t) => ({ role: t.role, content: t.content.slice(0, 12000) })),
      }),
      signal: controller.signal,
    });
    if (!res.ok) {
      const { detail } = await res.json().catch(() => ({}));
      throw Object.assign(new Error(res.statusText), { friendly: typeof detail === "string" ? detail : null });
    }

    const reader = res.body.getReader();
    const decoder = new TextDecoder();
    let buf = "";
    while (true) {
      const { value, done } = await reader.read();
      if (done) break;
      buf += decoder.decode(value, { stream: true });
      const lines = buf.split("\n");
      buf = lines.pop();
      for (const line of lines) {
        if (!line.trim()) continue;
        const ev = JSON.parse(line);
        if (ev.type === "sources") sources = ev.sources;
        else if (ev.type === "delta") {
          answer += ev.text;
          content.innerHTML = md(answer);
          scrollToBottom();
        } else if (ev.type === "error") throw Object.assign(new Error(ev.error), { friendly: ev.error });
        else if (ev.type === "done") finished = true;
      }
    }
    if (!finished) throw new Error("connection closed before the answer finished");
    if (!answer.trim()) throw new Error("empty answer");
    history.push({ role: "user", content: question }, { role: "assistant", content: answer });
  } catch (err) {
    if (controller.signal.aborted && !timedOut) return; // chat was cleared
    console.error(err);
    content.innerHTML = answer ? md(answer) : "";
    const note = answer && !err.friendly ? "This answer was cut off. " + SORRY : err.friendly || SORRY;
    content.appendChild(el("p", "text-light-error", note));
  } finally {
    clearTimeout(timer);
  }
  if (timedOut && pending === controller) pending = null;
  if (pending !== controller && !timedOut) return;
  pending = null;
  renderSources(bubble, sources);
  column.appendChild(timeStamp());
  updateSendButton();
  scrollToBottom();
}

$("chat-form").addEventListener("submit", (e) => {
  e.preventDefault();
  ask(input.value);
});
input.addEventListener("input", resizeInput);
input.addEventListener("keydown", (e) => {
  if (e.key === "Enter" && !e.shiftKey && !e.isComposing) {
    e.preventDefault();
    ask(input.value);
  }
});
document.querySelectorAll(".starter-chip").forEach((chip) =>
  chip.addEventListener("click", () => ask(chip.dataset.prompt))
);
$("clear-chat-btn").addEventListener("click", () => {
  pending?.abort();
  pending = null;
  history = [];
  list.innerHTML = "";
  list.hidden = true;
  welcome.hidden = false;
  input.value = "";
  resizeInput();
  input.focus();
});

async function loadStats() {
  let online = false;
  try {
    online = (await fetch("/api/stats")).ok;
  } catch {}
  $("status-text").textContent = online ? "Online" : "Offline";
  $("status-dot").className = `w-2 h-2 rounded-full ${online ? "bg-light-primary" : "bg-light-error"}`;
}

// ---------- admin (only on /admin; the server enforces the password) ----------
const ADMIN_KEY = "adminPassword";
const isAdminPage = location.pathname === "/admin";
const adminHeaders = () => ({ "X-Admin-Password": sessionStorage.getItem(ADMIN_KEY) || "" });

function showAdmin(signedIn) {
  $("login").hidden = !isAdminPage || signedIn;
  document.querySelectorAll(".admin-only").forEach((el) => (el.hidden = !signedIn));
}

async function signIn() {
  const res = await fetch("/api/admin/check", { headers: adminHeaders() });
  if (!res.ok) {
    sessionStorage.removeItem(ADMIN_KEY);
    showAdmin(false);
    throw new Error((await res.json()).detail);
  }
  showAdmin(true);
}

$("login").addEventListener("submit", async (e) => {
  e.preventDefault();
  sessionStorage.setItem(ADMIN_KEY, $("password").value);
  $("password").value = "";
  try {
    await signIn();
  } catch (err) {
    alert(err.message || err);
  }
});

$("logout").addEventListener("click", () => {
  sessionStorage.removeItem(ADMIN_KEY);
  showAdmin(false);
});

showAdmin(false);
if (isAdminPage && sessionStorage.getItem(ADMIN_KEY)) signIn().catch(() => {});

async function busy(btn, fn) {
  btn.disabled = true;
  try {
    await fn();
  } catch (err) {
    alert(err.message || err);
  } finally {
    btn.disabled = false;
    loadStats();
  }
}

$("reindex").addEventListener("click", (e) =>
  busy(e.currentTarget, async () => {
    const res = await fetch("/api/reindex", { method: "POST", headers: adminHeaders() });
    const r = await res.json();
    if (!res.ok) throw new Error(r.detail);
    const errs = Object.keys(r.errors || {});
    alert(
      `Added: ${r.added.length}, updated: ${r.updated.length}, removed: ${r.removed.length}` +
        (errs.length ? `\nErrors: ${errs.join(", ")}` : "")
    );
  })
);

$("upload").addEventListener("change", (e) => {
  const files = [...e.target.files];
  if (!files.length) return;
  const label = e.target.closest("label");
  label.style.opacity = 0.5;
  busy(label, async () => {
    const fd = new FormData();
    files.forEach((f) => fd.append("files", f));
    const res = await fetch("/api/upload", { method: "POST", headers: adminHeaders(), body: fd });
    const data = await res.json();
    if (!res.ok) throw new Error(data.detail);
    alert(`Uploaded and indexed: ${data.saved.join(", ")}`);
  }).finally(() => {
    label.style.opacity = 1;
    e.target.value = "";
  });
});

loadStats();
input.focus();
