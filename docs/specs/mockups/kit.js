// The viewer checks the state tree before custom elements render their shadow roots.
(() => {
  const inset = 'padding-inline: calc(2 * var(--cell));';
  const line = 'height: var(--row); white-space: pre; overflow: hidden;';
  window.KIT = {
    target: 'terminal',
    sdk: [],
    tokensSource: 'bin/greenlight/ui/tokens.py',
    rules: [
      {
        rule: 'A tap target in the narrow layout is at least 3 rows by 6 columns, 2 rows on the settings page.',
        enforced: 'tests/test_kit_rules.py',
        check(el) {
          if (el.closest('x-page[layout="wide"]')) return false;
          if (!el.matches('x-button, x-toggle, x-pull-request, [data-goto]')) return false;
          return !el.matches('x-toggle, x-pull-request, x-button') ||
            Number(el.getAttribute('rows') ?? 3) < 3 || Number(el.getAttribute('cols') ?? 6) < 6;
        },
      },
      {
        rule: 'Color never says something alone. A sign or a word says it too.',
        enforced: 'tests/test_kit_rules.py',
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
        enforced: 'tests/test_kit_rules.py',
        check: el => !el.matches('x-label') && [...el.attributes].some(a =>
          /^(color|background|ink|swatch)$/.test(a.name) || /^#[0-9a-f]{6}$/i.test(a.value)),
      },
      {
        rule: 'Every size and position is a whole number of cells.',
        enforced: 'tests/test_kit_rules.py',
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
    components: {
      'x-page': {
        summary: 'Forty terminal rows with a fixed header',
        source: 'bin/greenlight/ui/components.py#Page',
        note: 'Adapts to any terminal size; shows Too small under 36x10, switches to wide at 100 columns, and wraps Page.footer like Message while reserving all rows it needs at the bottom.',
        attrs: { layout: ['narrow', 'wide'] },
        css: `:host { width: calc(48 * var(--cell)); height: calc(40 * var(--row));
          overflow: hidden; background: var(--bg); }
          :host([layout="wide"]) { width: calc(120 * var(--cell)); }`,
      },
      'x-header': {
        summary: 'Name, age and actions, or Back, a page title and the version',
        source: 'bin/greenlight/ui/components.py#Header',
        attrs: { layout: ['narrow', 'wide'] },
        props: ['age', 'repository', 'page', 'version'],
        note: 'The last action keeps the width of its longest text, so the one before never moves.',
        html: '<slot name="back"></slot><strong>{{repository}}{{page}}</strong><b>Greenlight</b><span>{{age}}</span>' +
          '<slot></slot><em>{{version}}</em><div>' + '─'.repeat(120) + '</div>',
        css: `:host { display: flex; align-items: center; margin-bottom: var(--row); height: calc(3 * var(--row));
          position: relative; color: var(--strong); }
          div { position: absolute; bottom: 0; width: 100%; pointer-events: none; ${line} color: var(--muted); }
          b { padding-left: calc(2 * var(--cell)); color: var(--accent); } strong:not(:empty) { ${inset} }
          span { flex: 1; padding-left: var(--cell); color: var(--muted); white-space: pre; }
          :host([layout="wide"]) span { padding-left: calc(2 * var(--cell)); }
          em:not(:empty) { ${inset} font-style: normal; color: var(--muted); }
          ::slotted(:not([slot]):last-child) { width: calc(13 * var(--cell)); }
          :host([repository]) b, :host([page]) b { display: none; }`,
      },
      'x-button': {
        summary: 'Header action, setting adjustment or Open on GitHub',
        source: 'bin/greenlight/ui/components.py#Button',
        note: 'Three rows of target. Open on GitHub looks two rows tall: half blocks fill half of the first and last. Default target identity derives from action plus payload and url.',
        attrs: { variant: ['primary', 'secondary'], size: ['standard'] },
        sample: 'Open on GitHub',
        css: `:host { display: grid; place-items: center; height: calc(3 * var(--row));
          font-weight: bold; cursor: pointer; }
          :host([variant="primary"]) { width: calc(24 * var(--cell)); margin-inline: calc(2 * var(--cell)); color: var(--bg);
            background: linear-gradient(var(--accent), var(--accent)) no-repeat center / 100% calc(2 * var(--row)); }
          :host([variant="secondary"]) { box-sizing: border-box;
            justify-items: end; padding-right: calc(2 * var(--cell)); color: var(--accent); }
          :host([slot="back"]) { width: calc(14 * var(--cell)); justify-items: start; padding-left: calc(2 * var(--cell)); }`,
      },
      'x-columns': {
        summary: 'List and quota/detail panes with independent clipping',
        source: 'bin/greenlight/ui/components.py#Columns',
        note: 'Splits any width >= 100 into two equal half-width viewports with the divider drawn on the last cell of the list trailing padding; the mockup footer attribute maps to Page.footer, which wraps and reserves its measured rows at the bottom.',
        attrs: { focus: ['list', 'detail'], footer: ['absent', 'present'] },
        html: '<div><slot name="list"></slot></div><aside><slot></slot></aside>',
        css: `:host { display: grid; grid-template-columns: repeat(2, calc(60 * var(--cell)));
          height: calc(36 * var(--row)); } :host([footer="present"]) { height: calc(35 * var(--row)); }
          div, aside { overflow: hidden; } div { position: relative; }
          /* The last cell of the list's trailing padding holds the divider. */
          div::after { position: absolute; top: 0; right: 0; pointer-events: none;
            width: var(--cell); white-space: pre; color: var(--muted);
            content: "${Array(36).fill('│').join('\\A ')}"; }
          :host([focus="detail"]) div::after { color: var(--accent);
            content: "${Array(36).fill('┃').join('\\A ')}"; }`,
      },
      'x-viewport': {
        summary: 'Scrollable page below the header',
        source: 'bin/greenlight/ui/components.py#Viewport',
        attrs: { offset: ['0', '9', '10'] },
        note: 'Offset counts rows scrolled out of view; ScrollState tracks the first visible child and row (ScrollAnchor) across resizes and reconciles clamped offsets.',
        html: '<div><slot></slot></div>',
        css: `:host { overflow: hidden; }
          :host([offset="9"]) div { margin-top: calc(-9 * var(--row)); }
          :host([offset="10"]) div { margin-top: calc(-10 * var(--row)); }`,
      },
      'x-heading': {
        summary: 'Section name, owner and count, or repository',
        source: 'bin/greenlight/ui/components.py#Heading',
        sample: 'avery · 5',
        html: '<b><slot></slot></b><span>' + '─'.repeat(60) + '</span>',
        css: `:host { ${inset} ${line} display: flex; gap: var(--cell); color: var(--accent); }
          span { overflow: hidden; color: var(--muted); }`,
      },
      'x-message': {
        summary: 'Reading, empty state or problem',
        source: 'bin/greenlight/ui/components.py#Message',
        note: 'Wraps words cleanly; gap is "none" or "row" in Python.',
        attrs: { tone: ['muted', 'warning', 'danger'], indent: ['normal'], gap: ['0', '1'] },
        sample: 'Loading…',
        css: `:host { ${inset} color: var(--muted); }
          :host([gap="1"]) { padding-bottom: var(--row); }
          :host([tone="warning"]) { color: var(--warning); }
          :host([tone="danger"]) { color: var(--danger); }`,
      },
      'x-wide-char': {
        summary: 'Double-width terminal character',
        source: 'bin/greenlight/ui/text.py#display_width',
        note: 'Measured per grapheme cluster matching herdr (lone regional indicator = 2, default-wide emoji + U+FE0E = 1, soft hyphen = 1, emoji-only ZWJ joining); Grid repositions the cursor after non-plain-ASCII cells.',
        sample: '雪',
        css: ':host { display: inline-block; width: calc(2 * var(--cell)); vertical-align: top; }',
      },
    },
  };
})();
