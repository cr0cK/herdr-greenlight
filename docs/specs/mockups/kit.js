// The viewer checks the state tree before custom elements render their shadow roots.
window.KIT = {
  target: 'terminal',
  sdk: [],
  // MON-P1 sets tokensSource when it creates bin/greenlight/ui/tokens.py.
  rules: [
    {
      rule: 'A tap target in the narrow layout is at least 3 rows by 6 columns, 2 rows on the settings page.',
      check(el) {
        if (el.closest('x-page[layout="wide"]')) return false;
        if (!el.matches('x-button, x-toggle, x-pull-request, [data-goto]')) return false;
        return !el.matches('x-toggle, x-pull-request, x-button') ||
          Number(el.getAttribute('rows') ?? 3) < 3 || Number(el.getAttribute('cols') ?? 6) < 6;
      },
    },
    {
      rule: 'Color never says something alone. A sign or a word says it too.',
      check(el) {
        if (el.matches('x-quota')) return !el.getAttribute('percent') ||
          (el.getAttribute('tone') === 'stale' && !el.parentElement?.textContent.includes('last reading'));
        if (el.matches('x-checks')) return !/^(unavailable|none)$/.test(el.getAttribute('status')) && !el.getAttribute('counts');
        if (el.matches('x-message, x-label, x-check, x-toggle')) return !el.textContent.trim();
        return false; // Pull request and CI signs are built into their status variants.
      },
    },
    {
      rule: 'Only a label has a color of its own. Everything else uses theme colors by role.',
      check: el => !el.matches('x-label') && [...el.attributes].some(a =>
        /^(color|background|ink|swatch)$/.test(a.name) || /^#[0-9a-f]{6}$/i.test(a.value)),
    },
    {
      rule: 'Every size and position is a whole number of cells.',
      check: el => [...el.attributes].some(a =>
        /^(rows|cols|width|height|offset|row|column|gap|x|y)$/.test(a.name) && !/^\d+$/.test(a.value)),
    },
  ],
  tokens: {
    cell: '9px', row: '20px', 'font-size': '15px', 'font-family': '"Source Code Pro", monospace',
  },
  themes: {
    dark: {
      bg: '#10151d', danger: '#ff8087', success: '#58dba1', warning: '#f5c46b',
      link: '#89baff', branch: '#c4a4fd', accent: '#6edbdc', fg: '#e1e8f0',
      muted: '#9aaabd', removed: '#ff9c99', added: '#82efb4', draft: '#f5d490',
      code: '#dcb6ff', strong: '#ffffff',
    },
    light: {
      bg: '#fafbfd', danger: '#b41c38', success: '#087747', warning: '#925500',
      link: '#145cb0', branch: '#7443af', accent: '#00696e', fg: '#233142',
      muted: '#536477', removed: '#a72438', added: '#00683d', draft: '#834900',
      code: '#733b95', strong: '#0b1524',
    },
  },
  base: `body { margin: 0; background: var(--bg); color: var(--fg);
    font: var(--font-size)/var(--row) var(--font-family); font-variant-ligatures: none; }`,
  components: {},
};
