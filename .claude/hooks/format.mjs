// PostToolUse hook: format the file Claude just edited or wrote.
// - Files under apps/web: Prettier, with the web app's own config, when its node_modules exist on
//   the host (the container workflow may mean they don't; then `npm run check:changed` catches it).
// - Python files: Ruff at the version pinned in the owning pyproject.toml, through `uvx`, when uv
//   is installed.
// Never blocks: formatting problems are left for `npm run check:changed`.

import { spawnSync } from "node:child_process";
import { existsSync, readFileSync } from "node:fs";
import { createRequire } from "node:module";
import { dirname, join, relative, resolve } from "node:path";

const input = JSON.parse(readFileSync(0, "utf8"));
const file = input.tool_input?.file_path;
if (!file) process.exit(0);

// In a worktree, `cwd` is the worktree root while CLAUDE_PROJECT_DIR stays at the main checkout.
const projectDir = process.env.CLAUDE_PROJECT_DIR ?? process.cwd();
const workDir = input.cwd ?? projectDir;
const absoluteFile = resolve(workDir, file);

function formatWithPrettier() {
  const webDir = findUp(dirname(absoluteFile), (dir) => existsSync(join(dir, "angular.json")));
  if (!webDir) return;

  // Prefer this checkout's Prettier; fall back to the main checkout's.
  const candidates = [webDir, join(projectDir, relative(workDir, webDir))];
  let prettier;
  for (const dir of candidates) {
    try {
      prettier = createRequire(join(dir, "package.json")).resolve("prettier/bin/prettier.cjs");
      break;
    } catch {}
  }
  if (!prettier) return;

  // --ignore-unknown skips files Prettier can't parse; .prettierignore is honoured from cwd.
  spawnSync(process.execPath, [prettier, "--write", "--ignore-unknown", "--log-level", "silent", absoluteFile], {
    cwd: webDir,
    stdio: "ignore",
    timeout: 20000,
  });
}

function formatWithRuff() {
  const packageDir = findUp(dirname(absoluteFile), (dir) => existsSync(join(dir, "pyproject.toml")));
  if (!packageDir) return;

  const pinned = readFileSync(join(packageDir, "pyproject.toml"), "utf8").match(/["']ruff==([\w.]+)["']/);
  if (!pinned) return;

  spawnSync("uvx", [`ruff@${pinned[1]}`, "format", "--quiet", absoluteFile], {
    cwd: packageDir,
    stdio: "ignore",
    timeout: 30000,
  });
}

function findUp(startDir, matches) {
  let dir = startDir;
  while (dir.startsWith(workDir)) {
    if (matches(dir)) return dir;
    const parent = dirname(dir);
    if (parent === dir) break;
    dir = parent;
  }
  return null;
}

if (absoluteFile.endsWith(".py")) formatWithRuff();
else formatWithPrettier();
