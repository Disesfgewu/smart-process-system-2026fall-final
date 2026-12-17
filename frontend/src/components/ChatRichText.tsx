import { Fragment, ReactNode } from "react";

// Minimal Markdown renderer for assistant replies: paragraphs, headings,
// nested bullet / numbered lists, pipe tables, **bold** and `code`. It builds
// React elements only (no innerHTML), so model output can never inject markup.

type ListItem = { level: number; marker: string | null; text: string };
type Block =
  | { kind: "p"; lines: string[] }
  | { kind: "h"; text: string }
  | { kind: "list"; items: ListItem[] }
  | { kind: "table"; head: string[]; rows: string[][] };

const HEADING_RE = /^#{1,6}\s+(.*)$/;
const BULLET_RE = /^(\s*)[-*•]\s+(.*)$/;
const ORDERED_RE = /^(\s*)(\d+)[.)]\s+(.*)$/;
const INLINE_RE = /(\*\*[^*]+\*\*|`[^`]+`)/g;
const TABLE_ROW_RE = /^\s*\|.*\|\s*$/;
const TABLE_SEP_RE = /^\s*\|?\s*:?-{3,}:?\s*(\|\s*:?-{3,}:?\s*)*\|?\s*$/;
const RULE_RE = /^\s*([-*_])(\s*\1){2,}\s*$/;

function splitRow(line: string): string[] {
  return line.trim().replace(/^\|/, "").replace(/\|$/, "").split("|").map((c) => c.trim());
}

function parseBlocks(source: string): Block[] {
  const blocks: Block[] = [];
  const last = () => blocks[blocks.length - 1];
  const lines = source.replace(/\r\n/g, "\n").split("\n");
  for (let i = 0; i < lines.length; i++) {
    const line = lines[i].replace(/\s+$/, "");
    if (!line.trim() || RULE_RE.test(line)) {
      blocks.push({ kind: "p", lines: [] });
      continue;
    }
    if (TABLE_ROW_RE.test(line) && i + 1 < lines.length && TABLE_SEP_RE.test(lines[i + 1])) {
      const head = splitRow(line);
      const rows: string[][] = [];
      i += 2;
      while (i < lines.length && TABLE_ROW_RE.test(lines[i])) {
        const cells = splitRow(lines[i]);
        rows.push(head.map((_, ci) => cells[ci] ?? ""));
        i++;
      }
      i--;
      blocks.push({ kind: "table", head, rows });
      continue;
    }
    const heading = HEADING_RE.exec(line);
    const bullet = BULLET_RE.exec(line);
    const ordered = bullet ? null : ORDERED_RE.exec(line);
    if (heading) {
      blocks.push({ kind: "h", text: heading[1] });
    } else if (bullet || ordered) {
      const m = (bullet ?? ordered) as RegExpExecArray;
      const level = Math.min(3, Math.floor(m[1].length / 2));
      const item = bullet
        ? { level, marker: null, text: m[2] }
        : { level, marker: `${m[2]}.`, text: m[3] };
      const prev = last();
      if (prev && prev.kind === "list") {
        prev.items.push(item);
      } else {
        blocks.push({ kind: "list", items: [item] });
      }
    } else {
      const prev = last();
      if (prev && prev.kind === "p") {
        prev.lines.push(line.trim());
      } else {
        blocks.push({ kind: "p", lines: [line.trim()] });
      }
    }
  }
  return blocks.filter((b) => b.kind !== "p" || b.lines.length > 0);
}

function renderInline(text: string): ReactNode[] {
  return text.split(INLINE_RE).map((part, i) => {
    if (part.startsWith("**") && part.endsWith("**") && part.length > 4) {
      return <strong key={i}>{part.slice(2, -2)}</strong>;
    }
    if (part.startsWith("`") && part.endsWith("`") && part.length > 2) {
      return (
        <span key={i} className="md-code">
          {part.slice(1, -1)}
        </span>
      );
    }
    return <Fragment key={i}>{part}</Fragment>;
  });
}

export function ChatRichText({ text }: { text: string }) {
  const blocks = parseBlocks(text);
  return (
    <div className="msg-asst-text md-body">
      {blocks.map((block, bi) => {
        if (block.kind === "h") {
          return (
            <p key={bi} className="md-heading">
              {renderInline(block.text)}
            </p>
          );
        }
        if (block.kind === "table") {
          return (
            <div key={bi} className="md-table-wrap">
              <table className="md-table">
                <thead>
                  <tr>
                    {block.head.map((cell, ci) => (
                      <th key={ci}>{renderInline(cell)}</th>
                    ))}
                  </tr>
                </thead>
                <tbody>
                  {block.rows.map((row, ri) => (
                    <tr key={ri}>
                      {row.map((cell, ci) => (
                        <td key={ci}>{renderInline(cell)}</td>
                      ))}
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          );
        }
        if (block.kind === "list") {
          return (
            <ul key={bi} className="md-list">
              {block.items.map((item, ii) => (
                <li key={ii} className={`md-li md-li-l${item.level}${item.marker ? " md-li-num" : ""}`}>
                  {item.marker ? <span className="md-num">{item.marker}</span> : null}
                  {renderInline(item.text)}
                </li>
              ))}
            </ul>
          );
        }
        return (
          <p key={bi} className="md-p">
            {block.lines.map((ln, li) => (
              <Fragment key={li}>
                {li > 0 ? <br /> : null}
                {renderInline(ln)}
              </Fragment>
            ))}
          </p>
        );
      })}
    </div>
  );
}
