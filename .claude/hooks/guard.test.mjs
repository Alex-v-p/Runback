// Tests for the guard hook: `node --test .claude/hooks/guard.test.mjs`.

import assert from "node:assert/strict";
import { spawnSync } from "node:child_process";
import { mkdtempSync, rmSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { test } from "node:test";
import { fileURLToPath } from "node:url";

const guard = fileURLToPath(new URL("./guard.mjs", import.meta.url));
const BLOCKED = 2;

const runIn = (cwd, tool_name, tool_input) =>
  spawnSync(process.execPath, [guard], {
    input: JSON.stringify({ tool_name, tool_input, cwd }),
    encoding: "utf8",
  });

const run = (tool_name, tool_input) => runIn(process.cwd(), tool_name, tool_input).status;

const decisionOf = (tool_name, tool_input) => {
  const result = runIn(process.cwd(), tool_name, tool_input);
  if (result.status !== 0) return `exit ${result.status}`;
  return result.stdout ? JSON.parse(result.stdout).hookSpecificOutput.permissionDecision : "allow";
};

// A throwaway repo per branch, so the commit rule is checked against the folder the command targets.
const repoOn = (branch) => {
  const dir = mkdtempSync(join(tmpdir(), "guard-"));
  spawnSync("git", ["init", "-q", "-b", branch], { cwd: dir });
  return dir;
};

test("blocks shell access to env files", () => {
  for (const command of [
    "cat .env",
    "less ./.env",
    "grep TOKEN ../other/.env.local",
    "sed -n 1p services/backend/.env.development",
    'python3 -c "open(\'.env\').read()"',
    "cp .env /tmp/x",
  ]) {
    assert.equal(run("Bash", { command }), BLOCKED, command);
  }
});

test("lets Docker Compose take .env as its env file, but not print it", () => {
  for (const command of [
    "docker compose --env-file .env up --build -d",
    "docker compose -p runback-wt-x --env-file=.env -f compose.yaml up -d --wait",
    "docker compose --env-file .env config --quiet",
    "docker compose --env-file .env.example config",
    "./scripts/up-dev",
  ]) {
    assert.equal(run("Bash", { command }), 0, command);
  }
  for (const command of [
    "docker compose --env-file .env config",
    "docker compose config",
    "docker compose --env-file .env up -d && cat .env",
    "docker compose --env-file .env.example --env-file .env config",
  ]) {
    assert.equal(run("Bash", { command }), BLOCKED, command);
  }
});

test("blocks commands that print the environment or a secret variable", () => {
  for (const command of [
    "env",
    "printenv",
    "printenv RUNBACK_SETUP_TOKEN",
    "set | grep TOKEN",
    "echo $RUNBACK_SETUP_TOKEN",
    "echo ${POSTGRES_PASSWORD}",
    "echo $RUNBACK_SESSION_SECRET",
    'node -e "console.log(process.env)"',
    'python3 -c "import os; print(os.environ)"',
    "cat /proc/self/environ",
    "docker inspect runback-api-1",
    "docker compose exec api env",
  ]) {
    assert.equal(run("Bash", { command }), BLOCKED, command);
  }
});

test("blocks reading, editing and searching env files with the file tools", () => {
  assert.equal(run("Read", { file_path: "/repo/.env" }), BLOCKED);
  assert.equal(run("Read", { file_path: "/repo/services/backend/.env.local" }), BLOCKED);
  assert.equal(run("Write", { file_path: "/repo/.env" }), BLOCKED);
  assert.equal(run("Edit", { file_path: "/repo/.env.production" }), BLOCKED);
  assert.equal(run("Grep", { pattern: "TOKEN", path: "/repo/.env" }), BLOCKED);
  assert.equal(run("Grep", { pattern: "TOKEN", glob: ".env*" }), BLOCKED);
  assert.equal(run("Glob", { pattern: "**/.env.local" }), BLOCKED);
});

test("blocks force-adding, which bypasses .gitignore", () => {
  for (const command of ["git add -f secrets.txt", "git add --force config", "git add -Af"]) {
    assert.equal(run("Bash", { command }), BLOCKED, command);
  }
  assert.equal(run("Bash", { command: "git add services/backend/src docs/architecture/overview.md" }), 0);
});

test("allows .env.example and ordinary commands", () => {
  assert.equal(run("Read", { file_path: "/repo/.env.example" }), 0);
  assert.equal(run("Edit", { file_path: "/repo/.env.example" }), 0);
  for (const command of [
    "cat .env.example",
    "npm run check:changed -- --base HEAD~1",
    "git status",
    "grep -n RUNBACK_DATABASE_URL services/backend/src/runback/settings.py",
    "env FOO=1 node script.js",
    "docker build --target development -t runback-backend-check -f services/backend/Dockerfile .",
  ]) {
    assert.equal(run("Bash", { command }), 0, command);
  }
  assert.equal(run("Grep", { pattern: "RUNBACK_SETUP_TOKEN", path: "services" }), 0);
});

test("blocks commits on dev and main, wherever the command points", () => {
  const dev = repoOn("dev");
  const work = repoOn("feature/x");

  try {
    assert.equal(runIn(dev, "Bash", { command: 'git commit -m "x"' }).status, BLOCKED);
    assert.equal(runIn(dev, "Bash", { command: 'git -c user.name=a commit -m "x"' }).status, BLOCKED);
    assert.equal(runIn(work, "Bash", { command: `git -C "${dev}" commit -m "x"` }).status, BLOCKED);
    assert.equal(runIn(work, "Bash", { command: `cd "${dev}" && git commit -m "x"` }).status, BLOCKED);

    // A worktree on a work branch is fine, even when the session sits on dev.
    assert.equal(runIn(dev, "Bash", { command: `cd "${work}" && git commit -m "x"` }).status, 0);
    assert.equal(runIn(dev, "Bash", { command: `git -C "${work}" commit -m "x"` }).status, 0);
    assert.equal(runIn(work, "Bash", { command: 'git commit -m "x"' }).status, 0);
  } finally {
    rmSync(dev, { recursive: true, force: true });
    rmSync(work, { recursive: true, force: true });
  }
});

test("blocks skipping git hooks on commit", () => {
  const work = repoOn("feature/x");

  try {
    for (const command of [
      'git -c core.hooksPath=/dev/null commit -m "x"',
      'git commit --no-verify -m "x"',
      'git commit -n -m "x"',
    ]) {
      assert.equal(runIn(work, "Bash", { command }).status, BLOCKED, command);
    }
  } finally {
    rmSync(work, { recursive: true, force: true });
  }
});

test("blocks pushes to dev and main and force-pushes", () => {
  assert.equal(run("Bash", { command: "git push origin dev" }), BLOCKED);
  assert.equal(run("Bash", { command: "git -C ../wt push origin main" }), BLOCKED);
  assert.equal(run("Bash", { command: "git push origin HEAD:dev" }), BLOCKED);
  assert.equal(run("Bash", { command: "git push origin HEAD:refs/heads/dev" }), BLOCKED);
  assert.equal(run("Bash", { command: "git push origin +feature/x" }), BLOCKED);
  assert.equal(run("Bash", { command: "git push origin :dev" }), BLOCKED);
  assert.equal(run("Bash", { command: ["git", "push", "--for" + "ce", "origin", "feature/x"].join(" ") }), BLOCKED);
  assert.equal(run("Bash", { command: "git push -u origin chore/claude-code-setup" }), 0);
});

test("asks before merging, marking ready or starting a workflow", () => {
  assert.equal(decisionOf("Bash", { command: "gh pr merge 14 --squash" }), "ask");
  assert.equal(decisionOf("Bash", { command: "gh pr ready 14" }), "ask");
  assert.equal(decisionOf("Bash", { command: "gh workflow run ci.yml --ref feature/x" }), "ask");
  assert.equal(decisionOf("Bash", { command: "gh pr create --draft --base dev --fill" }), "allow");
});

test("blocks hand edits to generated files", () => {
  for (const file_path of [
    "/repo/apps/web/package-lock.json",
    "/repo/services/backend/uv.lock",
    "/repo/apps/web/src/app/core/api/generated/api.ts",
    "/repo/services/backend/openapi/runback-v1.json",
  ]) {
    assert.equal(run("Edit", { file_path }), BLOCKED, file_path);
  }
  assert.equal(run("Edit", { file_path: "/repo/apps/web/src/app/core/api/api.service.ts" }), 0);
  assert.equal(run("Edit", { file_path: "/repo/services/backend/scripts/generate_openapi.py" }), 0);
});

test("asks before an agent edits the permission settings with the file tools", () => {
  for (const file_path of ["/repo/.claude/settings.json", "/repo/.claude/settings.local.json", ".claude/settings.json"]) {
    for (const tool of ["Edit", "Write", "MultiEdit"]) {
      assert.equal(decisionOf(tool, { file_path }), "ask", `${tool} ${file_path}`);
    }
  }
  assert.equal(decisionOf("Read", { file_path: "/repo/.claude/settings.json" }), "allow");
  assert.equal(decisionOf("Edit", { file_path: "/repo/.vscode/settings.json" }), "allow");
  assert.equal(decisionOf("Edit", { file_path: "/repo/.claude/settings.json.md" }), "allow");
});

test("asks before a shell command writes the permission settings", () => {
  for (const command of [
    "echo {} > .claude/settings.json",
    "jq '.permissions.ask=[]' x.json >> .claude/settings.local.json",
    "sed -i 's/ask/allow/' .claude/settings.json",
    "cp /tmp/s.json .claude/settings.json",
    'node -e "require(\'fs\').writeFileSync(\'.claude/settings.json\', \'{}\')"',
    "git checkout -- .claude/settings.json",
  ]) {
    assert.equal(decisionOf("Bash", { command }), "ask", command);
  }
  for (const command of [
    "cat .claude/settings.json",
    "git diff .claude/settings.json",
    "git add .claude/settings.json .claude/hooks/guard.mjs",
    "node -e \"JSON.parse(require('fs').readFileSync('.claude/settings.json','utf8'))\"",
  ]) {
    assert.equal(decisionOf("Bash", { command }), "allow", command);
  }
});
