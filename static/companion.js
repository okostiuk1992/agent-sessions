(() => {
  let projects = {};
  let access = stored(sessionStorage, "memory-access", "");
  const ticket = new URLSearchParams(location.hash.slice(1)).get("memc");
  let locked = false;
  const painted = new WeakMap();
  const element = (tag, text, cls = "") => {
    const node = document.createElement(tag);
    node.className = cls;
    node.textContent = text;
    return node;
  };
  async function request(path, fields = {}) {
    const result = await fetch(path, { method: "POST", headers: { "X-Agent-Sessions": "1", "X-Memory-Access": access },
      body: new URLSearchParams(fields) });
    if (path === "/integration") {
      const wasLocked = locked;
      locked = result.status === 403 && Boolean(access || ticket);
      if (locked !== wasLocked) projects = {};
    }
    if (!result.ok) throw new Error("Disconnected");
    return result.json();
  }
  function action(label, key) {
    const button = element("button", label + " ↗", "alt");
    button.type = "button";
    button.addEventListener("click", async () => {
      button.disabled = true;
      const result = await request("/memory/open", { key }).catch(() => null);
      button.disabled = false;
      if (!result?.opened) button.textContent = "Cannot open MemConstruct. Try again.";
    });
    return button;
  }
  function summary(stats) {
    const label = [stats.delivered + " delivered", stats.created + " created", stats.verified + " verified",
      stats.candidates + " pending"].join(" · ");
    const item = element("span", label, "muted");
    item.title = "Counts include distinct memories from linked tasks. Verified memories are currently active. Pending memories need review.";
    return item;
  }
  function finish(project, key, tasks, changes, slotStamp) {
    const guide = element("div", "", "finish-session");
    guide.append(element("h3", "Finish session · optional checklist"));
    const steps = element("ol", "");
    const step = (label, ...controls) => {
      const row = element("li", "");
      row.append(element("span", label), ...controls);
      steps.append(row);
    };
    for (const text of ['Conversation reviewed', ...(changes ? ['Git changes checked'] : [])]) {
      const row = element('li', '');
      const label = element('label', '');
      const check = document.createElement('input');
      check.type = 'checkbox';
      const saved = 'check:' + key + ':' + slotStamp + ':' + text;
      check.checked = stored(sessionStorage, saved, false);
      check.onchange = () => sessionStorage.setItem(saved, JSON.stringify(check.checked));
      label.append(check, ' ' + text);
      row.append(label);
      steps.append(row);
    }

    const candidates = tasks.flatMap(task => project.review[task] || []);
    if (candidates.length) step("Verify proposed memories.", ...candidates.map(item => action("Review #" + item.id, item.link)));
    else step(tasks.length ? "No linked memories need verification." : "No recorded task matches this session.");
    if (tasks.length) step("Review task verdicts.", ...tasks.map(task => action(task + " · " + project.verdicts[task], project.links[task])));
    step("Choose verified memories to share, if needed.", action("Team sharing", project.sharing));
    const form = element("form", "");
    form.method = "post";
    form.action = "/reviewed";
    for (const [name, value] of [["stamp", slotStamp], ["tool", key.split(":")[0]], ["id", key.slice(key.indexOf(":") + 1)]]) {
      const field = element("input", "");
      field.type = "hidden";
      field.name = name;
      field.value = value;
      form.append(field);
    }
    form.append(element("button", "Mark session reviewed"),
      element("span", "This only clears the session from Ready for review.", "muted"));
    guide.append(steps, form);
    return guide;
  }
  function session(project, key, slot) {
    const compact = slot.classList.contains("memory-summary");
    const tasks = project.tasks[key] || [];
    const stats = project.indicators[key];
    const related = project.related?.[key] || [];
    if (compact) {
      const nodes = stats ? [summary(stats)] : [];
      if (related.length) nodes.push(element("span", (stats ? " · " : "") + related.length + " related to file overlaps", "muted"));
      return nodes;
    }
    const suggestions = related.map(item => {
      const row = element("div", "", "memory-line");
      row.append(element("code", item.path), element("span", "Matched domain " + item.domain, "muted"),
        action("#" + item.id + " · " + item.claim, item.link));
      return row;
    });
    const header = [element("strong", "MemConstruct")];
    if (stats && !project.sessions[key].parent) {
      header.push(element("span", project.sessions[key].tokens.toLocaleString() + " tokens today", "muted"));
    }
    if (stats) header.push(summary(stats));
    return [...header, action("Project overview", project.overview),
      ...(slot.hasAttribute("data-review") && project.sessions[key].status === "review"
        ? [finish(project, key, tasks, Number(slot.dataset.changes), slot.dataset.stamp)]
        : tasks.map(task => action("Task " + task + " · " + project.verdicts[task], project.links[task]))),
      ...(suggestions.length ? [element("strong", "Verified memories for overlapping files", "memory-line"), ...suggestions] : [])];
  }
  function scoped() {
    const filter = document.getElementById("proj")?.value;
    return Object.values(projects).filter(p => !filter || p.label === filter);
  }
  function attention() {
    const items = [];
    for (const project of scoped()) {
      if (!project.attention?.length) continue;
      const row = element("div", "", "memory-line");
      row.append(element("strong", project.label),
        ...project.attention.map(item => action(item.count + " · " + item.label, item.link)));
      items.push(row);
    }
    return items.length ? [element("h2", "MemConstruct · Needs attention"), ...items] : [];
  }
  function usage() {
    const rows = [];
    for (const project of scoped()) {
      for (const item of project.usage || []) {
        const {agent, sessions, tokens, stats, pass_rate} = item;
        const row = element("div", "", "memory-line");
        row.append(element("strong", project.label + " · " + agent),
          element("span", sessions + (sessions === 1 ? " chat" : " chats") + " · " + tokens.toLocaleString() + " tokens today"),
          summary(stats), element("span", stats.delivered && sessions ?
            (stats.delivered / sessions).toFixed(1) + " distinct deliveries per linked chat (group ratio)" :
            "No delivered memories"), element("span", stats.passed + " passed · " + stats.failed + " failed · " +
            (pass_rate == null ? "No verdicts" : pass_rate + "% pass rate")));
        rows.push(row);
      }
    }
    return rows.length ? [element("h2", "MemConstruct · Linked chats in the last 24 hours"),
      element("div", "Today’s tokens include sub-agents in the same repository. Memory counts cover linked tasks. The ratio divides unique delivered memories by linked chats across the group. Only tasks with verdicts contribute to the pass rate. These figures show association only.", "muted"),
      ...rows] : [];
  }
  function render() {
    for (const slot of document.querySelectorAll("[data-memory]")) {
      if (painted.get(slot) === projects) continue;
      painted.set(slot, projects);
      const key = slot.dataset.memory;
      let nodes;
      if (locked && key === "overview") {
        nodes = [element("strong", "MemConstruct"),
          element("span", "Open Overview in MemConstruct and select Connect Agent Sessions to view memory in a new tab.", "muted")];
      } else if (key === "usage") nodes = usage();
      else if (key === "overview") nodes = attention();
      else {
        const matches = Object.values(projects).filter(p => Object.hasOwn(p.sessions, key));
        nodes = matches.length === 1 ? session(matches[0], key, slot) : [];
      }
      slot.hidden = !nodes.length;
      slot.replaceChildren(...nodes);
    }
  }
  async function refresh() {
    const next = await request("/integration").catch(() => ({}));
    if (JSON.stringify(projects) !== JSON.stringify(next)) projects = next;
    render();
  }
  if (!document.querySelector("#workspace, #transcript")) return;
  new MutationObserver(changes => {
    if (changes.some(change => [...change.addedNodes].some(node =>
      node.nodeType === 1 && (node.matches("[data-memory]") || node.querySelector("[data-memory]"))))) render();
  }).observe(document.querySelector("main"), { childList: true, subtree: true });
  async function connect() {
    if (ticket) {
      history.replaceState(null, "", location.pathname + location.search);
      const grant = await request("/memory/connect", { ticket }).catch(() => null);
      if (grant) {
        access = grant.access;
        try { sessionStorage.setItem("memory-access", JSON.stringify(access)); }
        catch { /* The current page can use the grant without browser storage. */ }
      }
    }
    await refresh();
    setInterval(refresh, 12000);
  }
  connect();
})();
