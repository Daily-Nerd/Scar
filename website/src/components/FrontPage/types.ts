// Shape of src/generated/front-page.json, written by scripts/sync-front-page.mjs.

export type SourceRow = {n: number | null; kind: 'line' | 'gap' | 'del' | 'add'; text: string; docstring: boolean};

export type FeaturedScar = {
  id: number;
  type: string;
  title: string;
  severity: string;
  confidence: string;
  promotedBy: string | null;
  file: string;
  matchedBy: string;
  paragraphs: string[];
  raw: string;
  source: {path: string; symbol: string; rows: SourceRow[]};
};

export type SnippetLine = {n: number; text: string; key?: boolean; highlight?: boolean};

export type KindScar = {
  id: number;
  type: string;
  title: string;
  file: string;
  definition: string;
  snippet: SnippetLine[];
};

export type FrontPageData = {featured: FeaturedScar; types: KindScar[]};

export type InstallStep = {run: string[]; note?: string};

export type InstallSteps = {groups: InstallStep[][]};
