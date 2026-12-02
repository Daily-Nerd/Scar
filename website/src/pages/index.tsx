import React, {type ReactNode} from 'react';
import Layout from '@theme/Layout';
import useDocusaurusContext from '@docusaurus/useDocusaurusContext';
import {HtmlClassNameProvider} from '@docusaurus/theme-common';
import Hero from '@site/src/components/FrontPage/Hero';
import Editor from '@site/src/components/FrontPage/Editor';
import Kinds from '@site/src/components/FrontPage/Kinds';
import Install from '@site/src/components/FrontPage/Install';
import type {FrontPageData, InstallSteps} from '@site/src/components/FrontPage/types';
import generated from '@site/src/generated/front-page.json';
import installSteps from '@site/src/data/install-steps.json';
import styles from '@site/src/components/FrontPage/FrontPage.module.css';

const data = generated as FrontPageData;

export default function Home(): ReactNode {
  const {siteConfig} = useDocusaurusContext();
  return (
    <HtmlClassNameProvider className="scar-home">
      <Layout
        title={siteConfig.tagline.replace(/\.$/, '')}
        description="Scar stores dead ends, deliberate oddities and hidden couplings as Markdown files in .scars/, anchored to code, and hands them to your agent right before it edits.">
        <main className={styles.page}>
          <Hero />
          <Editor scar={data.featured} />
          <Kinds scars={data.types} />
          <Install steps={installSteps as InstallSteps} />
        </main>
      </Layout>
    </HtmlClassNameProvider>
  );
}
