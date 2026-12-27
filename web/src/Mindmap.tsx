import { t as tr } from './i18n';
import { useEffect, useMemo, useRef, useState } from 'react';
import { ZoomIn, ZoomOut, Maximize2, Minimize2, RotateCcw, X } from 'lucide-react';
import type { MindNode } from './api';
import { layoutMindmap } from './treeLayout';
const colors = ['#668ce3', '#9a7bc8', '#65a9ab', '#80aa79', '#c5a065'];
function branchInk(branch: number) {
  return 'var(--mindmap-branch-ink, ' + colors[branch % colors.length] + ')';
}

function branchFill(branch: number) {
  return 'var(--mindmap-branch-fill, ' + colors[branch % colors.length] + '12)';
}

export default function Mindmap({ root }: { root: MindNode }) {
  const [collapsed, setCollapsed] = useState(new Set<string>()),
    [zoom, setZoom] = useState(0.8),
    [large, setLarge] = useState(false);
  const viewport = useRef<HTMLDivElement>(null),
    pointers = useRef(new Map<number, { x: number; y: number }>()),
    drag = useRef<{
      x: number;
      y: number;
      left: number;
      top: number;
      distance: number;
      zoom: number;
    } | null>(null);
  const layout = useMemo(() => layoutMindmap(root, collapsed), [root, collapsed]);
  const fit = () => {
    const el = viewport.current;
    if (el)
      setZoom(
        Math.max(
          0.2,
          Math.min(
            1.2,
            (el.clientWidth - 40) / layout.width,
            (el.clientHeight - 40) / layout.height,
          ),
        ),
      );
  };
  useEffect(() => {
    fit();
  }, [layout, large]);
  useEffect(() => {
    if (!large) return;
    const before = document.body.style.overflow;
    document.body.style.overflow = 'hidden';
    const escape = (e: KeyboardEvent) => {
      if (e.key === 'Escape') {
        e.stopImmediatePropagation();
        setLarge(false);
      }
    };
    document.addEventListener('keydown', escape, true);
    return () => {
      document.body.style.overflow = before;
      document.removeEventListener('keydown', escape, true);
    };
  }, [large]);
  const change = (value: number) => setZoom(Math.max(0.2, Math.min(2.5, value)));
  return (
    <div className={`mindmap-view ${large ? 'mindmap-fullscreen' : ''}`}>
      <div className="map-toolbar">
        <span>
          {tr('思维导图')}
          <small>{tr('点击节点折叠分支')}</small>
        </span>
        <div>
          <button className="icon" aria-label={tr('导图缩小')} onClick={() => change(zoom - 0.15)}>
            <ZoomOut size={17} />
          </button>
          <button className="map-scale" aria-label={tr('适应画布')} onClick={fit}>
            {Math.round(zoom * 100)}%
          </button>
          <button className="icon" aria-label={tr('导图放大')} onClick={() => change(zoom + 0.15)}>
            <ZoomIn size={17} />
          </button>
          <button
            className="icon"
            aria-label={tr('导图重置')}
            onClick={() => {
              setCollapsed(new Set());
              fit();
            }}
          >
            <RotateCcw size={15} />
          </button>
          <button
            className="icon"
            aria-label={large ? tr('关闭导图大图') : tr('查看导图大图')}
            onClick={() => setLarge(!large)}
          >
            {large ? <X size={19} /> : <Maximize2 size={17} />}
          </button>
        </div>
      </div>
      <div
        className="map-viewport"
        ref={viewport}
        onPointerDown={(event) => {
          if ((event.target as Element).closest('[role=button]')) return;
          const el = viewport.current!;
          el.setPointerCapture(event.pointerId);
          pointers.current.set(event.pointerId, { x: event.clientX, y: event.clientY });
          const points = [...pointers.current.values()];
          drag.current = {
            x: event.clientX,
            y: event.clientY,
            left: el.scrollLeft,
            top: el.scrollTop,
            distance:
              points.length === 2
                ? Math.hypot(points[0].x - points[1].x, points[0].y - points[1].y)
                : 0,
            zoom,
          };
        }}
        onPointerMove={(event) => {
          if (!drag.current || !pointers.current.has(event.pointerId)) return;
          const el = viewport.current!;
          pointers.current.set(event.pointerId, { x: event.clientX, y: event.clientY });
          const points = [...pointers.current.values()];
          if (points.length === 2 && drag.current.distance) {
            change(
              (drag.current.zoom *
                Math.hypot(points[0].x - points[1].x, points[0].y - points[1].y)) /
                drag.current.distance,
            );
          } else {
            el.scrollLeft = drag.current.left - (event.clientX - drag.current.x);
            el.scrollTop = drag.current.top - (event.clientY - drag.current.y);
          }
        }}
        onPointerUp={(event) => {
          pointers.current.delete(event.pointerId);
          if (!pointers.current.size) drag.current = null;
        }}
        onPointerCancel={() => {
          pointers.current.clear();
          drag.current = null;
        }}
      >
        <div
          className="map-canvas"
          style={{ width: layout.width * zoom, height: layout.height * zoom }}
        >
          <svg
            aria-label={tr('会议思维导图')}
            role="img"
            width={layout.width}
            height={layout.height}
            style={{ transform: `scale(${zoom})`, transformOrigin: '0 0' }}
          >
            {layout.edges.map(({ from, to }) => {
              const x1 = from.x + from.width,
                y1 = from.y + from.height / 2,
                x2 = to.x,
                y2 = to.y + to.height / 2;
              return (
                <path
                  key={to.id}
                  d={`M${x1} ${y1} C${x1 + 40} ${y1},${x2 - 40} ${y2},${x2} ${y2}`}
                  fill="none"
                  stroke={branchInk(to.branch)}
                  strokeWidth={1.8}
                  opacity={0.7}
                />
              );
            })}
            {layout.nodes.map((node) => (
              <g
                key={node.id}
                role="button"
                tabIndex={0}
                aria-label={`${node.label}${node.children.length ? tr('，折叠分支') : collapsed.has(node.id) ? tr('，展开分支') : ''}`}
                onClick={() =>
                  setCollapsed((previous) => {
                    const next = new Set(previous);
                    if (next.has(node.id)) next.delete(node.id);
                    else next.add(node.id);
                    return next;
                  })
                }
                onKeyDown={(event) => {
                  if (event.key === 'Enter' || event.key === ' ') {
                    event.preventDefault();
                    setCollapsed((previous) => {
                      const next = new Set(previous);
                      if (next.has(node.id)) next.delete(node.id);
                      else next.add(node.id);
                      return next;
                    });
                  }
                }}
                className={`map-node map-depth-${node.depth}`}
              >
                <rect
                  x={node.x}
                  y={node.y}
                  width={node.width}
                  height={node.height}
                  rx={node.depth === 0 ? 12 : 8}
                  fill={
                    node.depth === 0
                      ? 'var(--mindmap-root-fill, #2859d9)'
                      : node.depth === 1
                        ? branchFill(node.branch)
                        : 'transparent'
                  }
                  stroke={
                    node.depth === 1
                      ? 'var(--mindmap-branch-ink, ' + colors[node.branch % colors.length] + '45)'
                      : 'none'
                  }
                />
                {node.lines.map((line, i) => (
                  <text
                    key={i}
                    x={node.x + 13}
                    y={node.y + 25 + i * 22}
                    fill={node.depth === 0 ? 'var(--mindmap-root-ink, white)' : undefined}
                    fontSize={node.depth === 0 ? 15 : 14}
                    fontWeight={node.depth < 2 ? 600 : 400}
                  >
                    {line}
                  </text>
                ))}
                {node.children.length > 0 || collapsed.has(node.id) ? (
                  <g>
                    <circle
                      cx={node.x + node.width}
                      cy={node.y + node.height / 2}
                      r={6}
                      fill={branchInk(node.branch)}
                    />
                    <text
                      x={node.x + node.width}
                      y={node.y + node.height / 2 + 3}
                      textAnchor="middle"
                      fill="var(--mindmap-toggle-ink, white)"
                      fontSize={9}
                    >
                      {collapsed.has(node.id) ? '+' : '−'}
                    </text>
                  </g>
                ) : null}
              </g>
            ))}
          </svg>
        </div>
      </div>
      <div className="map-hint">
        <Minimize2 size={12} />
        {tr('拖动平移 · 双指缩放')}
        {!large && (
          <button onClick={() => setLarge(true)}>
            {tr('查看大图')}
            <Maximize2 size={11} />
          </button>
        )}
      </div>
    </div>
  );
}
