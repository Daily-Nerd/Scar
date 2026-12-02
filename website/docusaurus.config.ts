import type {Config} from '@docusaurus/types';
import type * as Preset from '@docusaurus/preset-classic';
import scarPrism from './src/prism-scar';

// Pages URL is case-sensitive; must match the repo name exactly. Head links
// below derive from it, so the base path is written once.
const baseUrl = '/Scar/';

const config: Config = {
  title: 'Scar',
  tagline: 'Pin what went wrong to the code it went wrong in.',
  favicon: 'favicon.ico',

  headTags: [
    {tagName: 'link', attributes: {rel: 'icon', href: `${baseUrl}favicon.svg`, type: 'image/svg+xml'}},
    {tagName: 'link', attributes: {rel: 'apple-touch-icon', href: `${baseUrl}apple-touch-icon.png`}},
    {tagName: 'link', attributes: {rel: 'manifest', href: `${baseUrl}site.webmanifest`}},
    {tagName: 'meta', attributes: {name: 'theme-color', content: '#F5F2EC', media: '(prefers-color-scheme: light)'}},
    {tagName: 'meta', attributes: {name: 'theme-color', content: '#16171B', media: '(prefers-color-scheme: dark)'}},
  ],

  future: {
    v4: true,
  },

  url: 'https://daily-nerd.github.io',
  baseUrl,
  organizationName: 'Daily-Nerd',
  projectName: 'Scar',

  onBrokenLinks: 'throw',
  markdown: {
    hooks: {
      onBrokenMarkdownLinks: 'throw',
    },
  },

  // Required even with a single locale; also sets <html lang>.
  i18n: {
    defaultLocale: 'en',
    locales: ['en'],
  },

  presets: [
    [
      'classic',
      {
        docs: {
          // The site root is the designed front page (src/pages/index.tsx).
          routeBasePath: 'docs',
          sidebarPath: './sidebars.ts',
          editUrl: 'https://github.com/Daily-Nerd/Scar/tree/main/website/',
        },
        blog: false,
        theme: {
          customCss: './src/css/custom.css',
        },
      } satisfies Preset.Options,
    ],
  ],

  plugins: [
    [
      '@docusaurus/plugin-client-redirects',
      {
        // Docs lived at the site root until #469. Every doc keeps its old
        // URL as a redirect, derived from the routes so none is forgotten.
        createRedirects(existingPath: string) {
          if (existingPath.startsWith('/docs/') && existingPath !== '/docs/') {
            return [existingPath.slice('/docs'.length)];
          }
          return undefined;
        },
      },
    ],
  ],

  themeConfig: {
    // Social preview card for og:image and twitter:image (#330).
    image: 'img/social-card.png',
    metadata: [{name: 'twitter:card', content: 'summary_large_image'}],
    colorMode: {
      respectPrefersColorScheme: true,
    },
    navbar: {
      // Outlined wordmark, never retyped. Ink on light, scar on dark.
      // 32 px tall is above the kit's 28 px minimum for the outline.
      logo: {
        alt: 'scar',
        src: 'img/scar-wordmark-ink.svg',
        srcDark: 'img/scar-wordmark-scar.svg',
        height: 32,
        width: 117,
      },
      // Path links, not type 'doc': a doc item counts every page of its
      // sidebar as active, so all four would read as the current page.
      items: [
        {to: '/docs/quickstart', activeBasePath: 'docs/quickstart', label: 'Quickstart', position: 'right', className: 'navbar-keep'},
        {to: '/docs/concepts', activeBasePath: 'docs/concepts', label: 'Concepts', position: 'right'},
        {to: '/docs/agents', activeBasePath: 'docs/agents', label: 'Agents', position: 'right'},
        {to: '/docs/methodology', activeBasePath: 'docs/methodology', label: 'Methodology', position: 'right'},
        {href: 'https://github.com/Daily-Nerd/Scar', label: 'GitHub', position: 'right', className: 'navbar-keep navbar-strong'},
      ],
    },
    footer: {
      style: 'light',
      logo: {
        alt: 'scar',
        src: 'img/scar-wordmark-ink.svg',
        srcDark: 'img/scar-wordmark-scar.svg',
        height: 28,
        width: 102,
        href: '/',
      },
      links: [
        {label: 'Quickstart', to: '/docs/quickstart'},
        {label: 'Concepts', to: '/docs/concepts'},
        {label: 'Changelog', to: '/docs/changelog'},
        {label: 'llms.txt', href: 'https://daily-nerd.github.io/Scar/llms.txt'},
        {label: 'GitHub', href: 'https://github.com/Daily-Nerd/Scar'},
      ],
      copyright: 'MIT licensed. <a href="https://pypi.org/project/scar-cli/"><code>scar-cli</code></a> on PyPI.',
    },
    prism: {
      theme: scarPrism,
      darkTheme: scarPrism,
      additionalLanguages: ['bash', 'yaml', 'diff'],
    },
  } satisfies Preset.ThemeConfig,
};

export default config;
