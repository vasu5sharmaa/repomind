import {
  AlertTriangle,
  Braces,
  ExternalLink,
  GitBranch,
  Info,
  Layers,
  X,
} from 'lucide-react';
import { Link } from 'react-router-dom';
import {
  buildGraphNodeExplorerTarget,
  getNodeTypeDisplayLabel,
  getRelationshipDisplayLabel,
} from '../../lib/architectureUtils';
import { formatNumber } from '../../lib/format';
import type {
  ArchitectureGraphEdge,
  ArchitectureGraphNode,
  ArchitectureGraphResponse,
} from '../../types/api';
import { Badge } from '../ui/Badge';
import { Button } from '../ui/Button';
import { Card, CardHeader } from '../ui/Card';

export interface ArchitectureDetailsPanelProps {
  repositoryId: string;
  graph: ArchitectureGraphResponse;
  selectedNode: ArchitectureGraphNode | null;
  selectedEdge: ArchitectureGraphEdge | null;
  nodeMap: ReadonlyMap<string, ArchitectureGraphNode>;
  onSelectNode: (nodeId: string | null) => void;
  onSelectEdge: (edgeId: string | null) => void;
  onInspectSymbolGraph: (filePath: string) => void;
  onClearSelection: () => void;
}

export function ArchitectureDetailsPanel({
  repositoryId,
  graph,
  selectedNode,
  selectedEdge,
  nodeMap,
  onSelectNode,
  onSelectEdge,
  onInspectSymbolGraph,
  onClearSelection,
}: ArchitectureDetailsPanelProps) {
  if (selectedNode) {
    const explorerUrl = buildGraphNodeExplorerTarget(repositoryId, selectedNode);
    const findings = selectedNode.data.finding_counts;
    const isIsolated =
      selectedNode.type !== 'symbol' &&
      selectedNode.data.in_degree === 0 &&
      selectedNode.data.out_degree === 0;
    const connectedEdges = graph.edges.filter(
      (edge) => edge.source === selectedNode.id || edge.target === selectedNode.id,
    );

    return (
      <Card className="space-y-4">
        <div className="flex items-start justify-between gap-2">
          <div className="min-w-0 space-y-1">
            <div className="flex flex-wrap items-center gap-1.5">
              <Badge variant={selectedNode.type === 'external_package' ? 'warning' : 'cyan'}>
                {getNodeTypeDisplayLabel(selectedNode.type)}
              </Badge>
              {selectedNode.data.in_cycle ? (
                <Badge variant="danger">
                  <AlertTriangle className="h-3 w-3" aria-hidden="true" />
                  <span>In Cycle</span>
                </Badge>
              ) : null}
              {selectedNode.data.is_important ? <Badge variant="violet">Important</Badge> : null}
            </div>
            <h2 className="break-all font-mono text-sm font-semibold text-ink">
              {selectedNode.label}
            </h2>
          </div>
          <Button
            variant="ghost"
            size="sm"
            onClick={onClearSelection}
            aria-label="Clear selected node"
          >
            <X className="h-4 w-4" aria-hidden="true" />
          </Button>
        </div>

        {isIsolated ? (
          <div className="rounded-lg border border-border-subtle bg-canvas/70 p-2.5 text-xs text-ink-muted">
            <span className="font-medium text-ink">Isolated in dependency graph:</span>{' '}
            This node has 0 dependency edges in this projection (for example tests, docs, scripts,
            or entrypoints). Isolated nodes are not dead code.
          </div>
        ) : null}

        <dl className="grid grid-cols-2 gap-2.5 rounded-lg border border-border-subtle bg-canvas/60 p-3 text-xs">
          {selectedNode.data.file_path ? (
            <div className="col-span-2">
              <dt className="text-[11px] text-ink-subtle">
                {selectedNode.type === 'package' ? 'Directory Path' : 'Repository Path'}
              </dt>
              <dd className="mt-0.5 break-all font-mono text-ink">{selectedNode.data.file_path}</dd>
            </div>
          ) : null}

          {selectedNode.data.package_name ? (
            <div className="col-span-2">
              <dt className="text-[11px] text-ink-subtle">Package Name</dt>
              <dd className="mt-0.5 break-all font-mono text-ink">
                {selectedNode.data.package_name}
              </dd>
            </div>
          ) : null}

          {selectedNode.data.language ? (
            <div>
              <dt className="text-[11px] text-ink-subtle">Language</dt>
              <dd className="mt-0.5 text-ink">{selectedNode.data.language}</dd>
            </div>
          ) : null}

          {selectedNode.data.symbol_kind ? (
            <div>
              <dt className="text-[11px] text-ink-subtle">Symbol Kind</dt>
              <dd className="mt-0.5 font-mono text-ink">{selectedNode.data.symbol_kind}</dd>
            </div>
          ) : null}

          {selectedNode.data.line_start !== null ? (
            <div>
              <dt className="text-[11px] text-ink-subtle">Line Range</dt>
              <dd className="mt-0.5 font-mono text-ink">
                L{selectedNode.data.line_start}
                {selectedNode.data.line_end && selectedNode.data.line_end > selectedNode.data.line_start
                  ? `–L${selectedNode.data.line_end}`
                  : ''}
              </dd>
            </div>
          ) : null}

          {selectedNode.data.line_count !== null ? (
            <div>
              <dt className="text-[11px] text-ink-subtle">Lines</dt>
              <dd className="mt-0.5 font-mono text-ink">
                {formatNumber(selectedNode.data.line_count)}
              </dd>
            </div>
          ) : null}

          {selectedNode.data.member_count !== null ? (
            <div>
              <dt className="text-[11px] text-ink-subtle">Member Files</dt>
              <dd className="mt-0.5 font-mono text-ink">
                {formatNumber(selectedNode.data.member_count)}
              </dd>
            </div>
          ) : null}

          <div>
            <dt className="text-[11px] text-ink-subtle">Symbols</dt>
            <dd className="mt-0.5 font-mono text-ink">
              {formatNumber(selectedNode.data.symbol_count)}
            </dd>
          </div>

          <div>
            <dt className="text-[11px] text-ink-subtle">In / Out Degree</dt>
            <dd className="mt-0.5 font-mono text-ink">
              {formatNumber(selectedNode.data.in_degree)} / {formatNumber(selectedNode.data.out_degree)}
            </dd>
          </div>
        </dl>

        {findings ? (
          <div className="space-y-2 rounded-lg border border-border-subtle bg-canvas/60 p-3 text-xs">
            <div className="flex items-center justify-between gap-2">
              <span className="font-medium text-ink">Static Analysis Findings Overlay</span>
              <Badge variant={findings.total > 0 ? 'warning' : 'neutral'}>
                {formatNumber(findings.total)} total
              </Badge>
            </div>
            <div className="flex flex-wrap gap-1.5 font-mono text-[11px]">
              <Badge variant={findings.critical > 0 ? 'danger' : 'neutral'}>
                critical {findings.critical}
              </Badge>
              <Badge variant={findings.high > 0 ? 'danger' : 'neutral'}>high {findings.high}</Badge>
              <Badge variant={findings.medium > 0 ? 'warning' : 'neutral'}>
                med {findings.medium}
              </Badge>
              <Badge variant="neutral">low {findings.low}</Badge>
              <Badge variant="neutral">info {findings.info}</Badge>
            </div>
          </div>
        ) : (
          <p className="text-[11px] text-ink-subtle">
            Static finding counts overlay is unavailable until a fresh M6 static analysis run is
            present.
          </p>
        )}

        <div className="flex flex-wrap items-center gap-2">
          {explorerUrl ? (
            <Link
              to={explorerUrl}
              className="inline-flex h-8 items-center gap-1.5 rounded-lg border border-violet-500/50 bg-violet-600 px-3 text-xs font-medium text-white transition-colors hover:bg-violet-500"
            >
              <span>Open in Explorer</span>
              <ExternalLink className="h-3.5 w-3.5" aria-hidden="true" />
            </Link>
          ) : selectedNode.type === 'external_package' ? (
            <span className="text-[11px] text-ink-subtle">
              External dependencies live outside repository source files.
            </span>
          ) : null}

          {selectedNode.type === 'file' && selectedNode.data.file_path ? (
            <Button
              variant="secondary"
              size="sm"
              onClick={() => onInspectSymbolGraph(selectedNode.data.file_path as string)}
            >
              <span className="inline-flex items-center gap-1.5">
                <Braces className="h-3.5 w-3.5" aria-hidden="true" />
                <span>Inspect Symbol Graph</span>
              </span>
            </Button>
          ) : null}
        </div>

        <div className="space-y-2 border-t border-border-subtle pt-3">
          <p className="text-xs font-semibold text-ink">
            Connected Edges in Subgraph ({connectedEdges.length})
          </p>
          {connectedEdges.length === 0 ? (
            <p className="text-xs text-ink-subtle">No edges connected in this view.</p>
          ) : (
            <ul className="max-h-48 space-y-1.5 overflow-y-auto pr-1 text-xs">
              {connectedEdges.map((edge) => {
                const isOutgoing = edge.source === selectedNode.id;
                const peerId = isOutgoing ? edge.target : edge.source;
                const peerNode = nodeMap.get(peerId);
                return (
                  <li key={edge.id}>
                    <button
                      type="button"
                      onClick={() => onSelectEdge(edge.id)}
                      className="flex w-full items-center justify-between gap-2 rounded-lg border border-border-subtle bg-canvas/60 px-2.5 py-1.5 text-left transition-colors hover:border-border-strong hover:bg-elevated"
                    >
                      <span className="min-w-0 truncate font-mono text-ink">
                        {isOutgoing ? '→ ' : '← '}
                        {peerNode?.label ?? peerId}
                      </span>
                      <span className="shrink-0 text-[10px] text-ink-muted">
                        {edge.data.is_cycle ? 'cycle' : edge.relationship_kind}
                      </span>
                    </button>
                  </li>
                );
              })}
            </ul>
          )}
        </div>
      </Card>
    );
  }

  if (selectedEdge) {
    const sourceNode = nodeMap.get(selectedEdge.source);
    const targetNode = nodeMap.get(selectedEdge.target);
    const firstImportLine = selectedEdge.data.line_numbers[0];
    const sourceFileExplorerUrl =
      sourceNode && sourceNode.type === 'file' && sourceNode.data.file_path
        ? buildGraphNodeExplorerTarget(repositoryId, {
            ...sourceNode,
            data: {
              ...sourceNode.data,
              line_start: firstImportLine ?? sourceNode.data.line_start,
            },
          })
        : null;

    return (
      <Card className="space-y-4">
        <div className="flex items-start justify-between gap-2">
          <div className="min-w-0 space-y-1">
            <div className="flex flex-wrap items-center gap-1.5">
              <Badge variant={selectedEdge.data.is_cycle ? 'danger' : 'violet'}>
                {getRelationshipDisplayLabel(selectedEdge.relationship_kind, selectedEdge.type)}
              </Badge>
              {selectedEdge.data.is_cycle ? <Badge variant="danger">Cycle Edge</Badge> : null}
            </div>
            <h2 className="break-all font-mono text-xs font-semibold text-ink">
              {sourceNode?.label ?? selectedEdge.source} → {targetNode?.label ?? selectedEdge.target}
            </h2>
          </div>
          <Button
            variant="ghost"
            size="sm"
            onClick={onClearSelection}
            aria-label="Clear selected edge"
          >
            <X className="h-4 w-4" aria-hidden="true" />
          </Button>
        </div>

        <dl className="grid grid-cols-2 gap-2.5 rounded-lg border border-border-subtle bg-canvas/60 p-3 text-xs">
          <div>
            <dt className="text-[11px] text-ink-subtle">Relationship Kind</dt>
            <dd className="mt-0.5 font-mono text-ink">{selectedEdge.relationship_kind}</dd>
          </div>
          <div>
            <dt className="text-[11px] text-ink-subtle">Edge Type</dt>
            <dd className="mt-0.5 font-mono text-ink">{selectedEdge.type}</dd>
          </div>
          <div>
            <dt className="text-[11px] text-ink-subtle">Import References (Weight)</dt>
            <dd className="mt-0.5 font-mono text-ink">{formatNumber(selectedEdge.data.weight)}</dd>
          </div>
          <div>
            <dt className="text-[11px] text-ink-subtle">Circular Dependency</dt>
            <dd className="mt-0.5 text-ink">{selectedEdge.data.is_cycle ? 'Yes' : 'No'}</dd>
          </div>
        </dl>

        <div className="space-y-1.5">
          <p className="text-xs font-semibold text-ink">Endpoints</p>
          <div className="flex flex-col gap-1.5 text-xs">
            <button
              type="button"
              onClick={() => onSelectNode(selectedEdge.source)}
              className="truncate rounded-lg border border-border-subtle bg-canvas/60 px-2.5 py-1.5 text-left font-mono text-ink hover:border-border-strong hover:bg-elevated"
            >
              Source: {sourceNode?.label ?? selectedEdge.source}
            </button>
            <button
              type="button"
              onClick={() => onSelectNode(selectedEdge.target)}
              className="truncate rounded-lg border border-border-subtle bg-canvas/60 px-2.5 py-1.5 text-left font-mono text-ink hover:border-border-strong hover:bg-elevated"
            >
              Target: {targetNode?.label ?? selectedEdge.target}
            </button>
          </div>
        </div>

        <div className="space-y-1.5">
          <p className="text-xs font-semibold text-ink">
            Imported Modules ({selectedEdge.data.imported_modules.length})
          </p>
          {selectedEdge.data.imported_modules.length === 0 ? (
            <p className="text-xs text-ink-subtle">No module names attached to this edge.</p>
          ) : (
            <ul className="flex max-h-36 flex-wrap gap-1.5 overflow-y-auto">
              {selectedEdge.data.imported_modules.map((modName) => (
                <li
                  key={modName}
                  className="break-all rounded border border-border-subtle bg-canvas px-2 py-0.5 font-mono text-[11px] text-ink"
                >
                  {modName}
                </li>
              ))}
            </ul>
          )}
        </div>

        <div className="space-y-1.5">
          <p className="text-xs font-semibold text-ink">
            Import Line Numbers ({selectedEdge.data.line_numbers.length})
          </p>
          {selectedEdge.data.line_numbers.length === 0 ? (
            <p className="text-xs text-ink-subtle">Line numbers not recorded for this edge type.</p>
          ) : (
            <div className="flex flex-wrap gap-1.5 font-mono text-[11px]">
              {selectedEdge.data.line_numbers.map((lineNo) => (
                <span
                  key={lineNo}
                  className="rounded border border-border-subtle bg-canvas px-2 py-0.5 text-cyan-200"
                >
                  L{lineNo}
                </span>
              ))}
            </div>
          )}
        </div>

        {sourceFileExplorerUrl ? (
          <Link
            to={sourceFileExplorerUrl}
            className="inline-flex h-8 items-center gap-1.5 rounded-lg border border-violet-500/50 bg-violet-600 px-3 text-xs font-medium text-white transition-colors hover:bg-violet-500"
          >
            <span>
              Open Source File{firstImportLine ? ` at L${firstImportLine}` : ''}
            </span>
            <ExternalLink className="h-3.5 w-3.5" aria-hidden="true" />
          </Link>
        ) : null}
      </Card>
    );
  }

  return (
    <Card className="space-y-4">
      <CardHeader
        title="Graph Metrics & Cycles"
        description="Full repository parse totals vs. returned bounded subgraph"
        action={<Layers className="h-4 w-4 text-cyan-300" aria-hidden="true" />}
      />

      <div className="space-y-3 text-xs">
        <div className="rounded-lg border border-border-subtle bg-canvas/65 p-3">
          <p className="text-[11px] font-semibold uppercase tracking-wider text-ink-subtle">
            Returned Bounded Subgraph
          </p>
          <div className="mt-2 grid grid-cols-2 gap-2">
            <div>
              <span className="text-ink-subtle">Returned Nodes</span>
              <p className="font-mono text-base font-semibold text-cyan-200">
                {formatNumber(graph.metrics.returned_node_count)}
              </p>
            </div>
            <div>
              <span className="text-ink-subtle">Returned Edges</span>
              <p className="font-mono text-base font-semibold text-cyan-200">
                {formatNumber(graph.metrics.returned_edge_count)}
              </p>
            </div>
          </div>
        </div>

        <div className="rounded-lg border border-border-subtle bg-canvas/65 p-3">
          <p className="text-[11px] font-semibold uppercase tracking-wider text-ink-subtle">
            Full Repository Parse Totals
          </p>
          <dl className="mt-2 grid grid-cols-2 gap-2">
            <div>
              <dt className="text-ink-subtle">Full Nodes</dt>
              <dd className="font-mono font-semibold text-ink">
                {formatNumber(graph.metrics.full_node_count)}
              </dd>
            </div>
            <div>
              <dt className="text-ink-subtle">Full Edges</dt>
              <dd className="font-mono font-semibold text-ink">
                {formatNumber(graph.metrics.full_edge_count)}
              </dd>
            </div>
            <div>
              <dt className="text-ink-subtle">Repository Files</dt>
              <dd className="font-mono font-semibold text-ink">
                {formatNumber(graph.metrics.full_file_count)}
              </dd>
            </div>
            <div>
              <dt className="text-ink-subtle">Packages / Dirs</dt>
              <dd className="font-mono font-semibold text-ink">
                {formatNumber(graph.metrics.full_package_count)}
              </dd>
            </div>
            <div>
              <dt className="text-ink-subtle">Isolated Nodes</dt>
              <dd className="font-mono font-semibold text-ink">
                {formatNumber(graph.metrics.isolated_node_count)}
              </dd>
            </div>
            <div>
              <dt className="text-ink-subtle">Circular Cycles / SCCs</dt>
              <dd className="font-mono font-semibold text-ink">
                {formatNumber(graph.metrics.circular_dependency_count)} /{' '}
                {formatNumber(graph.metrics.scc_group_count)}
              </dd>
            </div>
          </dl>
          <p className="mt-2 text-[11px] text-ink-subtle">
            Isolated nodes simply have zero internal/external import edges in this view and are not
            dead code.
          </p>
        </div>

        <div className="space-y-2">
          <div className="flex items-center justify-between gap-2">
            <span className="inline-flex items-center gap-1.5 font-semibold text-ink">
              <GitBranch className="h-3.5 w-3.5 text-rose-300" aria-hidden="true" />
              <span>Detected Cycles ({graph.cycles.length})</span>
            </span>
            {graph.cycles_truncated ? (
              <Badge variant="warning">Cycles truncated</Badge>
            ) : null}
          </div>

          {graph.cycles.length === 0 ? (
            <p className="rounded-lg border border-border-subtle bg-canvas/50 px-3 py-2 text-ink-muted">
              Zero circular import cycles detected across parsed files.
            </p>
          ) : (
            <ul className="max-h-44 space-y-1.5 overflow-y-auto pr-1">
              {graph.cycles.map((cycle, index) => (
                <li
                  key={`${cycle.join('->')}-${index}`}
                  className="rounded-lg border border-rose-500/35 bg-rose-950/20 px-2.5 py-2 font-mono text-[11px] text-rose-100"
                >
                  <div className="flex flex-wrap items-center gap-1">
                    {cycle.map((step, stepIdx) => {
                      const matchedNode = Array.from(nodeMap.values()).find(
                        (candidate) =>
                          candidate.data.file_path === step || candidate.label === step,
                      );
                      return (
                        <span key={`${step}-${stepIdx}`} className="inline-flex items-center gap-1">
                          {matchedNode ? (
                            <button
                              type="button"
                              onClick={() => onSelectNode(matchedNode.id)}
                              className="underline decoration-rose-400/60 underline-offset-2 hover:text-white"
                            >
                              {step}
                            </button>
                          ) : (
                            <span>{step}</span>
                          )}
                          {stepIdx < cycle.length - 1 ? <span>→</span> : null}
                        </span>
                      );
                    })}
                  </div>
                </li>
              ))}
            </ul>
          )}
        </div>

        <div className="rounded-lg border border-border-subtle bg-surface/80 p-2.5 text-[11px] leading-relaxed text-ink-subtle">
          <div className="flex items-start gap-2">
            <Info className="mt-0.5 h-3.5 w-3.5 shrink-0 text-cyan-300" aria-hidden="true" />
            <p>{graph.disclaimer}</p>
          </div>
        </div>
      </div>
    </Card>
  );
}
