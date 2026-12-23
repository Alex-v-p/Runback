// PreToolUse hook: block the few actions the repo rules forbid outright.
// Exit code 2 blocks the tool call and shows stderr to Claude.
// Tests: `node --test .claude/hooks/guard.test.mjs`.

import { execSync } from "node:child_process";
import { readFileSync } from "node:fs";
import { resolve } from "node:path";

const input = JSON.parse(readFileSync(0, "utf8"));

const block = (reason) => {
  process.stderr.write(reason);
  process.exit(2);
};

// Ask the developer even when the run uses a bypass/auto permission mode.
const ask = (reason) => {
  process.stdout.write(
    JSON.stringify({
      hookSpecificOutput: {
        hookEventName: "PreToolUse",
        permissionDecision: "ask",
        permissionDecisionReason: reason,
      },
    }),
  );
  process.exit(0);
};

const isShell = input.tool_name === "Bash" || input.tool_name === "PowerShell";
const command = isShell ? (input.tool_input?.command ?? "") : "";

// ─── Secrets ──────────────────────────────────────────────────────────────────────────────────
// `.env` holds the real database, session and AI endpoint credentials. Claude never reads, searches,
// prints or edits it; `.env.example` (synthetic placeholders) is fair game.

const ENV_FILE = /(^|[\s"'`=:(<>|;&/\\])\.env(?!\.example\b)(\.[\w-]+)?(?![\w-])/;
const isEnvFile = (path) =>
  /^\.env(\..+)?$/.test(path.split(/[\\/]/).pop() ?? "") && !/\.env(\.[\w-]+)?\.example$/.test(path);
const SECRET_REASON =
  "Env files and environment values hold secrets (database, session and AI endpoint credentials): never read, search, print or edit them. Ask the developer instead; use .env.example for variable names.";

// Handing `.env` to Docker Compose is how the stack starts; it doesn't show Claude the values.
const ENV_FILE_FLAG = /--env-file(?:\s+|=)["']?[^\s"';&|]*\.env["']?(?=[\s;&|]|$)/g;

// Commands that print the environment, a secret variable, or Compose's resolved configuration.
const ENV_DUMP = [
  /(^|[;&|(]\s*)(printenv|env|set|export\s+-p|declare\s+-x)\s*($|[|;&>)])/,
  /\bprintenv\b/,
  /\b(Get-ChildItem|gci|dir|ls|Get-Item)\s+env:/i,
  /\$env:\w*(KEY|SECRET|TOKEN|PASS)/i,
  /\$\{?\w*(API_KEY|SECRET|TOKEN|PASSWORD|SIGNING_KEY|ACCESS_KEY)\w*\}?/,
  /\b(console\.log|JSON\.stringify|print)\s*\(\s*(process\.env|os\.environ)\s*\)/,
  /\/proc\/(self|\d+)\/environ/,
  /\bdocker\s+(container\s+)?inspect\b/,
  /\bdocker\s+(compose\s+)?exec\b[^;&|]*\s(env|printenv)\b/,
];

// `docker compose config` prints every interpolated secret unless it is only validating, or every
// env file it is given is the synthetic `.env.example` (without --env-file, Compose reads `.env`).
const COMPOSE_CONFIG_DUMP = (cmd) => {
  if (!/\bdocker[\s-]compose\b[^;&|]*\sconfig\b/.test(cmd)) return false;
  if (/\sconfig\b[^;&|]*\s(--quiet|-q)\b/.test(cmd)) return false;

  const envFiles = [...cmd.matchAll(/--env-file(?:\s+|=)["']?([^\s"';&|]+)/g)].map((match) => match[1]);
  const onlyExample = envFiles.length > 0 && envFiles.every((file) => /\.env\.example$/.test(file));
  return !onlyExample;
};

if (isShell) {
  const withoutEnvFileFlags = command.replace(ENV_FILE_FLAG, "--env-file <env>");
  if (ENV_FILE.test(withoutEnvFileFlags) || ENV_DUMP.some((re) => re.test(command))) block(SECRET_REASON);
  if (COMPOSE_CONFIG_DUMP(command))
    block(`${SECRET_REASON} Validate with \`docker compose ... config --quiet\`, or use --env-file .env.example.`);

  // A forced add bypasses .gitignore, the one thing keeping env files out of commits.
  if (/\bgit\s+add\b[^;&|]*\s(-f|--force|-[a-zA-Z]*f[a-zA-Z]*)(\s|$)/.test(command))
    block("git add --force bypasses .gitignore (env files); stage tracked paths by name instead.");
}

if (["Read", "Edit", "Write", "MultiEdit", "NotebookEdit"].includes(input.tool_name)) {
  if (isEnvFile(input.tool_input?.file_path ?? input.tool_input?.notebook_path ?? "")) block(SECRET_REASON);
}

if (input.tool_name === "Grep" || input.tool_name === "Glob") {
  const { path = "", glob = "", pattern = "" } = input.tool_input ?? {};
  const targets = input.tool_name === "Glob" ? [path, pattern] : [path, glob];
  if (targets.some((target) => isEnvFile(target) || ENV_FILE.test(target))) block(SECRET_REASON);
}

// ─── Git ──────────────────────────────────────────────────────────────────────────────────────

// `git` with any global options (`-c key=value`, `-C <dir>`, `--no-pager`) before the subcommand.
const GIT = String.raw`\bgit(?:\s+(?:-c\s+\S+|-C\s+(?:"[^"]*"|'[^']*'|\S+)|--?[\w-]+(?:=\S+)?))*\s+`;
const unquote = (value) => value.replace(/^["']|["']$/g, "");

/**
 * The folder a commit runs in: `git -C <dir>`, else a leading `cd <dir>` / `Set-Location <dir>`
 * (how agents work in a worktree while the session stays in the main checkout), else the session's.
 */
function commitDir(cmd, cwd) {
  const gitC = cmd.match(/\bgit\s+(?:-c\s+\S+\s+)*-C\s+("[^"]*"|'[^']*'|\S+)/);
  const cd = cmd.match(/(?:^|[;&|]\s*)(?:cd|Set-Location|sl|pushd)\s+(?:-Path\s+)?("[^"]*"|'[^']*'|[^\s;&|]+)/i);
  const dir = unquote((gitC ?? cd)?.[1] ?? "");
  return dir ? resolve(cwd ?? ".", dir) : cwd;
}

if (isShell) {
  if (new RegExp(`${GIT}commit\\b`).test(command)) {
    let branch = "";
    try {
      branch = execSync("git branch --show-current", {
        cwd: commitDir(command, input.cwd),
        encoding: "utf8",
      }).trim();
    } catch {}

    if (branch === "main" || branch === "dev")
      block(`Never commit directly to ${branch}. Create a work branch first (conventional-branch skill).`);

    // Skipping git's own hooks is skipping a check, not fixing it.
    if (/\bcore\.hooksPath\b|\s--no-verify\b|\scommit\b[^;&|]*\s-n(\s|$)/.test(command))
      block("Don't bypass git hooks on commit; fix what they flag instead.");
  }

  if (new RegExp(`${GIT}push\\b`).test(command)) {
    // `+<refspec>` is a force-push too.
    if (/\s(-f|--force)(\s|$)|--force-with-lease|--force-if-includes|\s\+\S/.test(command))
      block("Force-pushing is not allowed in this repo.");
    if (new RegExp(`${GIT}push\\b.*\\s(\\S*:)?(refs/heads/)?(main|dev)(\\s|$)`).test(command))
      block("main and dev only change through a PR.");
  }

  if (/\bgh\s+pr\s+merge\b/.test(command)) ask("Merging a PR is the developer's call.");
  if (/\bgh\s+pr\s+ready\b/.test(command)) ask("Only the developer marks a PR ready for review.");
  if (/\bgh\s+workflow\s+run\b/.test(command)) ask("This starts a GitHub workflow.");
}

// ─── Generated files ──────────────────────────────────────────────────────────────────────────
// This guard only sees Edit/Write tool calls, so `npm install` / `uv lock` in a container can still
// rewrite a lockfile.

if (["Edit", "Write", "MultiEdit"].includes(input.tool_name)) {
  const file = (input.tool_input?.file_path ?? "").replace(/\\/g, "/");
  const generated = [
    [/(^|\/)apps\/web\/package-lock\.json$/, "Change dependencies with npm in the web container instead."],
    [/(^|\/)uv\.lock$/, "Change dependencies with uv in the backend container instead."],
    [
      /(^|\/)apps\/web\/src\/app\/core\/api\/generated\//,
      "Run `npm run api:generate` in the web container instead.",
    ],
    [
      /(^|\/)services\/backend\/openapi\/[\w-]+\.json$/,
      "Run services/backend/scripts/generate_openapi.py in the backend container instead.",
    ],
  ];
  const hit = generated.find(([pattern]) => pattern.test(file));
  if (hit) block(`${file} is generated; don't edit it by hand. ${hit[1]}`);
}

// ─── Permission settings ──────────────────────────────────────────────────────────────────────
// Permission settings are the developer's: an agent never changes them on its own (CLAUDE.md,
// "Unattended runs"). Ask instead of blocking, so the developer can still approve a change they asked for.

const SETTINGS_REASON =
  "Permission settings (.claude/settings.json, .claude/settings.local.json) are the developer's call: agents don't edit them. Approve only if you asked for this change.";
const isSettingsFile = (path) => /(^|[\\/])\.claude[\\/]+settings(\.local)?\.json$/i.test(path.trim());
const SETTINGS_IN_CMD = /\.claude[\\/]+settings(\.local)?\.json|\bsettings\.local\.json/i;

// Shell ways to write, replace or delete a file. Reading (cat, git diff/add/show) is fine.
const SHELL_WRITE = [
  />{1,2}\s*["']?[^\s"'|;&]*settings(\.local)?\.json/i,
  /\b(Set-Content|Add-Content|Out-File|Clear-Content|New-Item|Remove-Item|Copy-Item|Move-Item|Rename-Item)\b/i,
  /(^|[\s;&|(])(tee|cp|mv|rm|del|erase|copy|move|ren|truncate)\s/i,
  /\b(sed|perl)\b[^;&|]*\s-i/,
  /\b(writeFile|writeFileSync|appendFile|appendFileSync|WriteAllText|WriteAllLines|rmSync|unlinkSync|renameSync|copyFileSync)\b/,
  /\bgit\b[^;&|]*\s(checkout|restore|reset|stash|apply|mv|rm)\b/,
];

if (["Edit", "Write", "MultiEdit"].includes(input.tool_name)) {
  if (isSettingsFile(input.tool_input?.file_path ?? "")) ask(SETTINGS_REASON);
}

if (isShell && SETTINGS_IN_CMD.test(command) && SHELL_WRITE.some((re) => re.test(command))) ask(SETTINGS_REASON);
