// PreToolUse hook for the drift-checker agent: it may only edit Markdown files.

import { readFileSync } from "node:fs";

const input = JSON.parse(readFileSync(0, "utf8"));
const file = (input.tool_input?.file_path ?? input.tool_input?.notebook_path ?? "").replace(/\\/g, "/");

if (!file.toLowerCase().endsWith(".md")) {
  process.stderr.write(`drift-checker may only edit Markdown files. Report the change to ${file} instead.`);
  process.exit(2);
}
