
(() => {
  const button = document.getElementById('collapse');
  const all = () => [...document.querySelectorAll('#results details[data-key]:not([hidden]),#transcript>.turn')];
  function sync() {
    button.hidden = !all().length;
    button.textContent = all().some(d => d.open) ? 'Collapse all' : 'Expand all';
  }
  button.onclick = () => {
    const open = !all().some(d => d.open);
    for (const d of all()) d.open = open;
    sync();
  };
  document.addEventListener('toggle', sync, true);
  document.addEventListener('groupschanged', sync);
  sync();
})();
