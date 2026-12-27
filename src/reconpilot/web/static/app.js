// The workspace. Text from the server is only ever set as plain text, so it can never become HTML.
const byId = id => document.getElementById(id);
const make = (tag, text = "", className = "") => {
  const el = document.createElement(tag);
  el.textContent = text;
  el.className = className;
  return el;
};

const payments = JSON.parse(byId("payments").textContent); // by reason, highest value first
const items = [...document.querySelectorAll(".item")]; // the same order as payments
const reasons = [...document.querySelectorAll(".reason")];
const messages = new Map(payments.map(p => [p.invoice, []])); // what was asked about each one
let current = payments[0];
let drafts = [];
let draftsKnown = false; // false until /drafts has answered
let asking = false;
let aboutThis = true; // send the payment's ID along with a typed question

// --- The payment on screen. Nothing in this part calls the agent. ---

const draftFor = p => drafts.findLast(d => d.payment_id === p.payment_id);
const isApproved = p => draftFor(p)?.status === "approved";

function openReason(kind) {
  for (const button of reasons) {
    const open = button.dataset.kind === kind;
    button.setAttribute("aria-expanded", String(open));
    byId(button.getAttribute("aria-controls")).hidden = !open;
  }
}

function showProgress() {
  const done = payments.filter(isApproved).length;
  byId("left").textContent = draftsKnown
    ? `${payments.length - done} left to clear` : "Progress did not load";
  payments.forEach((p, i) => {
    byId("dots").children[i].className = p === current ? `now ${p.kind}` : isApproved(p) ? "done" : "";
    const note = items[i].querySelector(".note");
    note.textContent = isApproved(p) ? "Approved" : note.dataset.date;
    if (p === current) items[i].setAttribute("aria-current", "true");
    else items[i].removeAttribute("aria-current");
  });
}

function showContext() {
  const chip = byId("context");
  chip.textContent = aboutThis ? current.invoice : "All payments";
  chip.classList.toggle("id", aboutThis);
  chip.setAttribute("aria-pressed", String(aboutThis));
  chip.setAttribute("aria-label", aboutThis
    ? `Asking about ${current.invoice}. Press to ask about all payments.`
    : `Asking about all payments. Press to ask about ${current.invoice}.`);
  byId("ask-input").placeholder = aboutThis ? "Ask about this payment" : "Ask about any payment";
  byId("ask-input").maxLength = 300 - (aboutThis ? withContext("").length : 0);
}

function showDraft() {
  const draft = draftFor(current);
  const log = messages.get(current.invoice);
  byId("draft-card").hidden = !draft;
  byId("draft").hidden = Boolean(draft) || !log.length || asking;
  byId("fresh").hidden = log.length > 0 || Boolean(draft);
  if (!draft) return;
  byId("draft-action").textContent = draft.action;
  byId("draft-reason").textContent = draft.reason;
  const approved = draft.status === "approved";
  if (approved) byId("token-form").hidden = true;
  byId("draft-wait").hidden = approved || !byId("token-form").hidden;
  if (approved) byId("draft-status").textContent = "Approved. No record was changed.";
}

function show(payment) {
  const changed = payment !== current;
  current = payment;
  const app = byId("app");
  app.classList.remove(...reasons.map(r => r.dataset.kind));
  app.classList.add(payment.kind);
  byId("kind").textContent = payment.name;
  byId("which").textContent = `${payment.invoice}, ${payment.date}`;
  byId("amount").textContent = payment.amount;
  byId("amount").style.setProperty("--n", payment.amount.length);
  byId("say").textContent = payment.say;
  byId("line").textContent = payment.line;
  openReason(payment.kind);
  const log = messages.get(payment.invoice);
  log.forEach(node => node.classList.remove("new")); // an old answer does not appear twice
  byId("messages").replaceChildren(...log);
  if (changed) {
    aboutThis = true;
    byId("admin-token").value = "";
    byId("token-form").hidden = true;
    byId("draft-status").textContent = "";
    byId("thread").scrollTop = 0;
  }
  showContext();
  showDraft();
  showProgress();
}

// Each payment has its own address (#INV-000047), so the browser's back button works.
// On a phone, the open list is one more step in the history.
const listIsOpen = () => Boolean(history.state?.list);

function showAddress() {
  const invoice = location.hash.slice(1);
  show(payments.find(p => p.invoice === invoice)
    || payments.find(p => p.invoice === byId("app").dataset.first));
  const open = listIsOpen();
  byId("app").classList.toggle("open", open);
  const toggle = byId("list-toggle");
  toggle.textContent = open ? "Close" : `All ${payments.length}`;
  toggle.setAttribute("aria-expanded", String(open));
}

function choose(payment) {
  const change = listIsOpen() ? "replaceState" : "pushState";
  if (listIsOpen() || payment !== current) history[change](null, "", `#${payment.invoice}`);
  showAddress();
  byId("spoken").textContent = `${payment.invoice}: ${payment.amount} ${payment.say}`;
}

window.onpopstate = showAddress;
byId("list-toggle").onclick = () => {
  if (listIsOpen()) return history.back();
  history.pushState({list: true}, "", `#${current.invoice}`);
  showAddress();
};
document.onkeydown = e => { if (e.key === "Escape" && listIsOpen()) history.back(); };
for (const button of reasons) button.onclick = () =>
  openReason(button.getAttribute("aria-expanded") === "true" ? "" : button.dataset.kind);
items.forEach((button, i) => {
  button.onclick = () => {
    const fromPhoneList = listIsOpen();
    choose(payments[i]);
    if (fromPhoneList) byId("title").focus(); // the list is gone, so move to the payment
  };
});
byId("next").onclick = () => choose(payments[(payments.indexOf(current) + 1) % payments.length]);

// --- What the agent really did ---

const niceDay = iso => new Date(`${iso}T00:00Z`)
  .toLocaleDateString("en-GB", {day: "numeric", month: "short", timeZone: "UTC"});
const nameOf = kind => payments.find(p => p.kind === kind)?.name.toLowerCase() || kind;

function readArgs(step) {
  try {
    return JSON.parse(step.args) || {};
  } catch {
    return {};
  }
}

function stepText(step) {
  const args = readArgs(step);
  const failed = step.error ? ` (${step.error})` : "";
  if (step.tool === "get_record") {
    return (step.error ? `Looked for ${args.id}` : `Opened ${args.id}`) + failed;
  }
  if (step.tool === "search_mismatches") {
    const parts = [args.type && nameOf(args.type), args.date_from && `from ${args.date_from}`,
      args.date_to && `to ${args.date_to}`].filter(Boolean);
    return `Searched the flagged payments${parts.length ? ": " : ""}${parts.join(", ")}${failed}`;
  }
  if (step.tool === "get_settlement_summary") {
    const day = /^\d{4}-\d\d-\d\d$/.test(args.date) ? niceDay(args.date) : args.date;
    return `Looked up the bank settlements for ${day}${failed}`;
  }
  if (step.tool === "get_policy") return `Read the shop's ${args.topic} rule${failed}`;
  if (step.tool === "draft_fix") return step.error ? `Tried to write a draft${failed}` : "Wrote a draft";
  return `Tried ${step.tool}${failed}`;
}

const idsOf = p => [p.invoice, p.payment_id, p.settlement_id].filter(Boolean);
const naming = ids => payments.filter(p => idsOf(p).some(id => ids.includes(id)));

// The records under an answer: the flagged payments it names, or else the ones it opened.
function recordsFor(result) {
  const named = result.verified_ids; // the server found these in the real records
  let found = naming(named);
  if (!found.length && !named.length) {
    found = naming(result.steps.filter(s => !s.error).map(s => readArgs(s).id));
  }
  const rows = found.length === 1 ? found[0].evidence : found.map(p => (
    {who: "Payment", label: p.name, id: p.invoice, value: p.amount, differs: false}));
  const covered = found.flatMap(idsOf);
  const others = named.filter(id => !covered.includes(id));
  return [...rows, ...others.map(id => ({who: "Also", label: "Named in the answer", id, value: ""}))];
}

const AMOUNT = /(₹\d+(?:,\d+)*(?:\.\d+)?)/;
// ₹32,000 and ₹32,000.00 are the same amount. "Two" and "Settled" are not amounts.
const inPaise = text => /^₹/.test(text) ? Math.round(Number(text.replace(/[₹,]/g, "")) * 100) : null;

// Show the answer word by word. An amount gets a colour and a number only when a record has it too.
function fillAnswer(el, text, records) {
  // The model writes a little Markdown. Remove the marks and show plain text.
  const words = [];
  for (const part of text.replace(/`|\*\*/g, "").split(AMOUNT)) {
    const match = AMOUNT.test(part) ? records.findIndex(r => inPaise(r.value) === inPaise(part)) : -1;
    if (match < 0) {
      words.push(...(part.match(/\S+\s*|\s+/g) || []).map(word => make("span", word)));
      continue;
    }
    const amount = make("span", part, "hit");
    amount.dataset.no = match + 1;
    words.push(amount);
  }
  const gap = Math.min(45, 1500 / words.length); // a long answer still takes only 1.5 seconds
  words.forEach((word, i) => { word.style.animationDelay = `${i * gap}ms`; });
  el.replaceChildren(...words);
}

function fillRecords(el, records) {
  el.replaceChildren(...records.map((r, i) => {
    const li = make("li");
    const what = make("span", `${r.label} `);
    // A phone has no room for the ID, unless the ID is all the row has to say.
    what.append(make("span", r.id, r.who === "Also" || r.label === r.id ? "id" : "id extra"));
    const value = make("span", r.value, "value");
    if (r.differs) value.classList.add("hit");
    li.append(make("span", String(i + 1), "no"), make("strong", r.who), what, value);
    return li;
  }));
  el.hidden = records.length === 0;
}

function showReply(node, result) {
  const steps = result.steps.map(s => make("li", stepText(s)));
  node.querySelector(".steps").replaceChildren(...steps);
  // A draft has its own card below, so its answer does not repeat the records.
  const drafted = result.steps.some(s => s.tool === "draft_fix" && !s.error);
  const records = drafted ? [] : recordsFor(result);
  fillAnswer(node.querySelector(".answer"), result.answer, records);
  fillRecords(node.querySelector(".records"), records);
  const unknown = result.unverified_ids;
  const warn = node.querySelector(".warn");
  warn.hidden = unknown.length === 0;
  warn.textContent = `Not found in the records: ${unknown.join(", ")}. Check this answer before you use it.`;
  node.classList.add("new");
  byId("spoken").textContent = `Answer: ${result.answer}`;
}

// --- Asking. Only the "why", "draft", "try again" and "Ask" buttons get here. ---

// The typed words come first, so "hi" is still a greeting and not a question about a payment.
const withContext = text => `${text} (open payment: ${current.ask_id})`;

function waitText(response) {
  const seconds = Number(response.headers.get("Retry-After"));
  if (!seconds || seconds > 3600) return "";
  const minutes = Math.ceil(seconds / 60);
  return ` You can ask again in about ${minutes} ${minutes === 1 ? "minute" : "minutes"}.`;
}

async function whyNot(response) {
  const body = await response.json().catch(() => ({}));
  const known = typeof body.detail === "string" ? body.detail : "";
  if (response.status === 429) {
    return {text: `${known || "Too many questions."}${waitText(response)} You can still go through the payments.`};
  }
  if (response.status >= 500) {
    return {text: known || "The server is waking up. Try again in a minute.", again: true};
  }
  return {text: "Something went wrong with this question. Try asking it another way."};
}

function setAsking(on) {
  asking = on;
  document.querySelectorAll(".uses-question").forEach(b => { b.disabled = on; });
}

function keepInView(node) {
  const taller = node.offsetHeight > byId("thread").clientHeight;
  node.scrollIntoView({block: taller ? "start" : "nearest"});
}

async function ask(question, about = current, old = null) {
  if (asking) return;
  setAsking(true);
  const node = byId("message").content.firstElementChild.cloneNode(true);
  const log = messages.get(about.invoice);
  if (old) log.splice(log.indexOf(old), 1, node);
  else log.push(node);
  node.querySelector(".question").textContent = question;
  const looking = idsOf(about).some(id => question.includes(id)) && !question.endsWith(withContext("")) ? about.invoice : "your question";
  node.querySelector(".steps").append(make("li", `Looking into ${looking}`));
  node.querySelector(".mark").classList.add("live");
  node.querySelectorAll(".uses-question").forEach(b => { b.disabled = true; });
  show(current);
  node.focus({preventScroll: true});
  keepInView(node);
  byId("spoken").textContent = `Looking into ${looking}`;

  let problem = null;
  try {
    const response = await fetch("/ask", {
      method: "POST",
      headers: {"Content-Type": "application/json"},
      body: JSON.stringify({question}),
    });
    if (response.ok) showReply(node, await response.json());
    else problem = await whyNot(response);
  } catch {
    problem = {text: "I couldn't reach the server. Check your connection and try again.", again: true};
  }
  if (problem) {
    node.querySelector(".steps").replaceChildren();
    node.querySelector(".answer").textContent = problem.text;
    byId("spoken").textContent = problem.text;
    const again = node.querySelector(".again");
    again.hidden = !problem.again;
    again.onclick = () => ask(question, about, node);
  }
  node.querySelector(".mark").classList.remove("live");
  await Promise.all([loadDrafts(), loadLimits()]); // the agent may have saved a draft
  setAsking(false);
  showDraft();
  if (!node.isConnected) return; // another payment is on screen now
  const card = byId("draft-card");
  keepInView(node);
  if (!card.hidden && !problem) card.scrollIntoView({block: "nearest"});
}

byId("why").onclick = () => ask(`Why is ${current.ask_id} flagged?`);
byId("draft").onclick = () => ask(`Draft a fix for ${current.ask_id}`);
byId("context").onpointerdown = e => e.preventDefault(); // keep the keyboard open on a phone
byId("context").onclick = () => { aboutThis = !aboutThis; showContext(); };
byId("ask-form").onsubmit = e => {
  e.preventDefault();
  const text = byId("ask-input").value.trim();
  if (!text || asking) return;
  byId("ask-input").value = "";
  const ids = text.match(/\b(?:INV-\w+|(?:pay|setl|rfnd)_\w+)/g);
  if (!ids) return ask(aboutThis ? withContext(text) : text);
  const [named] = naming(ids); // the question is about another payment, so go there
  if (named && named !== current) choose(named);
  ask(text);
};

async function loadLimits() {
  try {
    const response = await fetch("/limits");
    if (!response.ok) throw new Error();
    const {per_hour, left, daily_limit_reached} = await response.json();
    byId("limits").textContent = daily_limit_reached
      ? "The agent has reached its daily question limit."
      : `${left} of ${per_hour} questions left this hour.`;
  } catch { /* keep the last text: at first that is the hourly limit */ }
}

// --- Drafts ---

async function loadDrafts() {
  try {
    const response = await fetch("/drafts");
    if (!response.ok) throw new Error();
    drafts = await response.json(); // oldest first
    draftsKnown = true;
  } catch { /* keep the last list */ }
  showProgress();
  showDraft();
}

byId("approve").onclick = () => {
  byId("token-form").hidden = false;
  byId("draft-wait").hidden = true;
  byId("draft-status").textContent = "";
  byId("admin-token").focus();
};

byId("token-form").onsubmit = async e => {
  e.preventDefault();
  const field = byId("admin-token");
  const status = byId("draft-status");
  const button = e.submitter || byId("token-form").querySelector("button");
  const about = current;
  if (!field.value) {
    status.textContent = "Type the admin token first.";
    return field.focus();
  }
  button.disabled = true;
  let text;
  try {
    const sent = fetch(`/drafts/${encodeURIComponent(draftFor(about).id)}/approve`, {
      method: "POST",
      headers: {"X-Admin-Token": field.value},
    });
    field.value = ""; // used once, never kept
    const response = await sent;
    text = response.ok ? ""
      : response.status === 401 ? "That admin token is not right. Nothing was approved."
      : response.status === 404 ? "This draft no longer exists. Ask for a new one."
      : "Something went wrong. Nothing was approved.";
  } catch {
    field.value = "";
    text = "I couldn't reach the server. Check the token and your connection.";
  }
  button.disabled = false;
  if (current === about) {
    status.textContent = text;
    if (text) field.focus();
  }
  await loadDrafts();
  if (current === about) byId("draft-status").scrollIntoView({block: "nearest"});
};

showAddress();
loadDrafts();
loadLimits();
