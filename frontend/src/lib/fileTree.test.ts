import { describe, expect, it } from 'vitest';
import type { DirectoryNode, RepositoryFileItem } from '../types/api';
import {
  buildExplorerTree,
  countTreeFiles,
  filterExplorerTree,
  flattenVisibleTree,
} from './fileTree';

function makeFile(
  path: string,
  language: string | null = 'Python',
  isImportant = false,
): RepositoryFileItem {
  const parts = path.split('/');
  const name = parts[parts.length - 1];
  const dot = name.lastIndexOf('.');
  return {
    path,
    name,
    extension: dot >= 0 ? name.slice(dot) : '',
    language,
    size_bytes: 120,
    line_count: 5,
    is_important: isImportant,
    sha256: 'abc',
  };
}

describe('fileTree utilities', () => {
  it('builds sorted tree from structure and excludes non-scanned files', () => {
    const files = [
      makeFile('src/app.py', 'Python'),
      makeFile('README.md', 'Markdown', true),
    ];
    const structure: DirectoryNode = {
      name: 'repo',
      path: '',
      type: 'directory',
      children: [
        { name: 'README.md', path: 'README.md', type: 'file' },
        {
          name: 'src',
          path: 'src',
          type: 'directory',
          children: [
            { name: 'app.py', path: 'src/app.py', type: 'file' },
            { name: '.env', path: 'src/.env', type: 'file' },
          ],
        },
      ],
    };

    const tree = buildExplorerTree(structure, files);
    expect(tree.map((n) => n.name)).toEqual(['src', 'README.md']);
    expect(tree[0].children.map((n) => n.name)).toEqual(['app.py']);
    expect(countTreeFiles(tree)).toBe(2);
  });

  it('falls back cleanly to flat files when structure is malformed or paginated beyond it', () => {
    const files = [
      makeFile('a/b/mod.ts', 'TypeScript'),
      makeFile('z.txt', 'Text'),
    ];

    const tree = buildExplorerTree({}, files);
    expect(tree.map((n) => n.name)).toEqual(['a', 'z.txt']);
    expect(tree[0].children[0].children[0].path).toBe('a/b/mod.ts');
  });

  it('filters by search query & language and expands matching ancestors', () => {
    const files = [
      makeFile('backend/api/routes.py', 'Python'),
      makeFile('backend/core/config.py', 'Python'),
      makeFile('frontend/src/App.tsx', 'TypeScript'),
    ];
    const tree = buildExplorerTree(undefined, files);

    const byName = filterExplorerTree(tree, 'routes', '');
    expect(byName.matchCount).toBe(1);
    expect(byName.autoExpandedPaths.has('backend')).toBe(true);
    expect(byName.autoExpandedPaths.has('backend/api')).toBe(true);
    expect(byName.autoExpandedPaths.has('frontend')).toBe(false);

    const byLang = filterExplorerTree(tree, '', 'TypeScript');
    expect(byLang.matchCount).toBe(1);
    const flat = flattenVisibleTree(byLang.nodes, byLang.autoExpandedPaths);
    expect(flat.map((r) => r.node.path)).toEqual([
      'frontend',
      'frontend/src',
      'frontend/src/App.tsx',
    ]);
  });

  it('handles 2,000 scanned files cleanly without unbounded flat expansion', () => {
    const files: RepositoryFileItem[] = [];
    for (let index = 0; index < 2000; index += 1) {
      const folder = `pkg_${Math.floor(index / 50)}`;
      files.push(makeFile(`${folder}/file_${index}.py`, 'Python'));
    }

    const tree = buildExplorerTree(undefined, files);
    expect(tree).toHaveLength(40);
    expect(countTreeFiles(tree)).toBe(2000);

    const collapsedFlat = flattenVisibleTree(tree, new Set());
    expect(collapsedFlat).toHaveLength(40);
  });
});
