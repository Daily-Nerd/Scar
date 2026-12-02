import React, {useState, type ReactNode} from 'react';
import Link from '@docusaurus/Link';
import {RailTick} from './Cut';
import type {InstallSteps} from './types';
import styles from './FrontPage.module.css';

function CopyButton({text}: {text: string}): ReactNode {
  const [copied, setCopied] = useState(false);
  return (
    <button
      type="button"
      className={styles.copy}
      aria-label={`Copy ${text}`}
      onClick={() => {
        navigator.clipboard?.writeText(text).then(() => {
          setCopied(true);
          setTimeout(() => setCopied(false), 1400);
        });
      }}>
      {copied ? 'Copied' : 'Copy'}
    </button>
  );
}

export default function Install({steps}: {steps: InstallSteps}): ReactNode {
  let n = 0;
  return (
    <section id="start" className={styles.section} aria-labelledby="start-heading">
      <RailTick />
      <div className={styles.sectionHead}>
        <h2 id="start-heading">Your first scar in five minutes</h2>
        <p>
          Python 3.10 or newer. Add the <code>[symbols]</code> extra if you want symbol anchors that follow functions
          across files.
        </p>
      </div>
      <div className={styles.term} role="group" aria-label="Quickstart commands">
        {steps.groups.map((group, g) => (
          <React.Fragment key={g}>
            {g > 0 && <div className={styles.termGap} />}
            {group.map((step) => {
              const command = step.run.join(' && ');
              return (
                <React.Fragment key={command}>
                  <div className={styles.termRow}>
                    <span className={styles.termNumber}>{++n}</span>
                    <span className={styles.termPrompt}>{command}</span>
                    <CopyButton text={command} />
                  </div>
                  {step.note && (
                    <div className={styles.termRow}>
                      <span className={styles.termNumber}>{++n}</span>
                      <span className={styles.termComment}>{`  # ${step.note}`}</span>
                      <span />
                    </div>
                  )}
                </React.Fragment>
              );
            })}
          </React.Fragment>
        ))}
      </div>
      <div className={styles.next}>
        <Link to="/docs/quickstart">Full quickstart</Link>
        <Link to="/docs/agents">Agents and MCP</Link>
        <Link to="/docs/concepts">Concepts</Link>
      </div>
    </section>
  );
}
