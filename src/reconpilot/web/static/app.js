// The workspace. All text from the API is set with textContent, so it can never become HTML.
const byId = id => document.getElementById(id);
const make = (tag, text = "", className = "") => {
  const el = document.createElement(tag);
  el.textContent = text;
  el.className = className;
  return el;
};

// --- Ask the agent ---

let asking = false;

function shortArgs(args) {
  let text = args || "";
  try {
    text = Object.entries(JSON.parse(text)).map(([k, v]) => `${k}: ${v}`).join(", ");
  } catch { /* not JSON: show it as it is */ }
  return text.length > 80 ? text.slice(0, 80) + "…" : text;
}

function showResult(result) {
  // The model writes a little Markdown. Remove the marks and show plain text.
  byId("ask-answer").textContent = result.answer.replace(/`|\*\*/g, "");
  const steps = result.steps.map(s => {
    const li = make("li");
    li.append(make("code", s.tool), make("span", shortArgs(s.args)), make("span", s.error ? "failed" : `${s.ms} ms`, "ms"));
    return li;
  });
  byId("ask-steps").replaceChildren(...(steps.length ? steps : [make("li", "No tools used.")]));
  // The server checked these IDs against the real records.
  const ids = result.verified_ids;
  byId("ask-ids").replaceChildren(...ids.map(id => {
    const li = make("li");
    li.append(make("code", id));
    return li;
  }));
  byId("ask-ids-box").hidden = ids.length === 0;
  const unknown = result.unverified_ids;
  byId("ask-warn").hidden = unknown.length === 0;
  byId("ask-warn").textContent = `Not found in the records: ${unknown.join(", ")}. Check this answer before you use it.`;
  byId("ask-result").hidden = false;
}

async function errorText(response) {
  if (response.status === 502 || response.status === 503) {
    return "The agent is waking up or busy; try again in a minute.";
  }
  if (response.status === 429) {
    const body = await response.json().catch(() => ({}));
    return body.detail || "Too many questions; try later.";
  }
  return "Something went wrong. Please try again.";
}

async function ask(question) {
  if (asking) return;
  asking = true;
  byId("ask-input").value = question;
  const buttons = document.querySelectorAll(".ask button");
  buttons.forEach(b => { b.disabled = true; });
  byId("ask-result").hidden = true;
  byId("ask-status").textContent = "Checking the records…";
  try {
    const response = await fetch("/ask", {
      method: "POST",
      headers: {"Content-Type": "application/json"},
      body: JSON.stringify({question}),
    });
    if (response.ok) showResult(await response.json());
    byId("ask-status").textContent = response.ok ? "" : await errorText(response);
    loadDrafts(); // the agent may have saved a draft
  } catch {
    byId("ask-status").textContent = "Could not reach the agent. Check your connection and try again.";
  }
  buttons.forEach(b => { b.disabled = false; });
  asking = false;
}

byId("ask-form").onsubmit = e => {
  e.preventDefault();
  const question = byId("ask-input").value.trim();
  if (question) ask(question);
};
for (const button of document.querySelectorAll("#ask-suggest button")) {
  button.onclick = () => ask(button.textContent);
}

// --- Exceptions queue ---

const rows = document.querySelectorAll(".q-row");
for (const row of rows) row.onclick = () => {
  if (asking) return;
  rows.forEach(r => r.setAttribute("aria-current", String(r === row)));
  // On a narrow screen the answer is far below the queue, so go there.
  if (matchMedia("(max-width: 980px)").matches) byId("ask-panel").scrollIntoView();
  ask(`Why is ${row.dataset.id} flagged?`);
};

byId("queue-filter").onchange = e => {
  const type = e.target.value;
  rows.forEach(r => { r.parentElement.hidden = type !== "" && !r.classList.contains(type); });
  byId("queue-summary").textContent = e.target.selectedOptions[0].dataset.summary;
};
byId("queue-filter").value = ""; // Firefox keeps the old choice after a reload

// --- Draft fixes ---

function draftItem(draft) {
  const li = make("li");
  const about = make("p", `${draft.mismatch_type.replaceAll("_", " ")}, `);
  about.append(make("code", draft.payment_id));
  li.append(about, make("span", draft.status, `state ${draft.status === "approved" ? "approved" : ""}`));
  const text = make("div");
  text.append(make("p", draft.action), make("p", draft.reason, "why"));
  li.append(text);
  if (draft.status === "pending") {
    const button = make("button", "Approve");
    button.type = "button";
    button.onclick = () => approve(draft.id, button);
    li.append(button);
  }
  return li;
}

async function loadDrafts() {
  try {
    const response = await fetch("/drafts");
    if (!response.ok) throw new Error();
    const drafts = (await response.json()).reverse(); // newest first
    byId("token-box").hidden = !drafts.some(d => d.status === "pending");
    byId("drafts").replaceChildren(...(drafts.length
      ? drafts.map(draftItem)
      : [make("li", "No drafts yet. Ask the agent to draft a fix.")]));
  } catch {
    byId("drafts").replaceChildren(make("li", "Could not load the drafts."));
  }
}

async function approve(id, button) {
  const field = byId("admin-token");
  const status = byId("draft-status");
  if (!field.value) {
    status.textContent = "Type the admin token first.";
    field.focus();
    return;
  }
  button.disabled = true;
  try {
    const sent = fetch(`/drafts/${encodeURIComponent(id)}/approve`, {
      method: "POST",
      headers: {"X-Admin-Token": field.value},
    });
    field.value = ""; // used once, never kept
    const response = await sent;
    status.textContent = response.ok ? "Draft approved."
      : response.status === 401 ? "That admin token is not right."
      : response.status === 404 ? "This draft no longer exists."
      : "Something went wrong. Please try again.";
  } catch {
    field.value = "";
    status.textContent = "The draft was not approved. Check the token and your connection.";
  }
  button.disabled = false;
  loadDrafts();
}

loadDrafts();
