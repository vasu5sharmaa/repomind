import { Handle, Position } from '@xyflow/react';
import type { Node, NodeProps } from '@xyflow/react';
import { AlertTriangle, Box, Braces, FileCode2, Package, Star } from 'lucide-react';
import type { ArchitectureGraphNode } from '../../types/api';

export interface ArchitectureFlowNodeData extends Record<string, unknown> {
  graphNode: ArchitectureGraphNode;
  isSearchMatch?: boolean;
}

export type ArchitectureFlowNode = Node<ArchitectureFlowNodeData, 'architectureNode'>;

function getTypeStyle(node: ArchitectureGraphNode): {
  badge: string;
  cardClass: string;
  typeTagClass: string;
  Icon: typeof FileCode2;
} {
  switch (node.type) {
    case 'package':
      return {
        badge: node.data.group_kind === 'python_package' ? 'PKG' : 'DIR',
        cardClass: 'border-violet-500/50 bg-violet-950/35',
        typeTagClass: 'bg-violet-500/20 text-violet-200 border-violet-500/40',
        Icon: Package,
      };
    case 'file':
      return {
        badge: 'FILE',
        cardClass: 'border-cyan-500/50 bg-surface/95',
        typeTagClass: 'bg-cyan-500/15 text-cyan-200 border-cyan-500/40',
        Icon: FileCode2,
      };
    case 'symbol':
      return {
        badge: node.data.symbol_kind ? node.data.symbol_kind.toUpperCase() : 'SYMBOL',
        cardClass: 'border-emerald-500/45 bg-emerald-950/25',
        typeTagClass: 'bg-emerald-500/15 text-emerald-200 border-emerald-500/40',
        Icon: Braces,
      };
    case 'external_package':
      return {
        badge: 'EXT DEP',
        cardClass: 'border-dashed border-amber-500/50 bg-amber-950/20',
        typeTagClass: 'bg-amber-500/15 text-amber-200 border-amber-500/40',
        Icon: Box,
      };
  }
}

export function ArchitectureNodeCard({ data, selected }: NodeProps<ArchitectureFlowNode>) {
  const node = data.graphNode;
  const { badge, cardClass, typeTagClass, Icon } = getTypeStyle(node);
  const findings = node.data.finding_counts;
  const isIsolated =
    node.type !== 'symbol' && node.data.in_degree === 0 && node.data.out_degree === 0;

  return (
    <div
      className={`relative min-w-[190px] max-w-[250px] rounded-xl border px-3 py-2.5 text-left shadow-md transition-all ${cardClass} ${
        node.data.in_cycle ? 'ring-2 ring-rose-500/75 border-rose-500/80' : ''
      } ${selected ? 'ring-2 ring-cyan-300 shadow-cyan-500/20' : ''} ${
        data.isSearchMatch && !selected ? 'ring-2 ring-amber-300/85' : ''
      }`}
    >
      <Handle
        type="target"
        position={Position.Left}
        isConnectable={false}
        className="!h-2 !w-2 !border-slate-700 !bg-slate-400"
      />

      <div className="flex items-start justify-between gap-2">
        <div className="flex min-w-0 items-center gap-1.5">
          <Icon className="h-3.5 w-3.5 shrink-0 text-ink-muted" aria-hidden="true" />
          <span
            className={`inline-flex shrink-0 items-center rounded border px-1.5 py-0.5 font-mono text-[10px] font-semibold ${typeTagClass}`}
          >
            {badge}
          </span>
        </div>

        <div className="flex shrink-0 items-center gap-1">
          {node.data.in_cycle ? (
            <span
              className="inline-flex items-center gap-0.5 rounded border border-rose-500/55 bg-rose-500/20 px-1.5 py-0.5 text-[10px] font-semibold text-rose-200"
              title="Part of a circular import dependency"
            >
              <AlertTriangle className="h-2.5 w-2.5" aria-hidden="true" />
              <span>CYCLE</span>
            </span>
          ) : null}
          {node.data.is_important ? (
            <span
              className="inline-flex items-center rounded border border-amber-500/40 bg-amber-500/15 p-0.5 text-amber-200"
              title="Important project file or entry manifest"
            >
              <Star className="h-2.5 w-2.5" aria-hidden="true" />
            </span>
          ) : null}
        </div>
      </div>

      <p
        className="mt-1.5 break-all font-mono text-xs font-semibold leading-snug text-ink"
        title={node.data.file_path ?? node.label}
      >
        {node.label}
      </p>

      <div className="mt-1.5 flex flex-wrap items-center gap-x-2 gap-y-1 text-[10px] text-ink-muted">
        {node.data.language ? <span>{node.data.language}</span> : null}
        {node.data.member_count !== null ? <span>{node.data.member_count} files</span> : null}
        {node.data.line_start !== null ? (
          <span className="font-mono">
            L{node.data.line_start}
            {node.data.line_end && node.data.line_end > node.data.line_start
              ? `-${node.data.line_end}`
              : ''}
          </span>
        ) : node.data.line_count !== null ? (
          <span>{node.data.line_count} lines</span>
        ) : null}
        <span className="font-mono">
          in {node.data.in_degree} · out {node.data.out_degree}
        </span>
      </div>

      <div className="mt-1.5 flex flex-wrap items-center gap-1">
        {isIsolated ? (
          <span className="rounded border border-border-subtle bg-canvas/80 px-1.5 py-0.5 text-[10px] text-ink-subtle">
            Isolated (0 edges)
          </span>
        ) : null}
        {findings && findings.total > 0 ? (
          <span
            className={`rounded border px-1.5 py-0.5 font-mono text-[10px] font-medium ${
              findings.critical > 0 || findings.high > 0
                ? 'border-rose-500/50 bg-rose-500/20 text-rose-200'
                : 'border-amber-500/45 bg-amber-500/15 text-amber-200'
            }`}
          >
            {findings.total} finding{findings.total === 1 ? '' : 's'}
          </span>
        ) : null}
      </div>

      <Handle
        type="source"
        position={Position.Right}
        isConnectable={false}
        className="!h-2 !w-2 !border-slate-700 !bg-slate-400"
      />
    </div>
  );
}
