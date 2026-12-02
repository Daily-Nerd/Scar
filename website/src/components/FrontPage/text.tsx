import React, {type ReactNode} from 'react';

/** Markdown inline code (`x`) as <code>; everything else stays text. */
export function InlineCode({text}: {text: string}): ReactNode {
  return text.split(/(`[^`]+`)/).map((part, i) =>
    part.startsWith('`') && part.endsWith('`') && part.length > 1 ? (
      <code key={i}>{part.slice(1, -1)}</code>
    ) : (
      <React.Fragment key={i}>{part}</React.Fragment>
    ),
  );
}

/**
 * Scar titles are plain text, but they name code. A word that is an
 * identifier (it has an underscore, or it is the anchored symbol) is set in
 * the code face, the way a reviewer would write it.
 */
export function IdentifierText({text, symbols}: {text: string; symbols: string[]}): ReactNode {
  return text.split(/(\s+)/).map((word, i) => {
    const bare = word.replace(/[;,.:]$/, '');
    const isIdentifier = /^[A-Za-z_][A-Za-z0-9_]*$/.test(bare) && (bare.includes('_') || symbols.includes(bare));
    if (!isIdentifier) return <React.Fragment key={i}>{word}</React.Fragment>;
    return (
      <React.Fragment key={i}>
        <code>{bare}</code>
        {word.slice(bare.length)}
      </React.Fragment>
    );
  });
}

const KEYWORDS = new Set([
  'and', 'as', 'class', 'def', 'elif', 'else', 'for', 'from', 'if', 'import', 'in', 'is',
  'lambda', 'not', 'or', 'return', 'while', 'with', 'yield', 'None', 'True', 'False',
]);

/**
 * Enough Python highlighting for an excerpt: keywords in the accent, strings
 * muted. Docstring lines (flagged by the sync script, which sees the whole
 * source) are set as comments.
 */
export function highlightPython(
  line: string,
  docstring: boolean,
  classes: {kw: string; str: string; comment: string},
): ReactNode {
  if (docstring) return <span className={classes.comment}>{line}</span>;
  return line.split(/(r?"[^"]*"|\b[A-Za-z_]+\b)/).map((part, i) => {
    if (/^r?"/.test(part)) return <span key={i} className={classes.str}>{part}</span>;
    if (KEYWORDS.has(part)) return <span key={i} className={classes.kw}>{part}</span>;
    return <React.Fragment key={i}>{part}</React.Fragment>;
  });
}
