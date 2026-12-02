import React, {type ReactNode} from 'react';
import Link from '@docusaurus/Link';
import {RailTick} from './Cut';
import styles from './FrontPage.module.css';

export default function Hero(): ReactNode {
  return (
    <div className={styles.hero}>
      <RailTick />
      <div>
        <h1 className={styles.heroTitle}>Pin what went wrong to the code it went wrong in.</h1>
      </div>
      <div>
        <p className={styles.heroLede}>
          Scar stores dead ends, deliberate oddities and hidden couplings as{' '}
          <strong>
            Markdown files in <code>.scars/</code>
          </strong>
          , anchored to paths, symbols, patterns and commands. Your agent gets the note at the line, right before
          it edits.
        </p>
        <div className={styles.actions}>
          <Link className={styles.button} to="/docs/quickstart">
            Quickstart
          </Link>
          <Link className={`${styles.button} ${styles.buttonGhost}`} href="https://github.com/Daily-Nerd/Scar">
            View on GitHub
          </Link>
        </div>
      </div>
    </div>
  );
}
