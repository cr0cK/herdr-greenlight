// MON additions not built yet (MON-P3 quotas, MON-P4 settings).
(() => {
  const inset = 'padding-inline: calc(2 * var(--cell));';
  const line = 'height: var(--row); white-space: pre; overflow: hidden;';
  (window.KIT_ADD = window.KIT_ADD || []).push({
    spec: 'MON',
    components: {
      'x-button': {
        attrs: { size: ['adjustment'] },
        css: `:host([size="adjustment"]) { width: calc(6 * var(--cell)); height: calc(2 * var(--row)); align-items: start; }`,
      },
      'x-message': {
        attrs: { indent: ['agent'] },
        css: `:host([indent="agent"]) { white-space: pre-wrap; padding-left: calc(4 * var(--cell)); }`,
      },
      'x-settings': {
        summary: 'Settings page with controls kept near their labels',
        css: ':host { max-width: calc(60 * var(--cell)); }',
      },
      'x-setting': {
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
        summary: 'Usage percentage at which the warning starts',
        props: ['percent'],
        html: 'Yellow from <b>{{percent}} %</b>',
        css: `:host { ${inset} padding-bottom: var(--row); } b { color: var(--warning); }`,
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
    },
  });
})();
