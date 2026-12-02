import type {PrismTheme} from 'prism-react-renderer';

// One theme for both modes: every colour is a kit token, and the tokens
// switch with data-theme. One accent only (keywords); the rest is ink and
// its muted greys, so code reads like the front page's editor.
const scarPrism: PrismTheme = {
  plain: {color: 'var(--scar-text)', backgroundColor: 'var(--scar-surface)'},
  styles: [
    {types: ['comment', 'prolog', 'doctype', 'cdata'], style: {color: 'var(--scar-text-placeholder)'}},
    {types: ['keyword', 'builtin', 'boolean', 'important'], style: {color: 'var(--scar-accent)'}},
    {types: ['string', 'char', 'attr-value', 'regex', 'url'], style: {color: 'var(--scar-text-muted)'}},
    {types: ['atrule', 'property', 'tag', 'attr-name', 'selector'], style: {color: 'var(--scar-text-muted)'}},
    {types: ['punctuation', 'operator'], style: {color: 'var(--scar-text-muted)'}},
    {types: ['number', 'constant', 'symbol'], style: {color: 'var(--scar-accent)'}},
    {types: ['function', 'class-name'], style: {color: 'var(--scar-text)'}},
    {types: ['inserted'], style: {color: 'var(--scar-accent)'}},
    {types: ['deleted'], style: {color: 'var(--scar-text-muted)', textDecorationLine: 'line-through'}},
  ],
};

export default scarPrism;
