import {themes as prismThemes} from 'prism-react-renderer';
import type {Config} from '@docusaurus/types';
import type * as Preset from '@docusaurus/preset-classic';

// Pages URL is case-sensitive; must match the repo name exactly. Head links
// below derive from it, so the base path is written once.
const baseUrl = '/Scar/';

const config: Config = {
  title: 'SCAR',
  tagline: 'Version control for negative knowledge',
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
          routeBasePath: '/',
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
      items: [
        {type: 'docSidebar', sidebarId: 'docsSidebar', position: 'left', label: 'Docs'},
        {to: '/changelog', label: 'Changelog', position: 'left'},
        {href: 'https://pypi.org/project/scar-cli/', label: 'PyPI', position: 'right'},
        {href: 'https://github.com/Daily-Nerd/Scar', label: 'GitHub', position: 'right'},
      ],
    },
    footer: {
      style: 'dark',
      links: [
        {label: 'Quickstart', to: '/quickstart'},
        {label: 'Methodology', to: '/methodology'},
        {label: 'llms.txt', href: 'https://daily-nerd.github.io/Scar/llms.txt'},
        {label: 'GitHub', href: 'https://github.com/Daily-Nerd/Scar'},
        {label: 'PyPI', href: 'https://pypi.org/project/scar-cli/'},
      ],
      copyright: 'MIT licensed. Built with Docusaurus.',
    },
    prism: {
      theme: prismThemes.github,
      darkTheme: prismThemes.dracula,
      additionalLanguages: ['bash', 'yaml', 'diff'],
    },
  } satisfies Preset.ThemeConfig,
};

export default config;
