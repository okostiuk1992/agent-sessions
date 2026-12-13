const theme = document.getElementById('theme');
theme.value = ['light','dark'].includes(document.documentElement.dataset.theme) ? document.documentElement.dataset.theme : 'system';
theme.onchange = () => {
  document.documentElement.dataset.theme = theme.value;
  localStorage.setItem('theme', JSON.stringify(theme.value));
};
