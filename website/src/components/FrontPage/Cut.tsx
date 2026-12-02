import React, {type ReactNode} from 'react';
import styles from './FrontPage.module.css';

/** The single cut of the mark, as the gutter's pin. Decorative. */
export function Cut(): ReactNode {
  return <span className={styles.cut} aria-hidden="true" />;
}

/** A cut on the page rail, beside a heading. */
export function RailTick(): ReactNode {
  return (
    <span className={styles.tick} aria-hidden="true">
      <Cut />
    </span>
  );
}
