import React from 'react';

interface Props {
  content: string;
}

function renderInline(text: string): React.ReactNode[] {
  const tokens: React.ReactNode[] = [];
  const pattern = /(`[^`]+`|\*\*[^*]+\*\*|\*[^*]+\*|\[([^\]]+)\]\((https?:\/\/[^\s)]+)\))/g;
  let lastIndex = 0;
  let match: RegExpExecArray | null;
  let key = 0;

  while ((match = pattern.exec(text)) !== null) {
    if (match.index > lastIndex) {
      tokens.push(text.slice(lastIndex, match.index));
    }
    const raw = match[0];
    if (raw.startsWith('`') && raw.endsWith('`')) {
      tokens.push(
        <code
          key={key++}
          className="rounded bg-slate-800/90 px-1.5 py-0.5 font-mono text-[11px] text-cyan-300"
        >
          {raw.slice(1, -1)}
        </code>
      );
    } else if (raw.startsWith('**') && raw.endsWith('**')) {
      tokens.push(
        <strong key={key++} className="font-semibold text-white">
          {raw.slice(2, -2)}
        </strong>
      );
    } else if (raw.startsWith('*') && raw.endsWith('*')) {
      tokens.push(
        <em key={key++} className="italic text-slate-200">
          {raw.slice(1, -1)}
        </em>
      );
    } else if (match[2] && match[3]) {
      tokens.push(
        <a
          key={key++}
          href={match[3]}
          target="_blank"
          rel="noopener noreferrer"
          className="text-blue-400 underline underline-offset-2 hover:text-blue-300"
        >
          {match[2]}
        </a>
      );
    }
    lastIndex = pattern.lastIndex;
  }

  if (lastIndex < text.length) {
    tokens.push(text.slice(lastIndex));
  }
  return tokens;
}

/**
 * Hafif, harici bağımlılıksız ve XSS-güvenli (salt React node tabanlı) Markdown önizleyici.
 */
export const MarkdownPreview: React.FC<Props> = ({ content }) => {
  const normalized = content.replace(/\r\n/g, '\n').trim();
  if (!normalized) {
    return (
      <div className="py-8 text-center text-xs text-slate-500">
        Önizlenecek içerik yok. Markdown yazmaya başlayabilirsiniz.
      </div>
    );
  }

  const lines = normalized.split('\n');
  const blocks: React.ReactNode[] = [];
  let i = 0;
  let key = 0;

  while (i < lines.length) {
    const line = lines[i];

    // Fenced code block
    if (line.trim().startsWith('```')) {
      const codeLines: string[] = [];
      i++;
      while (i < lines.length && !lines[i].trim().startsWith('```')) {
        codeLines.push(lines[i]);
        i++;
      }
      if (i < lines.length) i++;
      blocks.push(
        <pre
          key={key++}
          className="overflow-x-auto rounded-lg border border-slate-800 bg-[#070b12] p-3 font-mono text-[11px] leading-relaxed text-slate-200"
        >
          <code>{codeLines.join('\n')}</code>
        </pre>
      );
      continue;
    }

    if (!line.trim()) {
      i++;
      continue;
    }

    // Horizontal rule
    if (/^(\s*[-*_]\s*){3,}$/.test(line)) {
      blocks.push(<hr key={key++} className="my-2 border-slate-800" />);
      i++;
      continue;
    }

    // Headings
    const headingMatch = /^(#{1,3})\s+(.*)$/.exec(line.trim());
    if (headingMatch) {
      const level = headingMatch[1].length;
      const text = headingMatch[2];
      if (level === 1) {
        blocks.push(
          <h1 key={key++} className="text-base font-bold text-white border-b border-slate-800/80 pb-1">
            {renderInline(text)}
          </h1>
        );
      } else if (level === 2) {
        blocks.push(
          <h2 key={key++} className="text-sm font-bold text-blue-300 pt-1">
            {renderInline(text)}
          </h2>
        );
      } else {
        blocks.push(
          <h3 key={key++} className="text-xs font-semibold uppercase tracking-wide text-slate-200 pt-1">
            {renderInline(text)}
          </h3>
        );
      }
      i++;
      continue;
    }

    // Blockquote
    if (line.trim().startsWith('>')) {
      const quoteLines: string[] = [];
      while (i < lines.length && lines[i].trim().startsWith('>')) {
        quoteLines.push(lines[i].trim().replace(/^>\s?/, ''));
        i++;
      }
      blocks.push(
        <blockquote
          key={key++}
          className="border-l-2 border-blue-500/60 bg-blue-500/5 pl-3 py-1.5 text-xs text-slate-300 italic rounded-r"
        >
          {quoteLines.map((ql, idx) => (
            <div key={idx}>{renderInline(ql)}</div>
          ))}
        </blockquote>
      );
      continue;
    }

    // Unordered or checklist items
    if (/^\s*[-*+]\s+/.test(line)) {
      const items: React.ReactNode[] = [];
      let itemIdx = 0;
      while (i < lines.length && /^\s*[-*+]\s+/.test(lines[i])) {
        const rawItem = lines[i].replace(/^\s*[-*+]\s+/, '');
        const taskMatch = /^\[( |x|X)\]\s*(.*)$/.exec(rawItem);
        if (taskMatch) {
          const checked = taskMatch[1].toLowerCase() === 'x';
          items.push(
            <li key={itemIdx++} className="flex items-start gap-2 list-none -ml-4">
              <span
                className={`mt-0.5 inline-flex h-3.5 w-3.5 shrink-0 items-center justify-center rounded border text-[9px] ${
                  checked
                    ? 'border-emerald-500/60 bg-emerald-500/20 text-emerald-300'
                    : 'border-slate-600 bg-slate-900 text-transparent'
                }`}
              >
                ✓
              </span>
              <span className={checked ? 'line-through text-slate-500' : 'text-slate-200'}>
                {renderInline(taskMatch[2])}
              </span>
            </li>
          );
        } else {
          items.push(
            <li key={itemIdx++} className="text-slate-200">
              {renderInline(rawItem)}
            </li>
          );
        }
        i++;
      }
      blocks.push(
        <ul key={key++} className="list-disc pl-5 space-y-1 text-xs leading-relaxed">
          {items}
        </ul>
      );
      continue;
    }

    // Ordered list
    if (/^\s*\d+\.\s+/.test(line)) {
      const items: React.ReactNode[] = [];
      let itemIdx = 0;
      while (i < lines.length && /^\s*\d+\.\s+/.test(lines[i])) {
        const rawItem = lines[i].replace(/^\s*\d+\.\s+/, '');
        items.push(
          <li key={itemIdx++} className="text-slate-200">
            {renderInline(rawItem)}
          </li>
        );
        i++;
      }
      blocks.push(
        <ol key={key++} className="list-decimal pl-5 space-y-1 text-xs leading-relaxed">
          {items}
        </ol>
      );
      continue;
    }

    // Paragraph
    const paraLines: string[] = [];
    while (
      i < lines.length &&
      lines[i].trim() &&
      !lines[i].trim().startsWith('```') &&
      !/^(#{1,3})\s+/.test(lines[i].trim()) &&
      !lines[i].trim().startsWith('>') &&
      !/^\s*[-*+]\s+/.test(lines[i]) &&
      !/^\s*\d+\.\s+/.test(lines[i])
    ) {
      paraLines.push(lines[i]);
      i++;
    }
    blocks.push(
      <p key={key++} className="text-xs leading-relaxed text-slate-200 whitespace-pre-wrap">
        {renderInline(paraLines.join('\n'))}
      </p>
    );
  }

  return <div className="space-y-2.5">{blocks}</div>;
};
