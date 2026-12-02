// Reads the real scars and source the front page shows, so the page cannot
// drift from the repo. Which scars appear is chosen in src/data/front-page.json;
// everything else (titles, anchors, line numbers, the slugify excerpt) comes
// from .scars/ and the source tree at build time. The output is gitignored.
// Any mismatch (a scar archived, the demo edit no longer applying, the edit no
// longer tripping the scar's violation regex) fails the build loudly.
import {mkdirSync, readFileSync, readdirSync, writeFileSync} from 'node:fs';
import {dirname, join} from 'node:path';
import {fileURLToPath} from 'node:url';

const here = dirname(fileURLToPath(import.meta.url));
const site = join(here, '..');
const repo = join(site, '..');
const config = JSON.parse(readFileSync(join(site, 'src', 'data', 'front-page.json'), 'utf8'));

function fail(message) {
  throw new Error(`sync-front-page: ${message}`);
}

function scarFile(id) {
  const prefix = `${String(id).padStart(4, '0')}-`;
  const found = readdirSync(join(repo, '.scars')).filter((f) => f.startsWith(prefix) && f.endsWith('.md'));
  if (found.length !== 1) fail(`expected one file for scar ${id} in .scars/, found ${found.length}`);
  return `.scars/${found[0]}`;
}

function unquote(value) {
  const v = value.trim();
  if ((v.startsWith('"') && v.endsWith('"')) || (v.startsWith("'") && v.endsWith("'"))) {
    return v.slice(1, -1).replace(/\\"/g, '"');
  }
  return v;
}

// Scar frontmatter is flat: top-level scalars, and lists of one-key maps
// (anchors, evidence). That is all the page reads.
function readScar(id) {
  const file = scarFile(id);
  const text = readFileSync(join(repo, file), 'utf8').replace(/\r\n/g, '\n');
  const lines = text.split('\n');
  if (lines[0] !== '---') fail(`${file} has no frontmatter`);
  const close = lines.indexOf('---', 1);
  const fields = {};
  const anchors = [];
  let block = null;
  lines.slice(1, close).forEach((line, i) => {
    const top = line.match(/^([a-z_]+):\s*(.*)$/);
    if (top) {
      block = top[1];
      if (top[2] !== '') fields[block] = unquote(top[2]);
      return;
    }
    const item = line.match(/^ {2}- ([a-z]+):\s*(.*)$/);
    if (item && block === 'anchors') {
      anchors.push({kind: item[1], value: unquote(item[2]), line: i + 2, text: line});
    }
  });
  const anchorsLine = lines.indexOf('anchors:') + 1;
  if (fields.status !== 'active') fail(`scar ${id} is ${fields.status}; the front page shows active scars only`);
  // The authors line names the drafting tool; the page leaves it out.
  const shown = lines.filter((l) => !l.startsWith('authors:')).join('\n').trimEnd();
  const body = lines.slice(close + 1).join('\n').trim();
  return {
    id: Number(fields.id),
    type: fields.type,
    title: fields.title,
    severity: fields.severity,
    confidence: fields.confidence,
    promotedBy: fields.promoted_by ?? null,
    violation: fields.violation ?? null,
    file,
    anchorsLine,
    anchors,
    paragraphs: body.split(/\n{2,}/).map((p) => p.replace(/\s*\n\s*/g, ' ')),
    raw: shown,
  };
}

function excerpt(scar, featured) {
  const symbolAnchor = scar.anchors.find((a) => a.kind === 'symbol');
  if (!symbolAnchor) fail(`scar ${scar.id} has no symbol anchor to show in the editor`);
  const [path, symbol] = symbolAnchor.value.split('::');
  const source = readFileSync(join(repo, path), 'utf8').replace(/\r\n/g, '\n').split('\n');
  const def = source.findIndex((l) => new RegExp(`^(def|class) ${symbol}\\b`).test(l));
  if (def === -1) fail(`${path} defines no ${symbol}`);
  const {from, to} = featured.edit;
  const hits = source.map((l, i) => (l.includes(from) ? i : -1)).filter((i) => i !== -1);
  if (hits.length !== 1) fail(`demo edit ${JSON.stringify(from)} names ${hits.length} lines of ${path}, expected 1`);
  const at = hits[0];
  const edited = source[at].replace(from, to);
  // Scar's violation regexes are Python re; this one is also valid JavaScript.
  const violation = new RegExp(scar.violation);
  if (violation.test(source[at]) || !violation.test(edited)) {
    fail(`demo edit on ${path}:${at + 1} does not trip scar ${scar.id}'s violation regex`);
  }
  // Docstring state per source line, so the page can colour a docstring whose
  // closing quotes fall inside the elided gap.
  const docstring = [];
  let open = false;
  for (let i = def; i < source.length; i++) {
    const quotes = (source[i].match(/"""/g) ?? []).length;
    docstring[i] = open || quotes > 0 && source[i].trimStart().startsWith('"""');
    if (quotes % 2 === 1) open = !open;
  }
  const row = (i, kind = 'line', text = source[i]) => ({n: i + 1, kind, text, docstring: Boolean(docstring[i])});
  const rows = [row(def)];
  const head = Math.min(def + featured.docstringLines, at - 1);
  for (let i = def + 1; i <= head; i++) rows.push(row(i));
  if (head + 1 < at) rows.push({n: null, kind: 'gap', text: '    ...', docstring: docstring[head + 1]});
  rows.push(row(at, 'del'), row(at, 'add', edited));
  for (let i = at + 1; i <= at + featured.contextLines && i < source.length; i++) rows.push(row(i));
  return {path, symbol, rows};
}

const featured = readScar(config.featured.id);
const output = {
  featured: {...featured, matchedBy: 'symbol', source: excerpt(featured, config.featured)},
  types: config.types.map((entry) => {
    const scar = readScar(entry.id);
    if (scar.type !== entry.type) fail(`scar ${entry.id} is a ${scar.type}, not a ${entry.type}`);
    return {
      id: scar.id,
      type: scar.type,
      title: scar.title,
      file: scar.file,
      definition: entry.definition,
      snippet: [
        {n: scar.anchorsLine, text: 'anchors:', key: true},
        ...scar.anchors.map((a, i) => ({n: a.line, text: a.text, highlight: i === entry.highlight})),
      ],
    };
  }),
};

mkdirSync(join(site, 'src', 'generated'), {recursive: true});
writeFileSync(join(site, 'src', 'generated', 'front-page.json'), JSON.stringify(output, null, 2) + '\n');
console.log(`synced scars ${[featured.id, ...output.types.map((t) => t.id)].join(', ')} -> website/src/generated/front-page.json`);
