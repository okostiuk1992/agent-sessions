(() => {
  let projects = {};
  const painted = new WeakMap();
  const element = (tag, text, cls = "") => {
    const node = document.createElement(tag);
    node.className = cls;
    node.textContent = text;
    return node;
  };
  async function request(path, fields = {}) {
    const result = await fetch(path, { method: "POST", headers: { "X-Agent-Sessions": "1" },
      body: new URLSearchParams(fields) });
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
  function session(project, key, compact) {
    const tasks = project.tasks[key] || [];
    const stats = project.indicators[key];
    const related = project.related?.[key] || [];
    if (compact) {
      const nodes = stats ? [summary(stats)] : [];
      if (related.length) nodes.push(element("span", " · " + related.length + " related to file overlaps", "muted"));
      return nodes;
    }
    const suggestions = related.map(item => {
      const row = element("div", "", "memory-line");
      row.append(element("code", item.path), element("span", "Matched domain " + item.domain, "muted"),
        action("#" + item.id + " · " + item.claim, item.link));
      return row;
    });
    return [element("strong", "MemConstruct"), ...(stats && !project.sessions[key].parent ? [element("span", project.sessions[key].tokens.toLocaleString() + " tokens today", "muted")] : []), ...(stats ? [summary(stats)] : []), action("Project overview", project.overview),
      ...tasks.map(task => action("Task " + task + " · " + project.verdicts[task], project.links[task])),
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
          summary(stats), element("span", stats.passed + " passed · " + stats.failed + " failed · " +
            (pass_rate == null ? "No verdicts" : pass_rate + "% pass rate")));
        rows.push(row);
      }
    }
    return rows.length ? [element("h2", "MemConstruct · Linked chats in the last 24 hours"),
      element("div", "Tokens include sub-agents today. Memory counts cover linked tasks. Only tasks with verdicts contribute to the pass rate. These figures show association only.", "muted"),
      ...rows] : [];
  }
  function render() {
    for (const slot of document.querySelectorAll("[data-memory]")) {
      if (painted.get(slot) === projects) continue;
      painted.set(slot, projects);
      const key = slot.dataset.memory;
      const project = Object.values(projects).find(p => Object.hasOwn(p.sessions, key));
      const nodes = key === "usage" ? usage() : key === "overview" ? attention() : project ? session(project, key, slot.classList.contains("memory-summary")) : [];
      slot.hidden = !nodes.length;
      slot.replaceChildren(...nodes);
    }
  }
  async function refresh() {
    const next = await request("/integration").catch(() => ({}));
    if (JSON.stringify(projects) !== JSON.stringify(next)) projects = next;
    render();
  }
  new MutationObserver(render).observe(document.querySelector("main"), { childList: true, subtree: true });
  refresh();
  setInterval(refresh, 12000);
})();
