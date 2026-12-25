// MON additions. The sign and its theme role always change together.
(() => {
  const statuses = {
    failed: ['✗', 'danger', 'Checks failed'],
    pending: ['●', 'warning', 'Checks in progress'],
    cancelled: ['⊘', 'muted', 'Checks cancelled'],
    passed: ['✓', 'success', 'Checks green'],
    skipped: ['–', 'muted', 'Checks skipped'],
    unavailable: ['?', 'muted', 'Checks unavailable'],
    none: ['·', 'muted', 'No checks'],
  };
  const status = Object.keys(statuses);
  const signs = Object.entries(statuses).map(([key, [sign, role]]) => `
    :host([status="${key}"]) .ci { color: var(--${role}); }
    :host([status="${key}"]) .sign::before { content: "${sign}"; }
    :host([status="${key}"]) .${key} { display: inline; }`).join('');
  // Sample GitHub data, identical in both themes. The terminal reads these from each PR.
  const labels = { fix: '#ffd0c9', ui: '#50389b', tests: '#b8e4ff', docs: '#21594b', build: '#ffe099' };
  const badges = Object.entries(labels).map(([key, hex]) => {
    const [r, g, b] = hex.slice(1).match(/../g).map(v => parseInt(v, 16));
    const ink = (299*r + 587*g + 114*b) > 150000 ? 'label-dark' : 'label-light';
    return `:host([swatch="${key}"]) { background: var(--label-${key}); color: var(--${ink}); }`;
  }).join('');
  const inset = 'padding-inline: calc(2 * var(--cell));';
  const line = 'height: var(--row); white-space: pre; overflow: hidden;';
  (window.KIT_ADD = window.KIT_ADD || []).push({
    spec: 'MON',
    tokens: {
      ...Object.fromEntries(Object.entries(labels).map(([key, value]) => ['label-' + key, value])),
      'label-dark': '#10151d', 'label-light': '#ffffff',
      'setting-top': '20px', // Blank row above a setting's text; the wide page has none.
    },
    components: {
      'x-page': {
        summary: 'Forty terminal rows with a fixed header',
        attrs: { layout: ['narrow', 'wide'] },
        css: `:host { width: calc(48 * var(--cell)); height: calc(40 * var(--row));
          overflow: hidden; background: var(--bg); }
          :host([layout="wide"]) { width: calc(120 * var(--cell)); }`,
      },
      'x-header': {
        summary: 'Name, age and actions, or Back, a page title and the version',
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
        note: 'Three rows of target. Open on GitHub looks two rows tall: half blocks fill half of the first and last.',
        attrs: { variant: ['primary', 'secondary'], size: ['standard', 'adjustment'] },
        sample: 'Open on GitHub',
        css: `:host { display: grid; place-items: center; height: calc(3 * var(--row));
          font-weight: bold; cursor: pointer; }
          :host([variant="primary"]) { width: calc(24 * var(--cell)); margin-inline: calc(2 * var(--cell)); color: var(--bg);
            background: linear-gradient(var(--accent), var(--accent)) no-repeat center / 100% calc(2 * var(--row)); }
          :host([variant="secondary"]) { box-sizing: border-box;
            justify-items: end; padding-right: calc(2 * var(--cell)); color: var(--accent); }
          :host([slot="back"]) { width: calc(14 * var(--cell)); justify-items: start; padding-left: calc(2 * var(--cell)); }
          :host([size="adjustment"]) { width: calc(6 * var(--cell)); height: auto; align-self: stretch;
            align-items: start; padding-top: var(--setting-top); }
          :host([aria-disabled="true"]) { cursor: default; }`,
      },
      'x-columns': {
        summary: 'List and quota/detail panes with independent clipping',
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
        attrs: { offset: ['0', '10'] },
        note: 'Offset counts rows already scrolled out of view.',
        html: '<div><slot></slot></div>',
        css: `:host { overflow: hidden; }
          :host([offset="10"]) div { margin-top: calc(-10 * var(--row)); }`,
      },
      'x-settings': {
        summary: 'Settings page with controls kept near their labels',
        note: 'A control takes three rows for a finger, two in the wide layout.',
        attrs: { layout: ['narrow', 'wide'] },
        css: `:host { max-width: calc(60 * var(--cell)); }
          :host([layout="wide"]) { --setting-top: 0px; }`,
      },
      'x-setting': {
        summary: 'One setting with up to two actions: less and more, or up and down',
        attrs: { selected: ['no', 'yes'] },
        html: '<div><slot></slot></div><slot name="first"></slot><slot name="second"></slot>',
        css: `:host { display: grid; grid-template-columns: auto repeat(2, calc(6 * var(--cell))); }
          div { grid-column: 1; grid-row: 1; position: relative; }
          :host([selected="yes"]) div::before { content: "▌"; color: var(--accent);
            position: absolute; top: var(--setting-top); pointer-events: none; }
          ::slotted([slot="first"]) { grid-column: 2; grid-row: 1; }
          ::slotted([slot="second"]) { grid-column: 3; grid-row: 1; }`,
      },
      'x-toggle': {
        summary: 'Include or leave out an agent, account or repository',
        attrs: { checked: ['yes', 'no'], kind: ['agent', 'account', 'repository'] },
        sample: 'Claude',
        html: '<b></b> <slot></slot>',
        css: `:host { ${inset} display: block; padding-block: var(--setting-top) var(--row); cursor: pointer; white-space: pre; }
          b::before { content: "[x]"; color: var(--success); }
          :host([checked="no"]) b::before { content: "[ ]"; color: var(--muted); }
          :host([kind="account"]) { font-weight: bold; }
          :host([kind="repository"]) { padding-left: calc(4 * var(--cell)); }`,
      },
      'x-threshold': {
        summary: 'Usage percentage at which the warning starts',
        props: ['percent'],
        html: 'Yellow from <b>{{percent}} %</b>',
        css: `:host { ${inset} padding-block: var(--setting-top) var(--row); } b { color: var(--warning); }`,
      },
      'x-heading': {
        summary: 'Section name, owner and count, or repository',
        sample: 'avery · 5',
        html: '<b><slot></slot></b><span>' + '─'.repeat(60) + '</span>',
        css: `:host { ${inset} ${line} display: flex; gap: var(--cell); color: var(--accent); }
          span { overflow: hidden; color: var(--muted); }`,
      },
      'x-message': {
        summary: 'Reading, empty state or problem',
        attrs: { tone: ['muted', 'warning', 'danger'], indent: ['normal', 'agent'], gap: ['0', '1'] },
        sample: 'Loading…',
        css: `:host { ${inset} color: var(--muted); }
          :host([gap="1"]) { padding-bottom: var(--row); }
          :host([indent="agent"]) { white-space: pre-wrap; padding-left: calc(4 * var(--cell)); }
          :host([tone="warning"]) { color: var(--warning); }
          :host([tone="danger"]) { color: var(--danger); }`,
      },
      'x-quotas': {
        summary: 'Agent windows in command order',
        css: ':host { padding-bottom: var(--row); }',
      },
      'x-agent': {
        summary: 'Agent name and readings',
        props: ['name'],
        html: '<b>{{name}}</b><slot></slot>',
        css: 'b { ' + inset + 'color: var(--strong); }',
      },
      'x-quota': {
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
      'x-label': {
        summary: 'GitHub label with brightness-based text',
        attrs: { swatch: ['neutral', ...Object.keys(labels)] },
        sample: 'fix',
        css: `:host { display: inline-block; padding-inline: var(--cell);
          background: var(--muted); color: var(--bg); } ${badges}`,
      },
      'x-pull-request': {
        summary: 'Three-row list target with check summary and labels',
        attrs: { status, selection: ['off', 'active', 'inactive'], draft: ['no', 'yes'] },
        props: ['number', 'repo', 'count', 'age'],
        html: '<div><b class="gutter"></b><b class="ci sign"></b><strong>#{{number}}</strong> <slot name="title"></slot></div>' +
          '<div><b class="gutter"></b>  {{repo}}<span></span>  <b class="ci summary"><em>CI {{count}}</em></b>  {{age}}  <slot></slot></div>',
        css: `${signs}
          :host { padding-right: calc(2 * var(--cell)); display: block; height: calc(3 * var(--row)); cursor: pointer; }
          div { ${line} } .gutter, .sign { display: inline-block; width: calc(2 * var(--cell)); }
          strong { color: var(--strong); } div + div { color: var(--muted); }
          :host([draft="yes"]) span::after { content: "  Draft"; color: var(--draft); }
          :host([selection="inactive"]) .gutter::before { content: "│"; color: var(--muted); }
          :host([selection="active"]) .gutter::before { content: "▌"; color: var(--accent); }
          :host([status="none"]) .summary em { display: none; }
          em { font-style: normal; }
          :host([status="none"]) .summary::after { content: "No checks"; color: var(--muted); font-weight: bold; }`,
      },
      'x-title': {
        summary: 'Pull request title, shortened in the list and complete in detail',
        css: ':host { display: inline-block; vertical-align: top; } :host(:not([slot])) { display: block; ' + inset + 'font-weight: bold; color: var(--strong); }',
      },
      'x-wide-char': {
        summary: 'Double-width terminal character',
        sample: '雪',
        css: ':host { display: inline-block; width: calc(2 * var(--cell)); vertical-align: top; }',
      },
      'x-metadata': {
        summary: 'State, author, branches, diff and labels',
        attrs: { state: ['Open', 'Draft'] },
        props: ['author', 'age', 'head', 'base', 'added', 'removed'],
        html: '<b>{{state}}</b> · {{author}} · {{age}}<div>{{head}} → {{base}}  <b>+{{added}}</b> <span>−{{removed}}</span></div><slot></slot>',
        css: `:host { ${inset} color: var(--muted); } div { color: var(--branch); }
          b { color: var(--success); } :host([state="Draft"]) > b { color: var(--draft); }
          div b { color: var(--added); } span { color: var(--removed); }`,
      },
      'x-checks': {
        summary: 'CI result and check counts',
        attrs: { status },
        props: ['passed', 'failed', 'pending', 'rest', 'counts'],
        html: '<b class="ci sign">' + status.map(key => `<span class="${key}"> ${statuses[key][2]}</span>`).join('') +
          '</b><div><i>{{passed}}</i><i>{{failed}}</i><i>{{pending}}</i>{{rest}}</div>{{counts}}<slot></slot>',
        css: `span { display: none; } ${signs} :host { ${inset} padding-block: var(--row); } div { color: var(--muted); }
          :host([status="unavailable"]) div { display: none; }
          i { font-style: normal; color: var(--success); } i+i { color: var(--danger); } i+i+i { color: var(--warning); }`,
      },
      'x-check': {
        summary: 'Failed or pending check name',
        attrs: { status: ['failed', 'pending'] },
        html: '<b class="ci sign"></b> <slot></slot>',
        css: signs,
      },
      'x-description': {
        summary: 'Rendered Markdown body',
        css: ':host { ' + inset + 'padding-block: var(--row); white-space: pre-wrap; }',
      },
      'x-text': {
        summary: 'Markdown emphasis, code, quote or link',
        attrs: { variant: ['heading', 'bold', 'italic', 'quote', 'code', 'link'] },
        sample: 'Summary',
        css: `:host { display: inline-block; vertical-align: top; } :host([variant="heading"]), :host([variant="bold"]) { font-weight: bold; }
          :host([variant="italic"]) { font-style: italic; }
          :host([variant="heading"]) { color: var(--accent); } :host([variant="quote"]) { color: var(--muted); }
          :host([variant="code"]) { color: var(--code); } :host([variant="link"]) { text-decoration: underline; color: var(--link); }`,
      },
    },
  });
})();
