// A small Markdown subset for answers: paragraphs, bullet and numbered
// lists, **bold**, *italic*, and citation markers ([2], [1][3], [1, 3])
// turned into buttons. It builds React elements only (no HTML injection).

const LIST_ITEM = /^(\s*)([*\-•]|\d+[.)])\s+(.*)$/;
const HEADING = /^\s*#{1,6}\s+(.*)$/;
const INLINE = /(\*\*[^*\n]+\*\*|\*[^*\s][^*\n]*\*|(?:\[\d+(?:\s*,\s*\d+)*\])+)/g;
const CITATION_GROUP = /\[(\d+(?:\s*,\s*\d+)*)\]/g;

/**
 * Hides markup that is still being typed while an answer streams in: a
 * half-written citation ("[1"), a bare list marker, and an unclosed **bold**
 * (closed so the bold text shows as bold straight away).
 */
export function tidyPartial(text) {
  let t = text.replace(/\[[\d,\s]*$/, '');
  t = t.replace(/(^|\n)\s*([*\-•]|\d+[.)])?\s*$/, '$1');
  if ((t.match(/\*\*/g) || []).length % 2 === 1) {
    t = /\*\*$/.test(t) ? t.slice(0, -2) : `${t}**`;
  }
  return t;
}

function Citation({ n, onCite }) {
  return (
    <button
      type="button"
      onClick={() => onCite?.(n)}
      className="focus-ring mx-0.5 inline-block rounded bg-amber-500/15 px-1.5 py-[3px] align-[0.1em] font-mono text-[10.5px] font-medium leading-none text-amber-800 transition hover:bg-amber-500/30 dark:text-amber-300"
      aria-label={`Show source ${n}`}
    >
      {n}
    </button>
  );
}

function renderInline(text, known, onCite, keyPrefix) {
  const out = [];
  let last = 0;
  let i = 0;
  for (const match of text.matchAll(INLINE)) {
    if (match.index > last) out.push(text.slice(last, match.index));
    const token = match[0];
    const key = `${keyPrefix}-${i++}`;
    if (token.startsWith('**')) {
      out.push(
        <strong key={key} className="font-semibold text-zinc-900 dark:text-white">
          {renderInline(token.slice(2, -2), known, onCite, key)}
        </strong>
      );
    } else if (token.startsWith('*')) {
      out.push(<em key={key}>{renderInline(token.slice(1, -1), known, onCite, key)}</em>);
    } else {
      // One or more [n] groups. Numbers that are not passages (e.g. a case
      // citation like "[2025]") stay plain text.
      const parts = [];
      for (const group of token.matchAll(CITATION_GROUP)) {
        const nums = group[1].split(/\s*,\s*/).map(Number);
        if (nums.every((n) => known.has(n))) {
          nums.forEach((n, j) => parts.push(<Citation key={`${key}-${group.index}-${j}`} n={n} onCite={onCite} />));
        } else {
          parts.push(group[0]);
        }
      }
      out.push(<span key={key}>{parts}</span>);
    }
    last = match.index + token.length;
  }
  if (last < text.length) out.push(text.slice(last));
  return out;
}

/** Splits text into paragraph and list blocks. */
export function toBlocks(text) {
  const blocks = [];
  for (const line of text.split('\n')) {
    const item = LIST_ITEM.exec(line);
    const prev = blocks[blocks.length - 1];
    if (item) {
      const ordered = /\d/.test(item[2]);
      const level = item[1].replace(/\t/g, '  ').length >= 2 ? 1 : 0;
      if (prev?.type === 'list' && prev.ordered === ordered) prev.items.push({ text: item[3], level });
      else blocks.push({ type: 'list', ordered, items: [{ text: item[3], level }] });
    } else if (!line.trim()) {
      if (prev && prev.type === 'p') prev.closed = true;
      if (prev && prev.type === 'list') prev.closed = true;
    } else {
      const heading = HEADING.exec(line);
      const content = heading ? `**${heading[1]}**` : line;
      if (prev?.type === 'p' && !prev.closed) prev.lines.push(content);
      else if (prev?.type === 'list' && !prev.closed && /^\s{2,}\S/.test(line)) {
        prev.items[prev.items.length - 1].text += ` ${line.trim()}`; // continuation of an item
      } else blocks.push({ type: 'p', lines: [content] });
    }
  }
  return blocks;
}

/**
 * `tail` (e.g. a streaming caret) is rendered inline at the very end of the
 * text, inside the last paragraph or list item.
 */
function RichText({ text, citations = [], onCite, tail = null }) {
  const known = new Set(citations.map((c) => c.index));
  const blocks = toBlocks(text);
  if (!blocks.length) return tail;
  return blocks.map((block, b) => {
    const isLast = b === blocks.length - 1;
    if (block.type === 'list') {
      const Tag = block.ordered ? 'ol' : 'ul';
      return (
        <Tag
          key={b}
          className={`my-2 space-y-1.5 pl-5 ${block.ordered ? 'list-decimal' : 'list-disc'} marker:text-zinc-400 dark:marker:text-zinc-500`}
        >
          {block.items.map((item, i) => (
            <li key={i} className={item.level ? 'ml-5' : undefined}>
              {renderInline(item.text, known, onCite, `${b}-${i}`)}
              {isLast && i === block.items.length - 1 && tail}
            </li>
          ))}
        </Tag>
      );
    }
    return (
      <p key={b} className="my-2 first:mt-0 last:mb-0">
        {block.lines.map((line, i) => (
          <span key={i}>
            {i > 0 && <br />}
            {renderInline(line, known, onCite, `${b}-${i}`)}
          </span>
        ))}
        {isLast && tail}
      </p>
    );
  });
}

export default RichText;
