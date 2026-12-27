import { t as tr } from './i18n';
import type { MindNode } from './api';
export type MapNode = {
  id: string;
  label: string;
  lines: string[];
  x: number;
  y: number;
  width: number;
  height: number;
  depth: number;
  branch: number;
  children: string[];
};
export type MapLayout = {
  nodes: MapNode[];
  edges: { from: MapNode; to: MapNode }[];
  width: number;
  height: number;
};
export function layoutMindmap(root: MindNode, collapsed: Set<string> = new Set()): MapLayout {
  const nodes: MapNode[] = [],
    widths: number[] = [];
  let count = 0;
  const wrap = (text: string) => {
    const lines: string[] = [];
    let line = '',
      size = 0;
    for (const c of [...text]) {
      const step = /[\u0000-\u00ff]/.test(c) ? 7.5 : 14;
      if (size + step > 224 && line) {
        lines.push(line);
        line = '';
        size = 0;
      }
      line += c;
      size += step;
    }
    if (line) lines.push(line);
    return lines.length ? lines : [tr('未命名')];
  };
  const visit = (
    input: MindNode,
    id: string,
    depth: number,
    branch: number,
  ): { node: MapNode; height: number } => {
    const lines = wrap(String(input.label || tr('未命名'))),
      width = Math.min(
        252,
        Math.max(
          depth === 0 ? 160 : 106,
          ...lines.map(
            (line) =>
              [...line].reduce((n, c) => n + (/[\u0000-\u00ff]/.test(c) ? 7.5 : 14), 0) + 26,
          ),
        ),
      );
    const node: MapNode = {
      id,
      label: input.label,
      lines,
      x: 0,
      y: 0,
      width,
      height: lines.length * 22 + 24,
      depth,
      branch,
      children: [],
    };
    nodes.push(node);
    widths[depth] = Math.max(widths[depth] || 0, width);
    count++;
    let cursor = 0;
    const children = !collapsed.has(id) && depth < 7 && count < 180 ? input.children || [] : [];
    for (let i = 0; i < children.length && count < 180; i++) {
      const child = visit(children[i], id + '.' + i, depth + 1, depth === 0 ? i : branch);
      node.children.push(child.node.id);
      const shift = cursor;
      for (const n of nodes)
        if (n.id === child.node.id || n.id.startsWith(child.node.id + '.')) n.y += shift;
      cursor += child.height + 22;
    }
    const height = Math.max(node.height, cursor ? cursor - 22 : 0);
    node.y = (height - node.height) / 2;
    return { node, height };
  };
  const tree = visit(root, '0', 0, 0);
  const offsets = [44];
  for (let i = 1; i < widths.length; i++) offsets[i] = offsets[i - 1] + widths[i - 1] + 76;
  for (const n of nodes) {
    n.x = offsets[n.depth];
    n.y += 36;
  }
  const byId = new Map(nodes.map((n) => [n.id, n]));
  const edges = nodes.flatMap((from) => from.children.map((id) => ({ from, to: byId.get(id)! })));
  return { nodes, edges, width: offsets.at(-1)! + widths.at(-1)! + 44, height: tree.height + 72 };
}
