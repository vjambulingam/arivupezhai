import test from 'node:test';
import assert from 'node:assert/strict';
import { mkdir, readFile, writeFile, unlink, readdir } from 'node:fs/promises';
import { spawnSync } from 'node:child_process';
import { createHash, randomUUID } from 'node:crypto';
import { parse as parseYaml } from 'yaml';

const readJson = async (path) => JSON.parse(await readFile(path, 'utf8'));

test('search quick filters show the six most-used available book tags', async () => {
  const [html, index, files] = await Promise.all([
    readFile('dist/index.html', 'utf8'),
    readJson('dist/search-index.json'),
    readdir('src/content/books'),
  ]);
  const tagCounts = new Map();
  for (const file of files.filter((name) => /\.(md|txt)$/.test(name))) {
    const source = await readFile(`src/content/books/${file}`, 'utf8');
    const frontmatter = source.replace(/\r\n/g, '\n').match(/^---\n([\s\S]*?)\n---/);
    assert.ok(frontmatter, `Missing frontmatter in ${file}`);
    const book = parseYaml(frontmatter[1]);
    const tags = [...new Set((book.tags ?? []).map((tag) => tag.trim().normalize('NFC')))];
    for (const tag of tags) {
      tagCounts.set(tag, (tagCounts.get(tag) ?? 0) + 1);
      assert.ok(index.some((item) => item.type === 'book' && item.url && item.title === book.title && item.tags.includes(tag) && item.searchable.includes(tag)), `Tag not searchable: ${file}`);
    }
  }
  const expected = [...tagCounts].sort(([a, aCount], [b, bCount]) =>
    bCount - aCount || a.localeCompare(b, 'ta')
  ).slice(0, 6).map(([tag]) => tag);
  const filters = [...html.matchAll(/class="search-filter-chip[^"]*" data-filter="([^"]*)"/g)].map((match) => match[1]);
  assert.deepEqual(filters, expected);
});

test('book list includes available books with bilingual metadata and stable catalog IDs', async () => {
  const [html, home, index] = await Promise.all([
    readFile('dist/catalog/index.html', 'utf8'),
    readFile('dist/index.html', 'utf8'),
    readJson('dist/search-index.json'),
  ]);
  const header = home.split('<header')[1].split('</header>')[0];
  assert.equal((header.match(/href="\/catalog"/g) || []).length, 2);
  assert.ok(!header.includes('href="/book/thirukkural"'));
  assert.ok(html.includes('<table'));
  assert.ok(html.includes('scope="col"'));
  assert.ok(html.includes('scope="row"'));
  assert.ok(html.includes('<select id="catalog-sort"'));
  for (const sortKey of ['author', 'title', 'genre']) assert.ok(html.includes(`value="${sortKey}"`));
  const rows = [...html.matchAll(/<tr class="border-t[^"]*"[^>]*>([\s\S]*?)<\/tr>/g)].map((match) => match[1]);
  assert.equal(rows.length, index.filter((item) => item.type === 'book' && item.url).length);
});

test('new Markdown and text books are discovered automatically', async () => {
  const suffix = randomUUID().slice(0, 8);
  const ids = [`AP${BigInt(`0x${suffix}`).toString().padStart(3, '0')}`, `test-text-${suffix}`];
  const slugs = [`test-markdown-${suffix}`, ids[1]];
  const paths = ids.map((id, i) => `src/content/books/${id}.${i ? 'txt' : 'md'}`);
  const downloadPath = `public/downloads/test-${suffix}.pdf`;
  const makeBook = (id, hierarchical = false, slug = id === ids[0] ? slugs[0] : slugs[1]) => `---
id: ${id}
slug: ${slug}
title: சோதனை நூல்
author: சோதனை ஆசிரியர்
genre: சோதனை வகை
tags: [முதல் குறிச்சொல், இரண்டாம் குறிச்சொல், முதல் குறிச்சொல்]
description: மாதிரி விளக்கம்
period: சோதனைக் காலம்
contributors: மாதிரி நன்றியுரை
pdf: /downloads/test-${suffix}.pdf
epub: https://example.com/book.epub
aliases: [Sample Test Alias]
---

${hierarchical ? '# முதல் தொகுப்பு / உட்பிரிவு / ஆழ்நிலை' : ''}

## முதல் பகுதி {#first}

### முதல் பாடல் {#verse-1}

**சிறப்பான** மாதிரி வரி
இரண்டாம் வரி

அடுத்த பத்தியின் வரி

${hierarchical ? '# வேறு தொகுப்பு' : ''}

## அடுத்த பகுதி {#second}

இரண்டாம் பகுதியின் உரை
${'தமிழ் '.repeat(150)}
`;
  const created = [];
  function build() {
    const result = spawnSync('npm', ['run', 'build'], { encoding: 'utf8' });
    assert.equal(result.status, 0, result.stderr || result.stdout);
  }
  try {
    await mkdir('public/downloads', { recursive: true });
    await writeFile(downloadPath, '%PDF-1.4\n%%EOF\n', { flag: 'wx' });
    for (let i = 0; i < paths.length; i++) {
      await writeFile(paths[i], makeBook(ids[i], i === 0), { flag: 'wx' });
      created.push(paths[i]);
    }
    build();
    const index = await readJson('dist/search-index.json');
    const library = await readFile('dist/library/index.html', 'utf8');
    const bookshelf = await readFile('dist/bookshelf/index.html', 'utf8');
    const catalogPage = await readFile('dist/catalog/index.html', 'utf8');
    assert.ok(!library.includes('முழுப் பதிப்பு'));
    for (const [i, id] of ids.entries()) {
      const slug = slugs[i];
      assert.ok(library.includes(`/book/${slug}`));
      assert.ok(bookshelf.includes(`href="/book/${slug}"`));
      assert.ok(bookshelf.includes(`<title id="cover-pattern-${id.toLowerCase()}-title">சோதனை நூல்</title>`));
      assert.ok(bookshelf.includes('சோதனை ஆசிரியர்'));
      assert.ok(catalogPage.includes(`>${id}</td>`));
      assert.ok(catalogPage.includes(`href="/book/${slug}"`));
      const card = library.split(`<a href="/book/${slug}"`)[0].split('<!-- Top Metadata Badges -->').at(-1);
      assert.match(card, /<span class="[^"]*rounded-full[^"]*">\s*சுமார் 2 நிமிட வாசிப்பு\s*<\/span>/);
      assert.ok(!card.includes('சோதனைக் காலம்'));
      const landing = await readFile(`dist/book/${slug}/index.html`, 'utf8');
      assert.ok(landing.includes('மாதிரி நன்றியுரை'));
      assert.ok(landing.includes('சோதனைக் காலம்'));
      assert.ok(landing.includes('முதல் குறிச்சொல்'));
      assert.ok(landing.includes('இரண்டாம் குறிச்சொல்'));
      const bookEntry = index.find((item) => item.url === `/book/${slug}`);
      assert.deepEqual(bookEntry.tags, ['முதல் குறிச்சொல்', 'இரண்டாம் குறிச்சொல்']);
      assert.ok(bookEntry.searchable.includes('முதல் குறிச்சொல்'));
      assert.ok(bookEntry.searchable.includes('இரண்டாம் குறிச்சொல்'));
      assert.ok(landing.includes(`/downloads/test-${suffix}.pdf`));
      assert.ok(landing.includes('https://example.com/book.epub'));
      const reader = await readFile(`dist/book/${slug}/read/first/index.html`, 'utf8');
      assert.ok(reader.includes('<strong>சிறப்பான</strong>'));
      assert.match(reader, /<p><strong>சிறப்பான<\/strong> மாதிரி வரி<br>இரண்டாம் வரி<\/p>\s*<p>அடுத்த பத்தியின் வரி<\/p>/);
      assert.ok(reader.includes('id="verse-1"'));
      assert.ok(reader.includes(`/book/${slug}/read/second/`));
      assert.ok(index.some((item) => item.searchable.includes('Sample Test Alias') && item.url === `/book/${slug}`));
      assert.ok(index.some((item) => item.searchable.some((value) => value.includes('மாதிரி வரி')) && item.url === `/book/${slug}/read/first/#verse-1`));
    }
    const hierarchicalLanding = await readFile(`dist/book/${slugs[0]}/index.html`, 'utf8');
    const hierarchicalReader = await readFile(`dist/book/${slugs[0]}/read/first/index.html`, 'utf8');
    const flatLanding = await readFile(`dist/book/${slugs[1]}/index.html`, 'utf8');
    assert.ok(hierarchicalLanding.includes('data-group="முதல் தொகுப்பு / உட்பிரிவு / ஆழ்நிலை"'));
    assert.ok(hierarchicalLanding.includes('data-group="முதல் தொகுப்பு / உட்பிரிவு"'));
    assert.ok(hierarchicalLanding.includes('data-group="வேறு தொகுப்பு"'));
    assert.ok(hierarchicalReader.includes('முதல் தொகுப்பு / உட்பிரிவு / ஆழ்நிலை'));
    assert.ok(hierarchicalReader.includes('முதல் தொகுப்பு / உட்பிரிவு / ஆழ்நிலை / முதல் பகுதி'));
    assert.ok(!flatLanding.includes('data-group="முதல் தொகுப்பு"'));
    assert.ok(index.some((item) => item.url === `/book/${slugs[0]}/read/first/` && item.searchable.includes('ஆழ்நிலை')));
    await writeFile(paths[1], makeBook(ids[0]));
    const invalid = spawnSync('npm', ['run', 'build'], { encoding: 'utf8' });
    assert.notEqual(invalid.status, 0);
    assert.match(invalid.stdout + invalid.stderr, /Duplicate book id/);
    await writeFile(paths[1], makeBook(ids[1]).replace(`id: ${ids[1]}`, `id: ${ids[1]}\ncatalog_id: ${ids[0]}`));
    const duplicateCatalog = spawnSync('npm', ['run', 'build'], { encoding: 'utf8' });
    assert.notEqual(duplicateCatalog.status, 0);
    assert.match(duplicateCatalog.stdout + duplicateCatalog.stderr, /Duplicate catalog id/);
    await writeFile(paths[1], makeBook(ids[1], false, slugs[0]));
    const duplicateRoute = spawnSync('npm', ['run', 'build'], { encoding: 'utf8' });
    assert.notEqual(duplicateRoute.status, 0);
    assert.match(duplicateRoute.stdout + duplicateRoute.stderr, /Duplicate book route/);
    await writeFile(paths[1], makeBook(ids[1], false, ids[0].toLowerCase()));
    const legacyCollision = spawnSync('npm', ['run', 'build'], { encoding: 'utf8' });
    assert.notEqual(legacyCollision.status, 0);
    assert.match(legacyCollision.stdout + legacyCollision.stderr, /Duplicate book route/);
    await writeFile(paths[1], makeBook(ids[1]).replace('tags: [முதல் குறிச்சொல், இரண்டாம் குறிச்சொல், முதல் குறிச்சொல்]', 'tags: invalid'));
    const invalidTags = spawnSync('npm', ['run', 'build'], { encoding: 'utf8' });
    assert.notEqual(invalidTags.status, 0);
    assert.match(invalidTags.stdout + invalidTags.stderr, /tags must be a list of non-empty strings/);
  } finally {
    for (const path of created) await unlink(path);
    await unlink(downloadPath).catch(() => {});
    build();
  }
});

test('production output uses the custom domain and root-relative assets', async () => {
  const [html, manifest] = await Promise.all([
    readFile('dist/index.html', 'utf8'),
    readJson('dist/manifest.json'),
  ]);
  assert.ok(html.includes('href="/manifest.json"'));
  assert.ok(!html.includes('/arivupezhai/'));
  assert.equal(manifest.start_url, '/');
  assert.equal(manifest.scope, '/');
  assert.equal(manifest.icons, undefined);
});
