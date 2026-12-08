import {
  Background,
  Controls,
  MarkerType,
  MiniMap,
  ReactFlow,
  ReactFlowProvider,
  useReactFlow,
} from '@xyflow/react';
import type { Edge, EdgeMouseHandler, NodeMouseHandler, NodeTypes } from '@xyflow/react';
import '@xyflow/react/dist/style.css';
import { Keyboard, LocateFixed, Map as MapIcon, Search } from 'lucide-react';
import { useEffect, useMemo, useRef, useState } from 'react';
import {
  filterArchitectureNodes,
  getNodeTypeDisplayLabel,
} from '../../lib/architectureUtils';
import type {
  ArchitectureGraphEdge,
  ArchitectureGraphNode,
  ArchitectureGraphResponse,
} from '../../types/api';
import { Badge } from '../ui/Badge';
import { Button } from '../ui/Button';
import { ArchitectureNodeCard } from './ArchitectureNodeCard';
import type { ArchitectureFlowNode } from './ArchitectureNodeCard';

const NODE_TYPES: NodeTypes = {
  architectureNode: ArchitectureNodeCard,
};

function usePrefersReducedMotion(): boolean {
  const [reduced, setReduced] = useState(false);

  useEffect(() => {
    if (typeof window === 'undefined' || typeof window.matchMedia !== 'function') {
      return;
    }
    const query = window.matchMedia('(prefers-reduced-motion: reduce)');
    setReduced(query.matches);
    const onChange = () => setReduced(query.matches);
    query.addEventListener?.('change', onChange);
    return () => query.removeEventListener?.('change', onChange);
  }, []);

  return reduced;
}

function buildEdgeVisualStyle(
  edge: ArchitectureGraphEdge,
  isSelected: boolean,
): {
  stroke: string;
  strokeWidth: number;
  strokeDasharray?: string;
  label?: string;
  markerColor?: string;
} {
  if (edge.data.is_cycle) {
    return {
      stroke: isSelected ? '#fda4af' : '#f43f5e',
      strokeWidth: isSelected ? 3 : 2.2,
      label: edge.data.weight > 1 ? `CYCLE (${edge.data.weight})` : 'CYCLE',
      markerColor: '#f43f5e',
    };
  }
  if (edge.relationship_kind === 'containment') {
    return {
      stroke: isSelected ? '#34d399' : '#475569',
      strokeWidth: isSelected ? 2.2 : 1.4,
      strokeDasharray: '3 4',
    };
  }
  if (edge.relationship_kind === 'aggregation') {
    return {
      stroke: isSelected ? '#c4b5fd' : '#8b5cf6',
      strokeWidth: isSelected ? 3 : 2.2,
      label: edge.data.weight > 1 ? String(edge.data.weight) : undefined,
      markerColor: '#8b5cf6',
    };
  }
  if (edge.type === 'external_import') {
    return {
      stroke: isSelected ? '#fcd34d' : '#d97706',
      strokeWidth: isSelected ? 2.4 : 1.6,
      strokeDasharray: '6 4',
      markerColor: '#d97706',
    };
  }
  return {
    stroke: isSelected ? '#67e8f9' : '#06b6d4',
    strokeWidth: isSelected ? 2.5 : 1.6,
    label: edge.data.weight > 1 ? String(edge.data.weight) : undefined,
    markerColor: '#06b6d4',
  };
}

export interface ArchitectureCanvasProps {
  graph: ArchitectureGraphResponse;
  selectedNodeId: string | null;
  selectedEdgeId: string | null;
  onSelectNode: (nodeId: string | null) => void;
  onSelectEdge: (edgeId: string | null) => void;
  resetTrigger: number;
}

function ArchitectureCanvasInner({
  graph,
  selectedNodeId,
  selectedEdgeId,
  onSelectNode,
  onSelectEdge,
  resetTrigger,
}: ArchitectureCanvasProps) {
  const reactFlow = useReactFlow();
  const prefersReducedMotion = usePrefersReducedMotion();

  const [nodeSearch, setNodeSearch] = useState('');
  const [showMiniMap, setShowMiniMap] = useState(true);
  const [showAccessibleDirectory, setShowAccessibleDirectory] = useState(false);

  const initialFitKeyRef = useRef<string | null>(null);
  const lastResetRef = useRef<number>(resetTrigger);

  const graphViewportKey = `${graph.repository_id}:${graph.parse_run_id}:${graph.view}:${graph.focus_path ?? ''}`;

  const matchingNodes = useMemo(
    () => filterArchitectureNodes(graph.nodes, nodeSearch),
    [graph.nodes, nodeSearch],
  );
  const matchIdSet = useMemo(() => {
    if (!nodeSearch.trim()) {
      return new Set<string>();
    }
    return new Set(matchingNodes.map((n) => n.id));
  }, [matchingNodes, nodeSearch]);

  const flowNodes: ArchitectureFlowNode[] = useMemo(
    () =>
      graph.nodes.map((node) => ({
        id: node.id,
        type: 'architectureNode',
        position: { x: node.position.x, y: node.position.y },
        selected: node.id === selectedNodeId,
        draggable: false,
        data: {
          graphNode: node,
          isSearchMatch: matchIdSet.has(node.id),
        },
      })),
    [graph.nodes, matchIdSet, selectedNodeId],
  );

  const flowEdges: Edge[] = useMemo(
    () =>
      graph.edges.map((edge) => {
        const isSelected = edge.id === selectedEdgeId;
        const visual = buildEdgeVisualStyle(edge, isSelected);
        return {
          id: edge.id,
          source: edge.source,
          target: edge.target,
          selected: isSelected,
          animated: Boolean(edge.animated && !prefersReducedMotion),
          label: visual.label,
          labelStyle: { fill: '#e2e8f0', fontSize: 10, fontWeight: 600 },
          labelBgStyle: { fill: '#0f172a', fillOpacity: 0.9 },
          style: {
            stroke: visual.stroke,
            strokeWidth: visual.strokeWidth,
            strokeDasharray: visual.strokeDasharray,
          },
          markerEnd: visual.markerColor
            ? {
                type: MarkerType.ArrowClosed,
                color: visual.markerColor,
                width: 16,
                height: 16,
              }
            : undefined,
        };
      }),
    [graph.edges, prefersReducedMotion, selectedEdgeId],
  );

  // Fit only when graph dataset identity changes or user triggers Reset View — preserve zoom/pan on selection
  useEffect(() => {
    const resetChanged = lastResetRef.current !== resetTrigger;
    if (initialFitKeyRef.current !== graphViewportKey || resetChanged) {
      initialFitKeyRef.current = graphViewportKey;
      lastResetRef.current = resetTrigger;
      const frame = window.requestAnimationFrame(() => {
        void reactFlow.fitView({
          padding: 0.16,
          duration: prefersReducedMotion ? 0 : 200,
        });
      });
      return () => window.cancelAnimationFrame(frame);
    }
    return undefined;
  }, [graphViewportKey, prefersReducedMotion, reactFlow, resetTrigger]);

  const focusAndSelectNode = (node: ArchitectureGraphNode) => {
    onSelectEdge(null);
    onSelectNode(node.id);
    void reactFlow.fitView({
      nodes: [{ id: node.id }],
      padding: 0.5,
      maxZoom: 1.25,
      duration: prefersReducedMotion ? 0 : 250,
    });
  };

  const handleNodeClick: NodeMouseHandler<ArchitectureFlowNode> = (_event, node) => {
    onSelectEdge(null);
    onSelectNode(node.id);
  };

  const handleEdgeClick: EdgeMouseHandler = (_event, edge) => {
    onSelectNode(null);
    onSelectEdge(edge.id);
  };

  return (
    <div className="space-y-3">
      {/* Search, Legend, and Accessibility Bar */}
      <div className="flex flex-col gap-2.5 rounded-xl border border-border-subtle bg-surface/90 p-3">
        <div className="flex flex-col gap-2 lg:flex-row lg:items-center lg:justify-between">
          <div className="relative min-w-0 flex-1">
            <Search
              className="pointer-events-none absolute left-2.5 top-2.5 h-3.5 w-3.5 text-ink-subtle"
              aria-hidden="true"
            />
            <input
              type="text"
              value={nodeSearch}
              onChange={(event) => setNodeSearch(event.target.value)}
              placeholder="Search or jump to node by label or path..."
              aria-label="Search graph nodes by label or path"
              className="h-8 w-full rounded-lg border border-border-strong bg-canvas pl-8 pr-3 text-xs text-ink placeholder:text-ink-subtle"
            />
          </div>

          <div className="flex flex-wrap items-center gap-1.5">
            <Button
              variant="secondary"
              size="sm"
              onClick={() =>
                void reactFlow.fitView({
                  padding: 0.16,
                  duration: prefersReducedMotion ? 0 : 200,
                })
              }
            >
              <span className="inline-flex items-center gap-1.5">
                <LocateFixed className="h-3.5 w-3.5" aria-hidden="true" />
                <span>Fit View</span>
              </span>
            </Button>

            <Button
              variant="ghost"
              size="sm"
              onClick={() => setShowMiniMap((prev) => !prev)}
              aria-pressed={showMiniMap}
            >
              <span className="inline-flex items-center gap-1.5">
                <MapIcon className="h-3.5 w-3.5" aria-hidden="true" />
                <span className="hidden sm:inline">{showMiniMap ? 'Hide MiniMap' : 'MiniMap'}</span>
              </span>
            </Button>

            <Button
              variant="secondary"
              size="sm"
              onClick={() => setShowAccessibleDirectory((prev) => !prev)}
              aria-expanded={showAccessibleDirectory}
            >
              <span className="inline-flex items-center gap-1.5">
                <Keyboard className="h-3.5 w-3.5" aria-hidden="true" />
                <span>Accessible Node List ({graph.nodes.length})</span>
              </span>
            </Button>
          </div>
        </div>

        {nodeSearch.trim() ? (
          <div className="flex flex-wrap items-center gap-1.5 text-[11px]">
            <span className="text-ink-muted">
              Matches ({matchingNodes.length}):
            </span>
            {matchingNodes.slice(0, 8).map((node) => (
              <button
                key={node.id}
                type="button"
                onClick={() => focusAndSelectNode(node)}
                className="rounded border border-cyan-500/40 bg-cyan-950/30 px-2 py-0.5 font-mono text-cyan-100 hover:bg-cyan-900/40"
              >
                {node.label}
              </button>
            ))}
            {matchingNodes.length === 0 ? (
              <span className="text-amber-200">No matching nodes in returned subgraph.</span>
            ) : null}
          </div>
        ) : null}

        {/* Explicit Non-Color + Pattern Legend */}
        <div className="flex flex-wrap items-center gap-x-3 gap-y-1 text-[11px] text-ink-muted">
          <span className="font-mono text-violet-200">[PKG] Package</span>
          <span className="font-mono text-cyan-200">[FILE] Source File</span>
          <span className="font-mono text-emerald-200">[SYM] Symbol</span>
          <span className="font-mono text-amber-200">[EXT DEP] External</span>
          <span className="text-rose-300">━━ CYCLE (circular edge)</span>
          <span className="text-cyan-300">── Dependency</span>
          <span className="text-violet-300">━━ Aggregation</span>
          <span className="text-slate-400">┄┄ Containment</span>
        </div>
      </div>

      {/* Interactive React Flow Canvas */}
      <div
        aria-label="Interactive architecture dependency graph canvas"
        className="h-[440px] w-full overflow-hidden rounded-xl border border-border-subtle bg-canvas sm:h-[520px] xl:h-[600px]"
      >
        <ReactFlow
          nodes={flowNodes}
          edges={flowEdges}
          nodeTypes={NODE_TYPES}
          onNodeClick={handleNodeClick}
          onEdgeClick={handleEdgeClick}
          onPaneClick={() => {
            onSelectNode(null);
            onSelectEdge(null);
          }}
          fitView
          minZoom={0.1}
          maxZoom={2.2}
          nodesDraggable={false}
          nodesConnectable={false}
          proOptions={{ hideAttribution: true }}
        >
          <Background color="#1e293b" gap={20} size={1} />
          <Controls
            showInteractive={false}
            className="!rounded-lg !border !border-border-strong !bg-surface/95 !shadow-lg [&>button]:!border-border-subtle [&>button]:!bg-surface [&>button]:!text-ink [&>button:hover]:!bg-elevated"
          />
          {showMiniMap ? (
            <MiniMap
              pannable
              zoomable
              className="!hidden !rounded-lg !border !border-border-strong !bg-surface/95 sm:!block"
              nodeColor={(node) => {
                const graphNode = (node as ArchitectureFlowNode).data?.graphNode;
                if (!graphNode) {
                  return '#475569';
                }
                if (graphNode.data.in_cycle) {
                  return '#f43f5e';
                }
                switch (graphNode.type) {
                  case 'package':
                    return '#8b5cf6';
                  case 'file':
                    return '#06b6d4';
                  case 'symbol':
                    return '#10b981';
                  case 'external_package':
                    return '#d97706';
                }
              }}
              maskColor="rgba(2, 6, 23, 0.72)"
            />
          ) : null}
        </ReactFlow>
      </div>

      {/* Accessible Keyboard Alternative List */}
      {showAccessibleDirectory ? (
        <section
          aria-label="Accessible graph nodes and edges directory"
          className="space-y-3 rounded-xl border border-border-subtle bg-surface/90 p-3 text-xs"
        >
          <div className="flex flex-wrap items-center justify-between gap-2">
            <h3 className="font-semibold text-ink">
              Keyboard Node Directory ({matchingNodes.length} shown of {graph.nodes.length})
            </h3>
            <span className="text-[11px] text-ink-muted">
              Select any node to inspect metadata and connected edges without mouse panning.
            </span>
          </div>

          <ul className="grid max-h-64 grid-cols-1 gap-1.5 overflow-y-auto pr-1 sm:grid-cols-2">
            {matchingNodes.map((node) => {
              const isSelected = node.id === selectedNodeId;
              return (
                <li key={node.id}>
                  <button
                    type="button"
                    aria-pressed={isSelected}
                    onClick={() => focusAndSelectNode(node)}
                    className={`flex w-full items-center justify-between gap-2 rounded-lg border px-2.5 py-2 text-left transition-colors ${
                      isSelected
                        ? 'border-cyan-400 bg-cyan-950/30 text-ink'
                        : 'border-border-subtle bg-canvas/60 text-ink-muted hover:border-border-strong hover:text-ink'
                    }`}
                  >
                    <div className="min-w-0">
                      <p className="truncate font-mono font-medium text-ink">{node.label}</p>
                      <p className="truncate text-[11px] text-ink-subtle">
                        {getNodeTypeDisplayLabel(node.type)}
                        {node.data.file_path ? ` · ${node.data.file_path}` : ''}
                      </p>
                    </div>
                    <div className="flex shrink-0 items-center gap-1">
                      {node.data.in_cycle ? <Badge variant="danger">Cycle</Badge> : null}
                      <span className="font-mono text-[10px] text-ink-subtle">
                        {node.data.in_degree}/{node.data.out_degree}
                      </span>
                    </div>
                  </button>
                </li>
              );
            })}
          </ul>
        </section>
      ) : null}
    </div>
  );
}

export function ArchitectureCanvas(props: ArchitectureCanvasProps) {
  return (
    <ReactFlowProvider>
      <ArchitectureCanvasInner {...props} />
    </ReactFlowProvider>
  );
}
