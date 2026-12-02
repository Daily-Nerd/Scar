import React, {useId, useState, type ReactNode} from 'react';
import Link from '@docusaurus/Link';
import {Cut} from './Cut';
import {IdentifierText, InlineCode, highlightPython} from './text';
import type {FeaturedScar, SourceRow} from './types';
import styles from './FrontPage.module.css';

const HIGHLIGHT = {kw: styles.kw, str: styles.str, comment: styles.comment};

function Thread({scar, id}: {scar: FeaturedScar; id: string}): ReactNode {
  const [showFile, setShowFile] = useState(false);
  const fileId = `${id}-file`;
  return (
    <div className={styles.threadBox}>
      <div className={styles.threadHead}>
        <span className={styles.threadType}>
          {scar.type} #{scar.id}
        </span>
        <span>severity {scar.severity}</span>
        <span>confidence {scar.confidence}</span>
        <span>
          matched by {scar.matchedBy} <code>{scar.source.symbol}</code>
        </span>
        {scar.promotedBy && <span className={styles.threadWho}>promoted by {scar.promotedBy}</span>}
      </div>
      <h2 className={styles.threadTitle}>
        <IdentifierText text={scar.title} symbols={[scar.source.symbol]} />
      </h2>
      <div className={styles.threadBody}>
        {scar.paragraphs.map((p, i) => (
          <p key={i}>
            <InlineCode text={p} />
          </p>
        ))}
      </div>
      {showFile && (
        <pre id={fileId} className={styles.threadFile} tabIndex={0} aria-label={scar.file}>
          {scar.raw}
        </pre>
      )}
      <div className={styles.threadFoot}>
        <button
          type="button"
          className={styles.fileToggle}
          aria-expanded={showFile}
          aria-controls={fileId}
          onClick={() => setShowFile(!showFile)}>
          {scar.file}
        </button>
        <span className={styles.threadCap}>
          Full record: <code>scar why {scar.source.path}</code>
        </span>
      </div>
    </div>
  );
}

function Line({row, gutter, children}: {row: SourceRow; gutter?: ReactNode; children: ReactNode}): ReactNode {
  const kind = row.kind === 'del' ? styles.lineDel : row.kind === 'add' ? styles.lineAdd : '';
  const mark = row.kind === 'del' ? '-' : row.kind === 'add' ? '+' : null;
  return (
    <div className={`${styles.line} ${kind}`}>
      <span className={styles.lineNumber}>{row.n ?? '…'}</span>
      <span className={styles.lineGutter}>{gutter ?? mark}</span>
      <span className={styles.lineText}>{children}</span>
    </div>
  );
}

export default function Editor({scar}: {scar: FeaturedScar}): ReactNode {
  const [open, setOpen] = useState(true);
  const threadId = useId();
  const {path, rows} = scar.source;
  const slash = path.lastIndexOf('/') + 1;
  const edited = rows.find((r) => r.kind === 'add');

  const lines = rows.map((row, i) => {
    const nodes = highlightPython(row.text, row.docstring, HIGHLIGHT);
    if (i > 0) return <Line key={i} row={row}>{nodes}</Line>;
    const pin = (
      <button
        type="button"
        className={styles.pin}
        aria-expanded={open}
        aria-controls={threadId}
        aria-label={`${open ? 'Hide' : 'Show'} ${scar.type} #${scar.id}`}
        onClick={() => setOpen(!open)}>
        <Cut />
      </button>
    );
    return (
      <React.Fragment key={i}>
        <Line row={row} gutter={pin}>
          {nodes}
        </Line>
        <div className={styles.thread} id={threadId} hidden={!open}>
          <span />
          <Thread scar={scar} id={threadId} />
        </div>
      </React.Fragment>
    );
  });

  return (
    <>
      <figure className={styles.editor} aria-label={`An agent about to edit ${scar.source.symbol} in Scar's own source`}>
        <div className={styles.editorHead}>
          <span>
            {path.slice(0, slash)}
            <b>{path.slice(slash)}</b>
          </span>
          <span className={styles.editorState}>
            <i aria-hidden="true" />1 scar anchored in view
          </span>
        </div>
        <div className={styles.code}>{lines}</div>
      </figure>
      <div className={styles.caption}>
        <span>
          Scar&apos;s own source and its own scar #{scar.id}. The proposed edit on line {edited?.n} is illustrative; it
          is the change the scar warns against, and the scar&apos;s tripwire would match it.
        </span>
        <Link to="/docs/concepts#injection-and-the-fatigue-budget">How injection works</Link>
      </div>
    </>
  );
}
