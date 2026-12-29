import { defineConfig } from 'astro/config';
export default defineConfig({
  site: 'https://mats2208.github.io',
  base: '/sketchup-mcp-plomada',
  output: 'static',
  trailingSlash: 'always',
  build: { format: 'directory' },
  devToolbar: { enabled: false },
  markdown: { shikiConfig: { theme: 'css-variables' } },
});
