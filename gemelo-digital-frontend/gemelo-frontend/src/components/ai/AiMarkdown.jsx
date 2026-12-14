import React from "react";
import { simpleMarkdownToHtml } from "../../utils/markdown";
import { sanitizeHtml } from "../../utils/sanitize";

/** Texto generado por la IA (Markdown sencillo), escapado y sanitizado. */
export default function AiMarkdown({ text, style, className }) {
  const html = React.useMemo(() => sanitizeHtml(simpleMarkdownToHtml(text || "")), [text]);
  return <div className={className} style={{ fontSize: 13, lineHeight: 1.6, color: "var(--text)", ...style }} dangerouslySetInnerHTML={{ __html: html }} />;
}
