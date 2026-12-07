import { mkdir, readFile, readdir, writeFile } from 'node:fs/promises';
import { join, sep } from 'node:path';
import subsetFont from 'subset-font';

const upstreamCss = new URL(import.meta.resolve('bootstrap-icons/font/bootstrap-icons.css'));
const css = await readFile(upstreamCss, 'utf8');
const glyphRules = [...css.matchAll(/^\.(bi-[a-z0-9-]+)::before\s*\{\s*content:\s*"\\([0-9a-f]+)";\s*\}$/gm)];
if (glyphRules.length === 0) {
  throw new Error('No glyph rules found in Bootstrap Icons CSS');
}
const glyphs = new Map(glyphRules.map(rule => [rule[1], rule]));

const icons = new Set([
  // documents/file_icon.html builds these from its allowed extensions.
  ...['ai', 'csv', 'docx', 'jpg', 'pdf', 'pptx', 'txt', 'xlsx'].map(ext => `bi-filetype-${ext}`),
  // app_filters.social_field builds these from club social fields.
  'bi-facebook', 'bi-globe', 'bi-instagram', 'bi-twitter-x',
]);

for (const [source, recursive] of [
  ['../application/federation/', true],
  ['../application/static/', false],
  ['./src/', false],
]) {
  const files = await readdir(new URL(source, import.meta.url), { recursive, withFileTypes: true });
  for (const file of files) {
    if (!file.isFile() || !/\.(html|py|js|css|scss)$/.test(file.name) || /^test.*\.py$/.test(file.name)) continue;
    if (file.parentPath.split(sep).includes('migrations')) continue;

    const content = await readFile(join(file.parentPath, file.name), 'utf8');
    for (const name of content.match(/(?<![\w-])bi-[a-z0-9]+(?:-[a-z0-9]+)*(?![\w-])/g) ?? []) {
      icons.add(name);
    }
  }
}

const missing = [...icons].filter(name => !glyphs.has(name));
if (missing.length) {
  throw new Error(`Unknown Bootstrap Icons: ${missing.join(', ')}`);
}

const selected = glyphRules.filter(rule => icons.has(rule[1]));
const characters = selected.map(rule => String.fromCodePoint(Number.parseInt(rule[2], 16))).join('');
const sourceFont = await readFile(new URL('./fonts/bootstrap-icons.woff2', upstreamCss));
const font = await subsetFont(sourceFont, characters, { targetFormat: 'woff2' });
const license = await readFile(new URL('../LICENSE', upstreamCss));
const baseCss = css.slice(0, glyphRules[0].index)
  .replace(/src:[^;]+;/, 'src: url("./bootstrap-icons.woff2") format("woff2");');
const output = new URL('./.generated/', import.meta.url);

await mkdir(new URL('public/', output), { recursive: true });
await Promise.all([
  writeFile(new URL('bootstrap-icons.css', output), `${baseCss}${selected.map(rule => rule[0]).join('\n')}\n`),
  writeFile(new URL('bootstrap-icons.woff2', output), font),
  writeFile(new URL('public/bootstrap-icons.LICENSE.txt', output), license),
]);
console.log(`Bootstrap Icons: ${selected.length} of ${glyphs.size} glyphs`);
