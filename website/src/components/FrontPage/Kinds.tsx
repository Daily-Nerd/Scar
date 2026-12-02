import React, {type ReactNode} from 'react';
import {RailTick} from './Cut';
import type {KindScar} from './types';
import styles from './FrontPage.module.css';

const FACTS: {title: string; body: ReactNode}[] = [
  {
    title: 'Advisory by default',
    body: 'The hook adds context and the edit continues. On Windsurf it bounces the action once, so the scar reaches the agent.',
  },
  {
    title: 'A small budget',
    body: 'At most 3 scars per edit, about 120 words each. Path-only matches arrive as a single line.',
  },
  {
    title: 'People promote',
    body: (
      <>
        Agents and <code>scar harvest</code> write candidates. <code>scar promote</code> is the review step that arms
        them.
      </>
    ),
  },
  {
    title: 'Loud when anchors rot',
    body: (
      <>
        A scar whose anchors all go dead becomes orphaned and shows up in <code>scar status</code> and CI.
      </>
    ),
  },
];

export default function Kinds({scars}: {scars: KindScar[]}): ReactNode {
  return (
    <section id="types" className={styles.section} aria-labelledby="types-heading">
      <RailTick />
      <div className={styles.sectionHead}>
        <h2 id="types-heading">Three kinds of mark</h2>
        <p>Each is one small file with YAML frontmatter, reviewed in pull requests like code. The type is in the file name.</p>
      </div>
      <div className={styles.types}>
        {scars.map((scar) => (
          <article key={scar.id} className={styles.type}>
            <h3>{scar.type}</h3>
            <p className={styles.definition}>{scar.definition}</p>
            <div className={styles.snippet} role="group" aria-label={`Anchors of scar ${scar.id}, ${scar.file}`}>
              {scar.snippet.map((line) => (
                <div key={line.n} className={line.highlight ? styles.snippetHighlight : undefined}>
                  <span>{line.n}</span>
                  <span className={line.key ? styles.snippetKey : undefined}>{line.text}</span>
                </div>
              ))}
            </div>
            <p className={styles.why}>
              <b>#{scar.id}</b> {scar.title}
            </p>
          </article>
        ))}
      </div>
      <div className={styles.facts}>
        {FACTS.map((fact) => (
          <div key={fact.title}>
            <b>{fact.title}</b>
            <p>{fact.body}</p>
          </div>
        ))}
      </div>
    </section>
  );
}
