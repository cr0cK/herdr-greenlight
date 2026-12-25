// The viewer checks the state tree before custom elements render their shadow roots.
(() => {
  const statuses = {
    failed: ['●', 'danger', 'Checks failed', 'danger'],
    pending: ['●', 'warning', 'Checks in progress', 'warning'],
    cancelled: ['⊘', 'muted', 'Checks cancelled', 'neutral'],
    passed: ['●', 'success', 'Checks green', 'success'],
    skipped: ['–', 'muted', 'Checks skipped', 'neutral'],
    unavailable: ['?', 'muted', 'Checks unavailable', 'neutral'],
    none: ['●', 'muted', 'No checks', 'neutral'],
  };
  const status = Object.keys(statuses);
  const signs = Object.entries(statuses).map(([key, [sign, role, , color]]) => `
    :host([status="${key}"]) .ci { color: var(--${role}); }
    :host([status="${key}"]) .badge.ci { background: var(--badge-${color}); }
    :host([status="${key}"]) .sign::before { content: "${sign}"; color: var(--sign-${color}); }
    :host([status="${key}"]) .${key} { display: inline; }`).join('');
  // The GNOME extension's colors, identical in both themes.
  const signColors = { success: '#26a269', warning: '#e5a50a', danger: '#e01b24', neutral: '#77767b' };
  const badgeColors = { number: '#3c5268', ready: '#315b7e', neutral: '#55565e', success: '#276746',
    warning: '#805d0c', danger: '#922c31' };
  const prefixed = (prefix, colors) =>
    Object.fromEntries(Object.entries(colors).map(([key, value]) => [prefix + key, value]));
  // A filled background ends in half cells.
  const filled = 'padding-inline: calc(var(--cell) / 2); margin-inline: calc(var(--cell) / 2);';
  // Sample GitHub data, identical in both themes. The terminal reads these from each PR.
  const labels = { fix: '#ffd0c9', ui: '#50389b', tests: '#b8e4ff', docs: '#21594b', build: '#ffe099' };
  const badges = Object.entries(labels).map(([key, hex]) => {
    const [r, g, b] = hex.slice(1).match(/../g).map(v => parseInt(v, 16));
    const ink = (299*r + 587*g + 114*b) > 150000 ? 'label-dark' : 'label-light';
    return `:host([swatch="${key}"]) { background: var(--label-${key}); color: var(--${ink}); }`;
  }).join('');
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
        rule: 'Only a label, a badge and a status sign have a color of their own. Everything else uses theme colors by role.',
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
      ...prefixed('label-', labels), ...prefixed('sign-', signColors), ...prefixed('badge-', badgeColors),
      'label-dark': '#10151d', 'label-light': '#ffffff',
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
        note: 'Adapts to any terminal size; shows Too small under 36x10, switches to wide at 100 columns, supports Page.banner below the header, and wraps Page.footer like Message while reserving all rows it needs at the bottom.',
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
      'x-split-header': {
        summary: 'One header over each column',
        source: 'bin/greenlight/ui/components.py#Page',
        note: 'Page.right_header: the page draws it over the right column, in place of the right half of its header.',
        html: '<slot></slot><slot name="right"></slot>',
        css: ':host { display: grid; grid-template-columns: repeat(2, calc(60 * var(--cell))); }',
      },
      'x-button': {
        summary: 'Header action, setting adjustment or Open on GitHub',
        source: 'bin/greenlight/ui/components.py#Button',
        note: 'Three rows of target, two for adjustments. Open on GitHub looks two rows tall: half blocks fill half of the first and last. Default target identity derives from action plus payload and url.',
        attrs: { variant: ['primary', 'secondary'], size: ['standard', 'adjustment'] },
        sample: 'Open on GitHub',
        css: `:host { display: grid; place-items: center; height: calc(3 * var(--row));
          font-weight: bold; cursor: pointer; }
          :host([variant="primary"]) { width: calc(24 * var(--cell)); margin-inline: calc(2 * var(--cell)); color: var(--bg);
            background: linear-gradient(var(--success), var(--success)) no-repeat center / 100% calc(2 * var(--row)); }
          :host([variant="secondary"]) { box-sizing: border-box;
            justify-items: end; padding-right: calc(2 * var(--cell)); color: var(--accent); }
          :host([size="adjustment"]) { width: calc(6 * var(--cell)); height: calc(2 * var(--row)); align-items: start; }
          :host([slot="back"]) { width: calc(14 * var(--cell)); justify-items: start; padding-left: calc(2 * var(--cell)); }`,
      },
      'x-settings': {
        source: 'bin/greenlight/ui/components.py#Settings',
        note: 'Settings is a width-limited Viewport in the terminal.',
        summary: 'Settings page with controls kept near their labels',
        css: ':host { max-width: calc(60 * var(--cell)); }',
      },
      'x-setting': {
        source: 'bin/greenlight/ui/components.py#Setting',
        summary: 'One setting with up to two actions: less and more, or up and down',
        note: 'Two rows, the second blank. The box is a target up to the first action.',
        attrs: { selected: ['no', 'yes'] },
        html: '<div><slot></slot></div><slot name="first"></slot><slot name="second"></slot>',
        css: `:host { display: grid; grid-template-columns: auto repeat(2, calc(6 * var(--cell))); }
          div { grid-column: 1; grid-row: 1; position: relative; }
          :host([selected="yes"]) div::before { content: "▌"; color: var(--accent);
            position: absolute; top: 0; pointer-events: none; }
          ::slotted([slot="first"]) { grid-column: 2; grid-row: 1; }
          ::slotted([slot="second"]) { grid-column: 3; grid-row: 1; }`,
      },
      'x-toggle': {
        source: 'bin/greenlight/ui/components.py#Toggle',
        summary: 'Include or leave out an agent, account or repository',
        attrs: { checked: ['yes', 'no'], kind: ['agent', 'account', 'repository'] },
        sample: 'Claude',
        html: '<b></b> <slot></slot>',
        css: `:host { ${inset} display: block; padding-bottom: var(--row); cursor: pointer; white-space: pre; }
          b::before { content: "[x]"; color: var(--success); }
          :host([checked="no"]) b::before { content: "[ ]"; color: var(--muted); }
          :host([kind="account"]) { font-weight: bold; }
          :host([kind="repository"]) { padding-left: calc(4 * var(--cell)); }`,
      },
      'x-threshold': {
        source: 'bin/greenlight/ui/components.py#Threshold',
        summary: 'Usage percentage at which the warning starts',
        props: ['percent'],
        html: 'Yellow from <b>{{percent}} %</b>',
        css: `:host { ${inset} padding-bottom: var(--row); } b { color: var(--warning); }`,
      },
      'x-columns': {
        summary: 'List and quota/detail panes with independent clipping',
        source: 'bin/greenlight/ui/components.py#Columns',
        note: 'Splits any width >= 100 into two equal half-width viewports with the divider drawn on the last cell of the list trailing padding and bottom-layer pane targets for focus; the mockup footer attribute maps to Page.footer.',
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
        note: 'Offset counts rows scrolled out of view; ScrollState keeps the first visible child (by identity key or index) and row in view across refreshes and resizes.',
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
      'x-quotas': {
        source: 'bin/greenlight/ui/components.py#quota_section',
        note: 'Python returns individually anchored rows and a trailing gap.',
        summary: 'Agent windows in command order',
        css: ':host { padding-bottom: var(--row); }',
      },
      'x-agent': {
        source: 'bin/greenlight/ui/components.py#AgentName',
        note: 'The name and window rows are siblings in the viewport.',
        summary: 'Agent name and readings',
        props: ['name'],
        html: '<b>{{name}}</b><slot></slot>',
        css: 'b { ' + inset + 'color: var(--strong); }',
      },
      'x-quota': {
        source: 'bin/greenlight/ui/components.py#QuotaGauge',
        note: 'Python fits the bar and reset to the available cells and draws the pace mark from the elapsed share.',
        summary: 'Usage, pace and reset of a single window',
        attrs: { tone: ['normal', 'warning', 'full', 'stale'] },
        props: ['window', 'percent', 'reset', 'used', 'rest'],
        html: '<span>{{window}}</span><b>{{used}}<span>{{rest}}</span></b><strong>{{percent}} %</strong><span>{{reset}}</span>',
        css: `:host { ${line} display: grid; padding-left: calc(4 * var(--cell));
          grid-template-columns: calc(6 * var(--cell)) calc(12 * var(--cell)) calc(6 * var(--cell)) auto;
          color: var(--success); }
          span { color: var(--muted); } strong { text-align: right; }
          :host > span:last-child { padding-left: calc(2 * var(--cell)); }
          :host([tone="warning"]) { color: var(--warning); }
          :host([tone="full"]) { color: var(--danger); }
          :host([tone="stale"]) { color: var(--muted); }`,
      },
      'x-message': {
        summary: 'Reading, empty state or problem',
        source: 'bin/greenlight/ui/components.py#Message',
        note: 'Wraps words cleanly; gap is "none" or "row" in Python.',
        attrs: { tone: ['muted', 'warning', 'danger'], indent: ['normal', 'agent'], gap: ['0', '1'] },
        sample: 'Loading…',
        css: `:host { ${inset} color: var(--muted); }
          :host([indent="agent"]) { white-space: pre-wrap; padding-left: calc(4 * var(--cell)); }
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
      'x-label': {
        summary: 'GitHub label with brightness-based text',
        source: 'bin/greenlight/ui/components.py#Label',
        note: 'Takes the 6-hex GitHub color (swatch_hex) and picks dark or light ink by ITU-R BT.601 brightness > 150, falling back to a dim reverse neutral badge when missing or malformed; drawn in reverse under NO_COLOR.',
        attrs: { swatch: ['neutral', ...Object.keys(labels)] },
        sample: 'fix',
        css: `:host { display: inline-block; ${filled}
          background: var(--muted); color: var(--bg); } ${badges}`,
      },
      'x-pull-request': {
        summary: 'Three-row list target with badges and labels',
        source: 'bin/greenlight/ui/components.py#PullRequestItem',
        note: 'Row 0: the status sign, the number, the title cut before the CI badge at the right edge. Row 1: the repository, Ready or Draft, the counts that are not zero, the labels and +N, and the age at the right edge. A line too short drops the labels, then the counts from the last but the one that names a failed or pending status, then cuts the repository, then drops Ready or Draft. Its badges are Badge in components.py. Selection bar appears on both text rows.',
        attrs: { status, selection: ['off', 'active', 'inactive'], draft: ['no', 'yes'] },
        props: ['number', 'repo', 'count', 'failed', 'pending', 'skipped', 'cancelled', 'age'],
        html: '<div><b class="gutter"></b><b class="sign"></b><b class="badge number">#{{number}}</b> <slot name="title"></slot><b class="badge ci"><em>CI {{count}}</em></b></div>' +
          '<div><b class="gutter"></b>  {{repo}}<b class="badge state"></b>' +
          ['failed', 'pending', 'skipped', 'cancelled'].map(key => `<b class="badge n-${key}">{{${key}}} ${key}</b>`).join('') +
          ' <slot></slot><span>{{age}}</span></div>',
        css: `${signs}
          :host { display: block; height: calc(3 * var(--row)); cursor: pointer; }
          div { ${line} position: relative; } .gutter, .sign { display: inline-block; width: calc(2 * var(--cell)); }
          div + div { color: var(--muted); }
          span, .badge.ci { position: absolute; right: calc(2 * var(--cell)); }
          .badge { display: inline-block; ${filled} color: var(--label-light); }
          div + div .badge { margin-left: calc(1.5 * var(--cell)); }
          .badge.ci { margin-right: calc(var(--cell) / 2); color: var(--label-light) !important; }
          .number { background: var(--badge-number); }
          .state { background: var(--badge-ready); } .state::before { content: "Ready"; }
          :host([draft="yes"]) .state { background: var(--badge-neutral); }
          :host([draft="yes"]) .state::before { content: "Draft"; }
          .n-failed { background: var(--badge-danger); } .n-pending { background: var(--badge-warning); }
          .n-skipped, .n-cancelled { background: var(--badge-neutral); }
          ${['failed', 'pending', 'skipped', 'cancelled'].map(key => `:host(:not([${key}])) .n-${key}`).join(', ')} { display: none; }
          :host([selection="inactive"]) .gutter::before { content: "│"; color: var(--muted); }
          :host([selection="active"]) .gutter::before { content: "▌"; color: var(--accent); }
          em { font-style: normal; } :host([status="none"]) em { display: none; }
          :host([status="none"]) .badge.ci::after { content: "No CI"; }`,
      },
      'x-title': {
        summary: 'Pull request title, shortened in the list and complete in detail',
        source: 'bin/greenlight/ui/components.py#Title',
        note: 'Used as a standalone wrapped bold component in the detail view; PullRequestItem truncates the list title inline.',
        css: ':host { display: inline-block; vertical-align: top; font-weight: bold; color: var(--strong); } :host(:not([slot])) { display: block; ' + inset + '}',
      },
      'x-metadata': {
        summary: 'State, author, branches, diff and labels',
        source: 'bin/greenlight/ui/components.py#Metadata',
        note: 'Wraps whole pieces (state/author/age, branches and +added −removed, labels and +N) cleanly down to 36 columns, cutting only a piece wider than the line.',
        attrs: { state: ['Open', 'Draft'] },
        props: ['author', 'age', 'head', 'base', 'added', 'removed'],
        html: '<b>{{state}}</b> · {{author}} · {{age}}<div>{{head}} → {{base}}  <b>+{{added}}</b> <span>−{{removed}}</span></div><slot></slot>',
        css: `:host { ${inset} color: var(--muted); } div { color: var(--branch); }
          b { color: var(--success); } :host([state="Draft"]) > b { color: var(--draft); }
          div b { color: var(--added); } span { color: var(--removed); }`,
      },
      'x-checks': {
        summary: 'CI result and check counts',
        source: 'bin/greenlight/ui/components.py#Checks',
        note: 'Computes proportional ▅/▁ bar segments from integer counts, wraps counts whole pieces at a time, and lists up to 5 failed and 5 pending CheckItems with +N more from totals.',
        attrs: { status },
        props: ['passed', 'failed', 'pending', 'rest', 'counts'],
        html: '<b class="ci sign">' + status.map(key => `<span class="${key}"> ${statuses[key][2]}</span>`).join('') +
          '</b><div><i>{{passed}}</i><i>{{failed}}</i><i>{{pending}}</i>{{rest}}</div>{{counts}}<slot></slot>',
        css: `span { display: none; } ${signs} :host { ${inset} padding-block: var(--row); } div { color: var(--muted); }
          :host([status="unavailable"]) div, :host([status="none"]) div { display: none; }
          i { font-style: normal; color: var(--success); } i+i { color: var(--danger); } i+i+i { color: var(--warning); }`,
      },
      'x-check': {
        summary: 'Failed or pending check name',
        source: 'bin/greenlight/ui/components.py#CheckItem',
        note: 'Wraps long check names with hanging indent aligned after the status sign.',
        attrs: { status: ['failed', 'pending'] },
        html: '<b class="ci sign"></b> <slot></slot>',
        css: signs + ':host([status="failed"]) .sign::before { content: "✗"; }',
      },
      'x-description': {
        summary: 'Rendered Markdown body',
        source: 'bin/greenlight/ui/components.py#Description',
        note: 'Renders parsed MarkdownBlock sequences with OSC 8 links and inline_link HitTargets for http/https links.',
        css: ':host { ' + inset + 'padding-block: var(--row); white-space: pre-wrap; }',
      },
      'x-text': {
        summary: 'Markdown emphasis, code, quote, link or rule',
        source: 'bin/greenlight/ui/components.py#TextSpan',
        note: 'Supports all seven variants plus plain; http/https link spans carry OSC 8 URLs.',
        attrs: { variant: ['heading', 'bold', 'italic', 'quote', 'code', 'link', 'rule'] },
        sample: 'Summary',
        css: `:host { display: inline-block; vertical-align: top; } :host([variant="heading"]), :host([variant="bold"]) { font-weight: bold; }
          :host([variant="italic"]) { font-style: italic; }
          :host([variant="heading"]) { color: var(--accent); } :host([variant="quote"]), :host([variant="rule"]) { color: var(--muted); }
          :host([variant="code"]) { color: var(--code); } :host([variant="link"]) { text-decoration: underline; color: var(--link); }`,
      },
    },
  };
})();
