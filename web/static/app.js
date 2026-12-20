// Browser client. Text from the model and the data goes through textContent only: nothing it says runs as HTML.
(function () {
  const $ = (id) => document.getElementById(id);
  const EXAMPLES = [
    ["Trace a variable", "How was rCSIBorrow merged across the rounds, and what was wrong with it?"],
    ["Check the data", "Which validation checks fail, and which data issues are still open?"],
    ["Follow a trend", "How has poor or borderline food consumption changed across the annual surveys?"],
    ["Compare regions", "Quelles régions ont le plus souffert de chocs au cours des 12 derniers mois en 2023 ?"],
  ];
  // chats: the account's chat list from the server; current: the open chat {id, title, turns}.
  let chats = [], current = null, running = false, limits = {}, synthetic = false;
  // The Vega view of each answer's chart, for the report (an entry may be drawn again; the last view is kept).
  const views = new WeakMap();
  function el(tag, cls, text) { const e = document.createElement(tag); if (cls) e.className = cls; if (text !== undefined) e.textContent = text; return e; }

  // Small safe renderer: headings, lists, tables, bold and inline code, built as DOM nodes.
  function inline(parent, text) {
    text.split(/(\*\*[^*]+\*\*|`[^`]+`)/g).forEach((p) => {
      if (p.startsWith("**") && p.endsWith("**") && p.length > 4) parent.append(el("strong", "", p.slice(2, -2)));
      else if (p.startsWith("`") && p.endsWith("`") && p.length > 2) parent.append(el("code", "", p.slice(1, -1)));
      else if (p) parent.append(document.createTextNode(p));
    });
  }
  function markdown(container, text) {
    const lines = text.split(/\r?\n/);
    for (let i = 0; i < lines.length;) {
      const l = lines[i];
      if (!l.trim()) { i++; continue; }
      if (/^\|.*\|\s*$/.test(l) && /^\|[\s:|-]+\|\s*$/.test(lines[i + 1] || "")) {
        const cells = (s) => s.trim().replace(/^\||\|$/g, "").split("|").map((c) => c.trim());
        const t = el("table", "md"), head = t.createTHead().insertRow();
        cells(l).forEach((c) => { const th = el("th"); inline(th, c); head.append(th); });
        const body = t.createTBody();
        for (i += 2; i < lines.length && /^\|.*\|\s*$/.test(lines[i]); i++) { const r = body.insertRow(); cells(lines[i]).forEach((c) => inline(r.insertCell(), c)); }
        container.append(t); continue;
      }
      const h = l.match(/^(#{1,4})\s+(.*)/);
      if (h) { const e = el("h4"); inline(e, h[2]); container.append(e); i++; continue; }
      if (/^\s*([-*]|\d+\.)\s+/.test(l)) {
        const list = el(/^\s*\d/.test(l) ? "ol" : "ul");
        for (; i < lines.length && /^\s*([-*]|\d+\.)\s+/.test(lines[i]); i++) { const li = el("li"); inline(li, lines[i].replace(/^\s*([-*]|\d+\.)\s+/, "")); list.append(li); }
        container.append(list); continue;
      }
      const p = el("p");
      inline(p, l);
      container.append(p); i++;
    }
  }

  function fmt(v) {
    if (v === null || v === undefined) return "–";
    if (typeof v === "number") return Number.isInteger(v) ? v.toLocaleString("en-US") : v.toFixed(1);
    if (typeof v === "boolean") return v ? "yes" : "no";
    return String(v);
  }
  function csvCell(v) {
    let s = v === null || v === undefined ? "" : String(v);
    if (/^[=+\-@\t\r]/.test(s) && typeof v !== "number") s = "'" + s; // a text cell cannot run as a spreadsheet formula
    return /[",\n]/.test(s) ? '"' + s.replace(/"/g, '""') + '"' : s;
  }
  function download(name, text, type) {
    const a = el("a");
    a.href = URL.createObjectURL(new Blob(["﻿" + text], { type }));
    a.download = name;
    a.click();
    URL.revokeObjectURL(a.href);
  }

  function table(pub) {
    const box = el("div", "result-table");
    const bar = el("div", "table-bar");
    const filter = el("input");
    filter.type = "search"; filter.placeholder = "Filter rows"; filter.setAttribute("aria-label", "Filter rows");
    const count = el("span", "muted");
    const csv = el("button", "small", "Download CSV");
    csv.type = "button";
    bar.append(filter, count, csv);
    const wrap = el("div", "table-wrap"), t = el("table", "data");
    const head = t.createTHead().insertRow(), body = t.createTBody();
    let shown = pub.rows.slice(), sortBy = null, up = true;
    pub.columns.forEach((c) => {
      const th = el("th");
      const b = el("button", "sort", c.replace(/_/g, " "));
      b.type = "button";
      b.onclick = () => { up = sortBy === c ? !up : true; sortBy = c; paint(); };
      th.append(b); head.append(th);
    });
    function paint() {
      const q = filter.value.trim().toLowerCase();
      shown = pub.rows.filter((r) => !q || pub.columns.some((c) => String(r[c] ?? "").toLowerCase().includes(q)));
      if (sortBy) shown.sort((a, b) => { const x = a[sortBy], y = b[sortBy]; if (x === y) return 0; if (x === null) return 1; if (y === null) return -1; return (x > y ? 1 : -1) * (up ? 1 : -1); });
      body.textContent = "";
      shown.forEach((r) => {
        const tr = body.insertRow();
        pub.columns.forEach((c) => { const td = tr.insertCell(); td.textContent = fmt(r[c]); td.title = fmt(r[c]); if (typeof r[c] === "number") td.className = "num"; });
      });
      count.textContent = `${shown.length} of ${pub.rows.length} rows`;
    }
    filter.oninput = paint;
    csv.onclick = () => download(`WFP_Chad_${pub.result_id}.csv`, [pub.columns.join(",")].concat(shown.map((r) => pub.columns.map((c) => csvCell(r[c])).join(","))).join("\n"), "text/csv");
    paint();
    wrap.append(t); box.append(bar, wrap);
    return box;
  }

  function sources(entry) {
    const d = el("details", "sources");
    d.append(el("summary", "", `Sources and tool calls (${(entry.tool_calls || []).length})`));
    const ol = el("ol");
    (entry.tool_calls || []).forEach((c) => {
      const li = el("li");
      li.append(el("code", "", c.tool), document.createTextNode(" " + Object.entries(c.args || {}).map(([k, v]) => `${k}=${v}`).join(", ")));
      ol.append(li);
    });
    d.append(ol);
    return d;
  }

  // The automatic check of the answer's figures against the tool results (wfp_agent/grounding.py).
  function grounding(entry) {
    const g = entry.grounding;
    if (!g || (!g.checked && !g.skipped)) return null;
    const skipped = g.skipped ? ` ${g.skipped} not checked (whole numbers up to 12 and years).` : "";
    const unit = g.unit_unchecked ? ` Unit not checked for ${g.unit_unchecked} (found among values whose unit the tables do not state).` : "";
    const corrected = g.corrected ? " The answer was rewritten once after the check found a contradiction." : "";
    // Figures found only in the documents' text: the documents' own, shown apart, never verified data figures.
    const nd = g.documents_checked || 0;
    const docs = (g.from_documents || []).length ? ` From the documents, not checked against the data: ${g.from_documents.join(", ")}.` : "";
    if (g.ok) {
      const n = g.checked - nd;
      const found = nd ? (n ? `All ${n} figures checked against the data were found in the tool results.` : "No figure of the data in this answer.")
        : g.checked ? `All ${g.checked} figures checked in this answer were found in the tool results.` : "No figure to check in this answer.";
      return el("p", "grounding ok", found + docs + skipped + unit + corrected);
    }
    const parts = [];
    if ((g.unverified || []).length) parts.push(`Not found in the tool results, check before use: ${g.unverified.join(", ")}.`);
    if ((g.from_question || []).length) parts.push(`Found only in the question, an earlier answer or the instructions, not in this question's tool results: ${g.from_question.join(", ")}.`);
    if ((g.unit_mismatch || []).length) parts.push(`In the tool results only with another unit (a count written as a percentage, or the reverse): ${g.unit_mismatch.join(", ")}.`);
    (g.direction_mismatch || []).forEach((d) => parts.push(`Direction contradicts the figures: the answer says it ${d.says === "rise" ? "rose" : "fell"}, but they go from ${d.from} to ${d.to} ("${d.sentence}").`));
    const p = el("p", "grounding warn", parts.join(" ") + docs + skipped + unit + corrected);
    p.title = "The assistant must take every figure from its tools, and state its changes and units as the tools give them.";
    return p;
  }

  // What produced an answer or a table (wfp_agent/agent.py, provenance): data mode, data version, assistant version,
  // model, rounds and periods. Names, dates, hashes and versions only.
  function provenanceParts(p) {
    const parts = [], d = p.data || {};
    if (p.data_mode) parts.push(p.data_mode === "demo" ? "Synthetic demo data" : p.data_mode === "real" ? "Real data" : "No data");
    const data = [d.merged_file ? `merged file ${d.merged_file}` : "", d.built_at ? `tables built ${String(d.built_at).slice(0, 10)}` : "",
      d.tables_fingerprint ? `fingerprint ${String(d.tables_fingerprint).slice(0, 12)}` : ""].filter(Boolean);
    if (data.length) parts.push("Data: " + data.join(", "));
    const agent = [p.agent_version ? `version ${p.agent_version}` : "", p.agent_commit ? `commit ${String(p.agent_commit).slice(0, 7)}` : ""].filter(Boolean);
    if (agent.length) parts.push("Assistant: " + agent.join(", "));
    const docs = p.documents;
    if (docs && docs.built_at) parts.push(`Documents: index built ${String(docs.built_at).slice(0, 10)}, manifest ${String(docs.manifest_fingerprint || "").slice(0, 12)}, ${docs.documents} documents`);
    if (p.model) parts.push(`Model: ${p.model}`);
    if ((p.rounds || []).length) parts.push("Rounds: " + p.rounds.join(", "));
    if ((p.periods || []).length) parts.push("Years or periods: " + p.periods.join(", "));
    return parts;
  }
  function answerProvenance(entry) {
    const parts = entry.provenance ? provenanceParts(entry.provenance) : [];
    if (!parts.length) return null;
    const p = el("p", "provenance");
    p.append(el("strong", "", "Provenance. "), document.createTextNode(parts.join(" · ") + "."));
    return p;
  }
  function tableProvenance(pub) {
    const prov = pub.provenance;
    if (!prov) return null;
    const box = el("div", "provenance");
    const args = Object.entries(prov.args || {}).map(([k, v]) => `${k}=${v}`).join(", ");
    const head = el("p");
    head.append(el("strong", "", "Source. "), el("code", "", prov.tool), document.createTextNode(`${args ? ` (${args})` : ""}. ${provenanceParts(prov).join(" · ")}.`));
    box.append(head);
    if ((prov.notes || []).length) box.append(el("p", "", "Coverage and notes: " + prov.notes.join(" ")));
    return box;
  }

  // The cautions of all the tool results of the question (wfp_agent/tools.py), from the server: shown whatever the
  // model wrote and whether or not it published a table.
  function cautions(entry) {
    const list = entry.cautions || [];
    if (!list.length) return null;
    const box = el("div", "cautions");
    box.setAttribute("role", "note");
    box.append(el("p", "cautions-title", "Read with care (from the tool results, whatever the answer says)"));
    const ul = el("ul");
    list.forEach((c) => ul.append(el("li", "", c)));
    box.append(ul);
    return box;
  }

  // The reference documents the answer cites (wfp_agent/documents.py, cited): title, organisation, year, pages, and a
  // link to the source (http or https only; no local file is served).
  function documentsCited(entry) {
    const list = entry.documents_cited || [];
    if (!list.length) return null;
    const box = el("div", "documents-cited");
    box.append(el("p", "documents-title", "Documents cited"));
    const ul = el("ul");
    list.forEach((d) => {
      const li = el("li");
      if (/^https?:\/\//.test(d.url || "")) {
        const a = el("a", "", d.title);
        a.href = d.url; a.target = "_blank"; a.rel = "noopener noreferrer";
        li.append(a);
      } else li.append(el("span", "", d.title));
      const pages = (d.pages || []).length ? `, p. ${d.pages.join(", ")}` : "";
      li.append(document.createTextNode(`. ${d.organisation}, ${d.year}${pages}.`));
      ul.append(li);
    });
    box.append(ul);
    return box;
  }

  // Everything behind an answer, to audit or rebuild it: question, answer, tool calls and what they returned, model and data version.
  function traceButton(entry) {
    const b = el("button", "trace", "Download the trace (JSON)");
    b.type = "button";
    b.onclick = () => download(`WFP_Chad_trace_${new Date().toISOString().slice(0, 19).replace(/[:T]/g, "")}.json`,
      JSON.stringify({ question: entry.question, answer: entry.text, grounding: entry.grounding, cautions: entry.cautions || [],
        documents_cited: entry.documents_cited || [], provenance: entry.provenance,
        tool_calls: entry.tool_calls, tool_outputs: entry.tool_outputs, published: entry.published }, null, 2), "application/json");
    return b;
  }

  // ---- The answer as one standalone HTML file -------------------------------------------------------------------
  // Built here from the answer in memory, with the same safe renderer: every text goes in as a text node and the page
  // is serialised by the browser, so nothing the model or the data say becomes markup. The file has no script, inline
  // CSS only, and a policy that lets it load nothing; it reads offline and prints.
  const REPORT_CSP = "default-src 'none'; style-src 'unsafe-inline'; img-src data:";
  const REPORT_CSS = [
    "body{margin:0;background:#fff;color:#1F2933;font:15px/1.5 'Segoe UI',Roboto,Arial,sans-serif}",
    ".report{max-width:900px;margin:0 auto;padding:1.5rem}",
    "h1{margin:0 0 .2rem;color:#17324D;font-size:1.35rem}h2{margin:1.3rem 0 .4rem;color:#17324D;font-size:1.05rem}",
    ".meta,.muted,.note,.footer{color:#6B7785;font-size:.82rem}",
    ".banner{margin:0 0 1rem;padding:.5rem .8rem;background:#FFF7E0;color:#83610A;border:1px solid #F1E3BD;border-radius:6px;font-weight:700}",
    ".q{margin:0;padding:.55rem .85rem;border:1px solid #E2E6EB;border-radius:8px;background:#F3F5F7;white-space:pre-wrap}",
    ".answer-text p,.answer-text ul,.answer-text ol{max-width:72ch;margin:0 0 .6rem}.answer-text h4{margin:.8rem 0 .3rem;color:#17324D}",
    "code{background:#E8F4F4;color:#0B5F62;padding:0 .25rem;border-radius:4px;font-size:.86em}",
    "table{border-collapse:collapse;margin:.4rem 0 .8rem;font-size:.82rem;font-variant-numeric:tabular-nums}",
    "th,td{border:1px solid #E2E6EB;padding:.25rem .55rem;text-align:left;vertical-align:top}th{background:#F3F5F7}td.num{text-align:right}",
    ".result{border:1px solid #E2E6EB;border-radius:8px;padding:.6rem 1rem;margin:.6rem 0}.result h2{margin-top:.2rem}",
    ".chart svg{max-width:100%;height:auto}",
    ".cautions{margin:.6rem 0;padding:.35rem .7rem;border-left:3px solid #83610A;background:#FFF7E0;font-size:.86rem}",
    ".cautions-title,.documents-title{margin:0 0 .15rem;font-weight:650}",
    ".documents-cited{margin:.6rem 0;padding:.35rem .7rem;border-left:3px solid #0B5F62;background:#E8F4F4;font-size:.86rem;overflow-wrap:anywhere}",
    ".grounding{margin:.6rem 0;padding:.3rem .6rem;border-radius:6px;font-size:.86rem}",
    ".grounding.ok{background:#E8F4F4;color:#0B5F62}.grounding.warn{background:#FFF7E0;color:#83610A;font-weight:600}",
    ".provenance{font-size:.8rem;color:#4A5563;overflow-wrap:anywhere}.provenance p{margin:.2rem 0}",
    "a{color:#0B5F62}",
    "@media print{.report{padding:0;max-width:none}.result{break-inside:avoid}table{font-size:8pt}.banner{border:2px solid #83610A}}",
  ].join("\n");
  function escapeHtml(s) { return String(s).replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c]); }
  // Vega's SVG of a chart on screen, without anything that could run or load: no script or foreign object, no event
  // handler, no link out of the drawing. The file's policy would block them anyway.
  function safeSvg(markup) {
    const doc = new DOMParser().parseFromString(markup, "image/svg+xml");
    const svg = doc.documentElement;
    if (!svg || svg.localName !== "svg" || doc.getElementsByTagName("parsererror").length) return null;
    svg.querySelectorAll("script, foreignObject, iframe, image, use").forEach((n) => n.remove());
    [svg, ...svg.querySelectorAll("*")].forEach((n) => [...n.attributes].forEach((a) => {
      const name = a.name.toLowerCase();
      if (name.startsWith("on") || ((name === "href" || name.endsWith(":href")) && !a.value.startsWith("#")) || /url\(\s*['"]?\s*(?!#)/i.test(a.value)) n.removeAttribute(a.name);
    }));
    return document.importNode(svg, true);
  }
  function plainTable(pub) {
    const t = el("table"), head = t.createTHead().insertRow(), body = t.createTBody();
    pub.columns.forEach((c) => head.append(el("th", "", c.replace(/_/g, " "))));
    pub.rows.forEach((r) => {
      const tr = body.insertRow();
      pub.columns.forEach((c) => { const td = tr.insertCell(); td.textContent = fmt(r[c]); if (typeof r[c] === "number") td.className = "num"; });
    });
    return t;
  }
  async function reportHtml(entry) {
    const page = el("div", "report");
    const demo = synthetic || !!(entry.provenance && entry.provenance.data_mode === "demo");
    if (demo) page.append(el("p", "banner", "SYNTHETIC DEMO DATA: every value in this report is invented."));
    page.append(el("h1", "", "WFP Chad data assistant: answer"));
    const when = entry.at ? `Answered ${String(entry.at).slice(0, 16).replace("T", " ")} UTC. ` : "";
    page.append(el("p", "meta", `${when}Saved ${new Date().toISOString().slice(0, 16).replace("T", " ")} UTC.`));
    page.append(el("h2", "", "Question"), el("p", "q", entry.question || ""));
    if (entry.place) page.append(el("p", "muted", `Place selected: ${entry.place.name} (${entry.place.level})`));
    if (entry.example) page.append(el("p", "muted", "Example · written by the server from the tables, no model"));
    page.append(el("h2", "", "Answer"));
    const text = el("div", "answer-text");
    if (entry.text) markdown(text, entry.text); else text.append(el("p", "muted", "No text answer from the model."));
    page.append(text);
    const pub = entry.published;
    if (pub) {
      const r = el("section", "result");
      r.append(el("h2", "", pub.title || "Result"));
      const view = views.get(entry);
      if (view) {
        const svg = await view.toSVG().then(safeSvg).catch(() => null);
        if (svg) { const fig = el("div", "chart"); fig.append(svg); r.append(fig); }
      }
      if (pub.note) r.append(el("p", "note", pub.note));
      r.append(plainTable(pub));
      const tp = tableProvenance(pub);
      if (tp) r.append(tp);
      page.append(r);
    }
    [cautions(entry), documentsCited(entry), grounding(entry), answerProvenance(entry)].forEach((n) => { if (n) page.append(n); });
    const calls = entry.tool_calls || [];
    if (calls.length) {
      page.append(el("h2", "", `Tool calls (${calls.length})`));
      const ol = el("ol");
      calls.forEach((c) => {
        const li = el("li");
        li.append(el("code", "", c.tool), document.createTextNode(" " + Object.entries(c.args || {}).map(([k, v]) => `${k}=${v}`).join(", ")));
        ol.append(li);
      });
      page.append(ol);
    }
    page.append(el("p", "footer", "Figures are unweighted and preliminary, not official WFP results. Regional results are shared under WFP's agreement: keep them out of anything public. AI can make mistakes: check the sources."));
    return "<!doctype html>\n<html lang=\"en\">\n<head>\n<meta charset=\"utf-8\">\n"
      + `<meta http-equiv="Content-Security-Policy" content="${REPORT_CSP}">\n`
      + "<meta name=\"viewport\" content=\"width=device-width, initial-scale=1\">\n"
      + `<title>${escapeHtml("WFP Chad data assistant: " + (entry.question || "answer").slice(0, 80))}</title>\n`
      + `<style>\n${REPORT_CSS}\n</style>\n</head>\n<body>\n${page.outerHTML}\n</body>\n</html>\n`;
  }
  function reportButton(entry, index) {
    const b = el("button", "report", "Download the report (HTML)");
    b.type = "button";
    b.onclick = async () => {
      b.disabled = true;
      try {
        const d = new Date(), day = `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`;
        download(`wfp-chad-answer-${day}-${index + 1}.html`, await reportHtml(entry), "text/html");
      } finally { b.disabled = false; }
    };
    return b;
  }

  // Follow-up questions the server built from the answer's tool calls (wfp_agent/followups.py): a click asks one.
  function followupsBox(entry) {
    const list = entry.followups || [];
    if (!list.length) return null;
    const box = el("div", "followups");
    box.append(el("span", "followups-title", "Ask next"));
    list.forEach((q) => {
      const b = el("button", "followup", q);
      b.type = "button";
      b.onclick = () => { if (running) return; $("question").value = q; ask(q); $("question").value = ""; };
      box.append(b);
    });
    return box;
  }

  // An opinion on the answer: kept with the account on the server, to find weak answers and new eval questions.
  function feedbackBox(entry, index) {
    const box = el("div", "feedback");
    if (entry.feedback) { box.append(el("span", "muted", "Thank you: your opinion was saved.")); return box; }
    if (!current || !current.id) return box;
    box.append(el("span", "", "Was this answer useful?"));
    const comment = el("textarea");
    comment.rows = 2; comment.maxLength = 1000; comment.hidden = true;
    comment.placeholder = "Optional: what is wrong or missing?";
    const send = el("button", "small", "Send");
    send.type = "button"; send.hidden = true;
    let rating = null;
    const choose = (r, b) => {
      rating = r;
      box.querySelectorAll(".rate").forEach((x) => x.classList.toggle("on", x === b));
      comment.hidden = false; send.hidden = false; comment.focus();
    };
    [["up", "👍 Yes"], ["down", "👎 No"]].forEach(([r, label]) => {
      const b = el("button", "rate", label);
      b.type = "button"; b.setAttribute("aria-label", r === "up" ? "Useful" : "Not useful");
      b.onclick = () => choose(r, b);
      box.append(b);
    });
    send.onclick = async () => {
      send.disabled = true;
      const body = { chat_id: current.id, turn: index, rating, comment: comment.value.trim() };
      const res = await fetch("/api/feedback", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) }).catch(() => null);
      if (res && res.ok) { entry.feedback = rating; box.replaceWith(feedbackBox(entry, index)); }
      else { send.disabled = false; box.append(el("span", "error", " Not saved, try again.")); }
    };
    box.append(comment, send);
    return box;
  }

  function renderTurn(entry, index) {
    const turn = el("article", "turn");
    turn.append(el("div", "q", entry.question));
    if (entry.place) turn.append(el("p", "place-tag", `Place selected: ${entry.place.name} (${entry.place.level})`));
    if (entry.example) turn.append(el("p", "example-tag", "Example · written by the server from the tables, no model"));
    const a = el("div", "a");
    if (entry.error) a.append(el("p", "error", entry.error));
    else {
      const text = el("div", "answer-text");
      if (entry.text) markdown(text, entry.text);
      else text.append(el("p", "muted no-text", "No text answer from the model."));
      a.append(text);
      const pub = entry.published;
      if (pub) {
        const r = el("div", "result");
        r.append(el("h3", "", pub.title));
        if (pub.chart) {
          const c = el("div", "chart");
          r.append(c);
          requestAnimationFrame(() => window.wfpChart.draw(c, pub).then((view) => { if (view) views.set(entry, view); })
            .catch(() => c.replaceWith(el("p", "error", "The chart could not be drawn; the table below has the figures."))));
        }
        if (pub.note) r.append(el("p", "note", pub.note));
        r.append(table(pub));
        const tp = tableProvenance(pub);
        if (tp) r.append(tp);
        // A link back to the dashboard page that holds these figures (http or https only).
        if (pub.dashboard && /^https?:\/\//.test(pub.dashboard.url)) {
          const p = el("p", "dashboard-link");
          const link = el("a", "", `See it in the dashboard: ${pub.dashboard.page} page`);
          link.href = pub.dashboard.url; link.target = "_blank"; link.rel = "noopener";
          p.append(link);
          r.append(p);
        }
        a.append(r);
      }
      const k = cautions(entry);
      if (k) a.append(k);
      const dc = documentsCited(entry);
      if (dc) a.append(dc);
      const g = grounding(entry);
      if (g) a.append(g);
      const prov = answerProvenance(entry);
      if (prov) a.append(prov);
      a.append(sources(entry));
      const fu = followupsBox(entry);
      if (fu) a.append(fu);
      const downloads = el("div", "downloads");
      if (entry.tool_calls && entry.tool_calls.length) downloads.append(traceButton(entry));
      downloads.append(reportButton(entry, index));
      a.append(downloads);
      a.append(feedbackBox(entry, index));
    }
    turn.append(a);
    return turn;
  }

  function paintSidebar() {
    const ul = $("history");
    ul.textContent = "";
    chats.forEach((c) => {
      const li = el("li"), b = el("button", current && c.id === current.id ? "active" : "", c.title);
      b.type = "button";
      b.onclick = () => openChat(c.id);
      const del = el("button", "delete", "×");
      del.type = "button"; del.title = "Delete this chat"; del.setAttribute("aria-label", `Delete the chat ${c.title}`);
      del.onclick = () => deleteChat(c);
      li.append(b, del); ul.append(li);
    });
    const n = current ? current.turns.reduce((s, t) => s + (t.tool_calls || []).length, 0) : 0;
    $("tool-count").textContent = n;
    $("tool-note").textContent = n ? "In this chat" : "None in this chat";
  }
  function paintAll() {
    $("info").hidden = true;
    $("thread").hidden = false;
    const thread = $("thread");
    thread.textContent = "";
    $("welcome").hidden = !!(current && current.turns.length);
    if (current) current.turns.forEach((t, i) => thread.append(renderTurn(t, i)));
    paintSidebar();
    thread.lastElementChild && thread.lastElementChild.scrollIntoView({ block: "start" });
  }

  // The chats are kept with the account on the server; the browser keeps nothing.
  async function api(path, options) {
    const res = await fetch(path, options);
    if (res.status === 401) { boot(); throw new Error("Your session has ended: sign in again."); }
    const j = await res.json().catch(() => ({}));
    if (!res.ok) throw new Error(j.detail || `The server answered ${res.status}.`);
    return j;
  }
  async function loadChats() { chats = await api("/api/chats").catch(() => []); paintSidebar(); }
  async function openChat(id) {
    if (running) return;
    try { current = await api(`/api/chats/${encodeURIComponent(id)}`); } catch (e) { current = null; }
    paintAll();
  }
  async function deleteChat(c) {
    if (running || !window.confirm(`Delete the chat "${c.title}"?`)) return;
    await api(`/api/chats/${encodeURIComponent(c.id)}`, { method: "DELETE" }).catch(() => null);
    if (current && current.id === c.id) current = null;
    await loadChats();
    paintAll();
  }

  async function ask(question) {
    if (running) return;
    if (!current) current = { id: null, title: question.slice(0, 60), turns: [] };
    running = true;
    $("send").disabled = true;
    $("welcome").hidden = true; $("info").hidden = true; $("thread").hidden = false;
    // The place picked with "@" goes with this question only; the server checks it against the tables' places.
    const place = placeChoice;
    setPlace(null);
    const live = el("article", "turn");
    live.append(el("div", "q", question));
    const steps = el("ol", "steps");
    const wait = el("p", "working", "Working…");
    live.append(wait, steps);
    $("thread").append(live);
    live.scrollIntoView({ block: "start" });
    const entry = { question, tool_calls: [], ...(place ? { place } : {}) };
    let answered = false;
    try {
      const res = await fetch("/api/chat/stream", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ question, chat_id: current.id, ...(place ? { context: { place: place.code } } : {}) }) });
      if (res.status === 401) { boot(); throw new Error("Your session has ended: sign in again."); }
      if (!res.ok) { const j = await res.json().catch(() => ({})); throw new Error(j.detail || `The server answered ${res.status}.`); }
      const reader = res.body.getReader(), dec = new TextDecoder();
      let buf = "";
      for (;;) {
        const { done, value } = await reader.read();
        if (done) break;
        buf += dec.decode(value, { stream: true });
        let cut;
        while ((cut = buf.indexOf("\n\n")) >= 0) {
          const line = buf.slice(0, cut); buf = buf.slice(cut + 2);
          if (!line.startsWith("data: ")) continue;
          const ev = JSON.parse(line.slice(6));
          if (ev.type === "tool") { steps.append(el("li", "", `${ev.tool} ${Object.values(ev.args || {}).join(" · ")}`)); $("tool-count").textContent = Number($("tool-count").textContent) + 1; }
          if (ev.type === "answer") { const { type, chat_id, ...turn } = ev; Object.assign(entry, turn); current.id = chat_id; answered = true; }
          if (ev.type === "error") { entry.error = ev.message; current.id = ev.chat_id; }
        }
      }
      // An answer that arrived with no text still has its table and its cautions: only a missing answer is an error.
      if (!answered && !entry.error) entry.error = "The connection closed before an answer arrived.";
    } catch (e) {
      entry.error = e.message;
    }
    current.turns.push(entry);
    refreshUsage();
    running = false;
    $("send").disabled = false;
    live.remove();
    $("thread").append(renderTurn(entry, current.turns.length - 1));
    await loadChats();
    $("thread").lastElementChild.scrollIntoView({ block: "start" });
  }

  function showUsage(u) {
    if (!u) return;
    const left = Math.max(0, u.per_day - u.today);
    $("usage").textContent = `Questions today: ${u.today} of ${u.per_day}` + (left ? "" : " · limit reached, the example still works");
  }
  function refreshUsage() { fetch("/api/status").then((r) => r.json()).then((s) => showUsage(s.usage)).catch(() => {}); }

  // The fixed example: a new chat holding one answer written by the server, at no cost.
  async function showExample() {
    if (running) return;
    running = true;
    try {
      const j = await api("/api/example", { method: "POST" });
      current = { id: j.chat_id, title: "Example", turns: [j.turn] };
      await loadChats();
    } catch (e) {
      current = { id: null, title: "Example", turns: [{ question: "Example", error: e.message, tool_calls: [] }] };
    }
    running = false;
    paintAll();
  }

  // "How it works" and "Rounds and data", filled from /api/about.
  async function showInfo(kind) {
    const body = $("info-body");
    body.textContent = "";
    $("welcome").hidden = true; $("thread").hidden = true; $("info").hidden = false;
    const about = await api("/api/about").catch(() => ({}));
    const data = about.data || {}, lim = about.limits || {};
    if (kind === "how") {
      body.append($("how-it-works").content.cloneNode(true));
      body.querySelectorAll("[data-fill]").forEach((n) => {
        const k = n.dataset.fill, v = data[k] !== undefined ? data[k] : lim[k];
        if (v !== undefined && v !== null) n.textContent = String(v);
      });
      return;
    }
    body.append(el("h2", "", "Rounds and data"));
    body.append(el("p", "", data.merged_file
      ? `Merged file ${data.merged_file}: ${Number(data.households).toLocaleString("en-US")} households, ${data.columns} columns. Tables built ${String(data.built_at || "").slice(0, 10)} from the dashboard run of ${String(data.dashboard_run || "").slice(0, 10)}.`
      : "The agent's tables are not built: run python build_agent_data.py."));
    if (data.synthetic) body.append(el("p", "error", "SYNTHETIC DEMO DATA: every value is invented."));
    const agent = about.agent || {};
    body.append(el("p", "muted", `Assistant version ${agent.version || "unknown"}, commit ${String(agent.commit || "unknown").slice(0, 7)}. `
      + `Fingerprint of the tables: ${data.tables_fingerprint ? String(data.tables_fingerprint).slice(0, 12) : "not recorded (rebuild the tables)"}. `
      + "Each answer and each published table shows these, with the rounds it covers."));
    const rows = about.rounds || [];
    if (rows.length) {
      const names = { round_id: "Id", round: "Round", survey: "Survey", series: "Series", final_rows: "Households", regions: "Regions", date_p01: "Fieldwork from", date_p99: "to" };
      const cols = Object.keys(rows[0]);
      const t = el("table", "md"), head = t.createTHead().insertRow();
      cols.forEach((c) => head.append(el("th", "", names[c] || c)));
      const tb = t.createTBody();
      rows.forEach((r) => { const tr = tb.insertRow(); cols.forEach((c) => { tr.insertCell().textContent = fmt(r[c]); }); });
      const wrap = el("div", "table-wrap");
      wrap.append(t);
      body.append(wrap);
      body.append(el("p", "muted", "Post-harvest rounds: the baseline and the annual surveys. Lean-season rounds: the post-distribution monitoring (PDM). Compare within a series."));
    }
    body.append(el("h3", "", "The assistant's tools"));
    const ul = el("ul");
    (about.tools || []).forEach((t) => { const li = el("li"); li.append(el("code", "", t.name), document.createTextNode(" " + t.does)); ul.append(li); });
    body.append(ul);
  }

  function open(kind) {
    if (kind === "example") showExample(); else showInfo(kind);
  }

  function show(id) { ["lock", "change", "app"].forEach((x) => { $(x).hidden = x !== id; }); }

  // The password form: required while the password is temporary, optional from the side bar.
  function askNewPassword(required) {
    show("change");
    $("change-why").textContent = required ? "Your password is temporary: choose your own to continue." : "Change your password. Your other sessions will end.";
    $("change-cancel").hidden = required;
    $("pw-rule").textContent = `At least ${limits.password_min_chars || 10} characters, varied, without your email address.`;
    ["pw-current", "pw-new", "pw-again"].forEach((x) => { $(x).value = ""; });
    $("change-error").textContent = "";
    $("pw-current").focus();
  }

  function start(status) {
    show("app");
    limits = status.limits || limits;
    // Name and email on two lines: a long address is cut at the end of its own line, not the name.
    $("who").replaceChildren(el("span", "who-name", status.user.name), el("span", "who-email", status.user.email));
    const banner = $("banner");
    const notes = [];
    synthetic = !!(status.data && status.data.synthetic);
    if (synthetic) notes.push("SYNTHETIC DEMO DATA: every value is invented.");
    if (!status.data) notes.push("The agent's tables are not built: run python build_agent_data.py.");
    if (!status.has_api_key) notes.push("No ANTHROPIC_API_KEY is set: the assistant cannot answer yet.");
    banner.textContent = notes.join(" "); banner.hidden = !notes.length;
    if (status.data) $("kicker").textContent = `${status.data.rounds} rounds · ${Number(status.data.households).toLocaleString("en-US")} households · 2018–2023`;
    const box = $("examples");
    box.textContent = "";
    EXAMPLES.forEach(([title, q], i) => {
      const b = el("button", "example");
      b.type = "button";
      // The card shows the question it sends: a click asks it at once.
      const words = el("span", "example-words");
      words.append(el("span", "example-title", title), el("span", "example-q", q));
      b.append(el("span", "num", String(i + 1).padStart(2, "0")), words);
      b.onclick = () => { $("question").value = q; ask(q); $("question").value = ""; };
      box.append(b);
    });
    showUsage(status.usage);
    current = null;
    paintAll();
    loadChats();
  }

  document.querySelectorAll("[data-open]").forEach((b) => { b.onclick = () => open(b.dataset.open); });
  $("info-back").onclick = () => paintAll();
  $("ask").addEventListener("submit", (e) => { e.preventDefault(); const q = $("question").value.trim(); if (q) { $("question").value = ""; ask(q); } });
  // ---- "@" in the question box: the places of the tables ---------------------------------------------------------
  // Names and codes from /api/places; accents and case ignored when matching. Picking one replaces "@text" by its name
  // and shows it as a removable chip; the question is sent with its code.
  let places = null, placeChoice = null, placeMatches = [], placeActive = 0, placeAt = -1;
  const fold = (s) => String(s).normalize("NFD").replace(/[\u0300-\u036f]/g, "").toLowerCase();
  async function loadPlaces() {
    if (places) return places;
    const j = await api("/api/places").catch(() => null);
    if (j) places = j.places || [];
    return places || [];
  }
  function closePlaces() {
    const list = $("place-list");
    list.hidden = true; list.textContent = "";
    placeMatches = []; placeAt = -1;
    $("question").setAttribute("aria-expanded", "false");
    $("question").removeAttribute("aria-activedescendant");
  }
  function paintPlaces() {
    const list = $("place-list");
    list.textContent = "";
    placeMatches.forEach((p, i) => {
      const li = el("li", i === placeActive ? "active" : "");
      li.id = `place-option-${i}`;
      li.setAttribute("role", "option");
      li.setAttribute("aria-selected", String(i === placeActive));
      li.append(el("span", "place-name", p.name), el("span", "place-level", p.level));
      li.addEventListener("mousedown", (e) => { e.preventDefault(); pickPlace(p); });
      list.append(li);
    });
    list.hidden = false;
    $("question").setAttribute("aria-expanded", "true");
    $("question").setAttribute("aria-activedescendant", `place-option-${placeActive}`);
  }
  async function updatePlaces() {
    const known = await loadPlaces();
    const box = $("question"), upto = box.value.slice(0, box.selectionStart);
    const m = upto.match(/(?:^|\s)@([^\s@]{0,40})$/);
    if (!m || !known.length) { closePlaces(); return; }
    const q = fold(m[1]);
    placeMatches = known.filter((p) => fold(p.name).includes(q))
      .sort((a, b) => Number(!fold(a.name).startsWith(q)) - Number(!fold(b.name).startsWith(q))).slice(0, 8);
    if (!placeMatches.length) { closePlaces(); return; }
    placeAt = upto.length - m[1].length - 1;
    placeActive = 0;
    paintPlaces();
  }
  function setPlace(p) {
    placeChoice = p;
    const chip = $("place-chip");
    chip.textContent = "";
    chip.hidden = !p;
    if (!p) return;
    const remove = el("button", "", "×");
    remove.type = "button"; remove.setAttribute("aria-label", `Remove the place ${p.name}`);
    remove.onclick = () => { setPlace(null); $("question").focus(); };
    chip.append(el("span", "", `Place: ${p.name} (${p.level})`), remove);
  }
  function pickPlace(p) {
    const box = $("question"), end = box.selectionStart;
    if (placeAt < 0) return;
    box.value = box.value.slice(0, placeAt) + p.name + " " + box.value.slice(end);
    const caret = placeAt + p.name.length + 1;
    box.setSelectionRange(caret, caret);
    setPlace(p);
    closePlaces();
    box.focus();
  }
  $("question").addEventListener("input", updatePlaces);
  $("question").addEventListener("blur", closePlaces);
  $("question").addEventListener("keydown", (e) => {
    if (!$("place-list").hidden && placeMatches.length) {
      if (e.key === "ArrowDown" || e.key === "ArrowUp") {
        e.preventDefault();
        placeActive = (placeActive + (e.key === "ArrowDown" ? 1 : -1) + placeMatches.length) % placeMatches.length;
        paintPlaces();
        return;
      }
      if (e.key === "Enter" || e.key === "Tab") { e.preventDefault(); pickPlace(placeMatches[placeActive]); return; }
      if (e.key === "Escape") { e.preventDefault(); closePlaces(); return; }
    }
    if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); $("ask").requestSubmit(); }
  });
  $("new-chat").onclick = () => { if (!running) { current = null; paintAll(); $("question").focus(); } };
  $("lock").addEventListener("submit", async (e) => {
    e.preventDefault();
    const res = await fetch("/api/login", { method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ email: $("email").value, password: $("password").value }) });
    $("password").value = "";
    if (res.ok) { $("lock-error").textContent = ""; boot(); }
    else { const j = await res.json().catch(() => ({})); $("lock-error").textContent = j.detail || "Could not sign in."; }
  });
  $("change").addEventListener("submit", async (e) => {
    e.preventDefault();
    if ($("pw-new").value !== $("pw-again").value) { $("change-error").textContent = "The two new passwords differ."; return; }
    const res = await fetch("/api/password", { method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ current: $("pw-current").value, new: $("pw-new").value }) });
    const j = await res.json().catch(() => ({}));
    if (res.ok) { ["pw-current", "pw-new", "pw-again"].forEach((x) => { $(x).value = ""; }); boot(); }
    else $("change-error").textContent = j.detail || "Could not change the password.";
  });
  $("change-open").onclick = () => askNewPassword(false);
  $("change-cancel").onclick = () => show("app");
  $("sign-out").onclick = async () => {
    await fetch("/api/logout", { method: "POST" }).catch(() => null);
    chats = []; current = null; places = null;
    setPlace(null);
    $("thread").textContent = "";
    boot();
  };

  async function boot() {
    const status = await fetch("/api/status").then((r) => r.json()).catch(() => ({ locked: true }));
    if (status.locked) { show("lock"); $("email").focus(); }
    else if (status.user.must_change) askNewPassword(true);
    else start(status);
  }
  // Chats saved in the browser by earlier versions: they now live with the account.
  try { localStorage.removeItem("wfp-agent-chats"); } catch (e) { /* nothing to remove */ }
  boot();
})();
