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
        summary: 'Monitor age and action, or Back and the repository',
        props: ['age', 'repository'],
        html: '<slot name="back"></slot><b>Greenlight</b><strong>{{repository}}</strong><span>{{age}}</span><slot></slot>' +
          '<div>' + '─'.repeat(120) + '</div>',
        css: `:host { display: flex; align-items: center; margin-bottom: var(--row); height: calc(3 * var(--row));
          position: relative; color: var(--strong); }
          div { position: absolute; bottom: 0; width: 100%; pointer-events: none; ${line} color: var(--muted); }
          b { ${inset} color: var(--accent); } strong:not(:empty) { ${inset} }
          :host([repository]) b { display: none; } span { flex: 1; color: var(--muted); }`,
      },
      'x-button': {
        summary: 'Header action or Open on GitHub',
        note: 'The external link covers every button cell, including padding.',
        attrs: { variant: ['primary', 'secondary'], size: ['full', 'compact'] },
        sample: 'Open on GitHub',
        css: `:host { display: grid; place-items: center; height: calc(3 * var(--row));
          font-weight: bold; cursor: pointer; }
          :host([variant="primary"]) { background: var(--accent); color: var(--bg); }
          :host([variant="secondary"]) { width: calc(14 * var(--cell)); box-sizing: border-box;
            justify-items: end; padding-right: calc(2 * var(--cell)); color: var(--accent); }
          :host([slot="back"]) { justify-items: start; padding-left: calc(2 * var(--cell)); }
          :host([aria-disabled="true"]) { cursor: default; }
          :host([size="compact"]) { height: var(--row); width: calc(18 * var(--cell));
            margin-inline: calc(2 * var(--cell)); }`,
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
      'x-heading': {
        summary: 'Owner and count, or focused repository',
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
