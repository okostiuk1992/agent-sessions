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
  function session(project, key) {
    const tasks = project.tasks[key] || [];
    return [element("strong", "MemConstruct"), action("Project overview", project.overview),
      ...tasks.map(task => action("Task " + task, project.links[task]))];
  }
  function render() {
    for (const slot of document.querySelectorAll("[data-memory]")) {
      if (painted.get(slot) === projects) continue;
      painted.set(slot, projects);
      const key = slot.dataset.memory;
      const project = Object.values(projects).find(p => Object.hasOwn(p.sessions, key));
      const nodes = project ? session(project, key) : [];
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
