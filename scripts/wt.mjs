// Worktree helper for parallel work: one command gives a ready worktree with its own Docker
// Compose stack (own ports, own Postgres and derived-file volumes), one command removes it again.
// Node 22, no dependencies, Linux/macOS shell. Never prints the contents of .env and never pushes.
import { spawnSync } from 'node:child_process'
import {
  copyFileSync,
  existsSync,
  mkdirSync,
  readFileSync,
  rmSync,
  statSync,
  writeFileSync,
} from 'node:fs'
import { tmpdir } from 'node:os'
import net from 'node:net'
import { dirname, join } from 'node:path'

const HELP = `Usage:
  npm run wt:new -- <name> [--branch <type/name>] [--base <ref>] [--copy-env] [--up]
  npm run wt:up -- <name>
  npm run wt:down -- <name>
  npm run wt:rm -- <name> [--delete-branch] [--into <ref>] [--force]
  npm run wt:list

new     Fetches origin, creates .claude/worktrees/<name> on a new branch (default chore/<name>,
        from origin/dev), creates its .env from .env.example (synthetic placeholder values;
        --copy-env copies the main checkout's real .env instead), picks a free port slot and
        writes the gitignored compose.worktree.yaml and .worktree.json. --up also starts it.
up      Starts that worktree's stack in the background (build, wait until healthy).
down    Stops that worktree's stack and keeps its volumes (the database).
rm      Deletes that worktree's stack and volumes, then the worktree. Refuses a dirty worktree
        unless --force. --delete-branch deletes the branch only when it is merged into --into
        (default origin/dev); otherwise it is kept and the script says so.
list    Shows the worktrees with port slot, ports and whether their stack is running.`

const WORKTREES_DIR = join('.claude', 'worktrees')
const STATE_FILE = '.worktree.json'
const OVERRIDE_FILE = 'compose.worktree.yaml'
const ENV_FILE = '.env'
const ENV_EXAMPLE_FILE = '.env.example'
const SLOT_COUNT = 20
const NAME_PATTERN = /^[a-z0-9][a-z0-9-]{0,30}$/

// The same file order as scripts/up-dev, plus the per-worktree port override.
const COMPOSE_FILES = ['compose.yaml', 'compose.dev.yaml', OVERRIDE_FILE]
const REAL_LIBRARY_FILE = 'compose.real.yaml'

function run(command, args, options = {}) {
  const result = spawnSync(command, args, { encoding: 'utf8', ...options })

  return {
    ok: result.status === 0,
    out: (result.stdout ?? '').trimEnd(),
    err: (result.stderr ?? '').trim(),
  }
}

function git(args, cwd) {
  return run('git', cwd ? ['-C', cwd, ...args] : args)
}

function fail(message) {
  console.error(`wt: ${message}`)
  process.exit(1)
}

function warn(message) {
  console.warn(`wt: warning: ${message}`)
}

function parseArguments(argv) {
  const options = { _: [] }
  const valueFlags = ['branch', 'base', 'into']

  for (let index = 0; index < argv.length; index++) {
    const argument = argv[index]

    if (!argument.startsWith('--')) {
      options._.push(argument)
      continue
    }

    const [key, inlineValue] = argument.slice(2).split('=', 2)

    if (valueFlags.includes(key)) {
      options[key] = inlineValue ?? argv[++index]
      if (!options[key]) fail(`--${key} needs a value.`)
    } else {
      options[key] = true
    }
  }

  return options
}

/** The main checkout, also when this script runs from inside a worktree. */
function findMainRoot() {
  const result = git(['rev-parse', '--path-format=absolute', '--git-common-dir'])

  if (!result.ok) fail('not inside a git repository.')

  return dirname(result.out)
}

function requireName(options) {
  const name = options._[0]

  if (!name) fail(`give the worktree name.\n\n${HELP}`)
  if (!NAME_PATTERN.test(name)) {
    fail(`invalid name "${name}": use lowercase letters, digits and dashes (max 31 characters).`)
  }

  return name
}

function readState(worktreePath) {
  try {
    return JSON.parse(readFileSync(join(worktreePath, STATE_FILE), 'utf8'))
  } catch {
    return null
  }
}

function isDockerAvailable() {
  return run('docker', ['info', '--format', '{{.ServerVersion}}']).ok
}

/** Whether .env (from --copy-env) names a folder with real recordings, like in scripts/up. */
function usesRealRecordings(worktreePath) {
  const envFile = join(worktreePath, ENV_FILE)

  return existsSync(envFile) && /^\s*RUNBACK_SOURCES_PATH=./m.test(readFileSync(envFile, 'utf8'))
}

/** `docker compose` arguments for one worktree's stack; always run with the worktree as cwd. */
function composeArguments(worktreePath, project, extra) {
  const files = usesRealRecordings(worktreePath) ? [...COMPOSE_FILES, REAL_LIBRARY_FILE] : COMPOSE_FILES
  const fileFlags = files.flatMap((file) => ['-f', file])

  return ['compose', '-p', project, '--env-file', ENV_FILE, ...fileFlags, ...extra]
}

function runCompose(worktreePath, project, extra) {
  return spawnSync('docker', composeArguments(worktreePath, project, extra), {
    cwd: worktreePath,
    stdio: 'inherit',
  })
}

/** All worktrees git knows about, with the state file when `wt new` made them. */
function listWorktrees(mainRoot) {
  const result = git(['worktree', 'list', '--porcelain'], mainRoot)
  const entries = []

  for (const block of result.out.split(/\n\n+/)) {
    const lines = block.split('\n')
    const pathLine = lines.find((line) => line.startsWith('worktree '))
    const branchLine = lines.find((line) => line.startsWith('branch '))

    if (!pathLine) continue

    const path = pathLine.slice('worktree '.length)

    entries.push({
      path,
      branch: branchLine ? branchLine.slice('branch refs/heads/'.length) : '(detached)',
      state: readState(path),
    })
  }

  return entries
}

function runningComposeProjects() {
  const result = run('docker', ['compose', 'ls', '--format', 'json'])
  const running = new Set()

  if (!result.ok || !result.out) return running

  try {
    for (const project of JSON.parse(result.out)) {
      if (String(project.Status).startsWith('running')) running.add(project.Name)
    }
  } catch {
    // An unreadable list only means "not running" in the overview.
  }

  return running
}

function canListen(port, host) {
  return new Promise((resolve) => {
    const server = net.createServer()

    // Hosts without IPv4 or the address count as free for that address.
    server.once('error', (error) => {
      resolve(error.code === 'EAFNOSUPPORT' || error.code === 'EADDRNOTAVAIL')
    })
    server.listen({ port, host, exclusive: true }, () => server.close(() => resolve(true)))
  })
}

function portsForSlot(slot) {
  // Away from t-volv (42xx/80xx) and Filamentry (46xx/86xx), so the stacks can run side by side.
  return { web: 5200 + slot * 10, api: 9200 + slot * 10 }
}

const SLOTS_DIR = join(WORKTREES_DIR, '.slots')
const STALE_CLAIM_MS = 10 * 60 * 1000

/**
 * Slot claims are directories created atomically (mkdir fails with EEXIST), so two parallel
 * `wt new` calls can never pick the same slot even though the worktree takes a while to create.
 */
function tryClaimSlot(mainRoot, slot, name) {
  const slotsRoot = join(mainRoot, SLOTS_DIR)
  const claim = join(slotsRoot, String(slot))

  mkdirSync(slotsRoot, { recursive: true })

  try {
    mkdirSync(claim)
  } catch (error) {
    if (error.code !== 'EEXIST') throw error
    if (!isStaleClaim(mainRoot, claim)) return false

    // A crashed `wt new` left this claim behind: take it over.
    rmSync(claim, { recursive: true, force: true })
    mkdirSync(claim)
  }

  writeFileSync(join(claim, 'owner'), name)
  return true
}

function isStaleClaim(mainRoot, claim) {
  let owner = ''

  try {
    owner = readFileSync(join(claim, 'owner'), 'utf8')
  } catch {
    // No owner file yet: the claim is brand new or half written; the age check decides.
  }

  const ownerExists = owner && existsSync(join(mainRoot, WORKTREES_DIR, owner))

  return !ownerExists && Date.now() - statSync(claim).mtimeMs > STALE_CLAIM_MS
}

function releaseSlot(mainRoot, slot) {
  if (slot) rmSync(join(mainRoot, SLOTS_DIR, String(slot)), { recursive: true, force: true })
}

/** The first slot that is claimed atomically, free on this machine and unused by a worktree. */
async function claimSlot(mainRoot, name) {
  const usedSlots = new Set(
    listWorktrees(mainRoot)
      .map((worktree) => worktree.state?.slot)
      .filter(Boolean),
  )

  for (let slot = 1; slot <= SLOT_COUNT; slot++) {
    if (usedSlots.has(slot)) continue

    let allFree = true

    for (const port of Object.values(portsForSlot(slot))) {
      const free = (await canListen(port, '127.0.0.1')) && (await canListen(port, '0.0.0.0'))
      if (!free) allFree = false
    }

    if (allFree && tryClaimSlot(mainRoot, slot, name)) return slot
  }

  return fail(`no free port slot (1-${SLOT_COUNT}); remove a worktree with wt:rm first.`)
}

/**
 * A host name per stack, because browsers share cookies between the ports of one host: signing in
 * on one stack would sign you out of another. Browsers resolve *.localhost to this computer.
 */
function webUrl(state) {
  return `http://${state.name}.localhost:${state.ports.web}`
}

/** `!override` replaces the published ports of the base files instead of adding to them. */
function renderComposeOverride(ports) {
  return `# Written by scripts/wt.mjs: this worktree's own published ports (gitignored).
services:
  web:
    ports: !override
      - '127.0.0.1:${ports.web}:8080'
  api:
    ports: !override
      - '127.0.0.1:${ports.api}:8000'
`
}

/**
 * Creates the worktree's .env. Default: the placeholder .env.example (synthetic values, enough
 * for a stack with its own database). --copy-env: the main checkout's real .env. Never printed.
 */
function createEnvFile(mainRoot, worktreePath, copyRealEnv) {
  const target = join(worktreePath, ENV_FILE)
  const realEnv = join(mainRoot, ENV_FILE)
  const example = join(worktreePath, ENV_EXAMPLE_FILE)

  if (copyRealEnv) {
    if (!existsSync(realEnv)) {
      warn(`--copy-env: no ${ENV_FILE} in the main checkout; no ${ENV_FILE} created.`)
      return 'none'
    }

    copyFileSync(realEnv, target)
    return `copied from the main checkout's ${ENV_FILE}`
  }

  if (!existsSync(example)) {
    warn(`no ${ENV_EXAMPLE_FILE} in the worktree; no ${ENV_FILE} created.`)
    return 'none'
  }

  copyFileSync(example, target)
  return `created from ${ENV_EXAMPLE_FILE} (placeholder values)`
}

function printSummary(state, worktreePath, envSource, started) {
  const hint = started ? '' : `  (not started: npm run wt:up -- ${state.name})`

  console.log(`
Worktree ready
  path:     ${worktreePath}
  branch:   ${state.branch} (from ${state.base}, ${state.baseSha})
  env:      ${ENV_FILE} ${envSource}
  compose:  ${state.project} (own database and volumes)
  web:      ${webUrl(state)}${hint}
  api:      http://127.0.0.1:${state.ports.api}
  remove:   npm run wt:rm -- ${state.name} [--delete-branch]`)
}

async function createWorktree(options) {
  const name = requireName(options)
  const base = options.base || 'origin/dev'
  const branch = options.branch || `chore/${name}`
  const mainRoot = findMainRoot()
  const worktreePath = join(mainRoot, WORKTREES_DIR, name)

  if (!/^[a-z]+\/[a-z0-9][a-z0-9._-]*$/.test(branch)) {
    fail(`invalid branch "${branch}": use <type>/<name>, for example feature/${name}.`)
  }
  if (existsSync(worktreePath)) fail(`${worktreePath} already exists.`)

  // A stale base is a common cause of surprising diffs, so say so but carry on.
  if (!git(['fetch', 'origin'], mainRoot).ok) {
    warn(`git fetch origin failed; using the local ${base}, which may be stale.`)
  }
  if (!git(['rev-parse', '--verify', '--quiet', `${base}^{commit}`], mainRoot).ok) {
    fail(`base ${base} does not exist.`)
  }
  if (git(['rev-parse', '--verify', '--quiet', `refs/heads/${branch}`], mainRoot).ok) {
    fail(`branch ${branch} already exists; pick another with --branch.`)
  }

  const slot = await claimSlot(mainRoot, name)
  const ports = portsForSlot(slot)

  // Give the claim back when anything below fails (fail() exits the process).
  let finished = false
  process.on('exit', () => {
    if (!finished) releaseSlot(mainRoot, slot)
  })

  const added = git(['worktree', 'add', '-b', branch, worktreePath, base], mainRoot)
  if (!added.ok) fail(`git worktree add failed: ${added.err}`)

  const baseSha = git(['rev-parse', '--short', 'HEAD'], worktreePath).out
  const envSource = createEnvFile(mainRoot, worktreePath, Boolean(options['copy-env']))

  const state = {
    name,
    branch,
    base,
    baseSha,
    slot,
    ports,
    project: `runback-wt-${name}`,
  }

  writeFileSync(join(worktreePath, OVERRIDE_FILE), renderComposeOverride(ports))
  writeFileSync(join(worktreePath, STATE_FILE), JSON.stringify(state, null, 2) + '\n')

  // The state file now records the slot, so the worktree itself holds the claim from here on.
  finished = true

  let started = false

  if (options.up) {
    startStack(worktreePath, state)
    started = true
  }

  finished = true
  printSummary(state, worktreePath, envSource, started)
}

function requireWorktree(options) {
  const name = requireName(options)
  const mainRoot = findMainRoot()
  const worktreePath = join(mainRoot, WORKTREES_DIR, name)
  const state = readState(worktreePath)

  if (!existsSync(worktreePath)) fail(`no worktree at ${worktreePath}.`)

  return { name, mainRoot, worktreePath, state }
}

function requireStackState(name, state) {
  if (!state) fail(`${name} has no ${STATE_FILE}; it was not created by wt:new.`)
}

function startStack(worktreePath, state) {
  if (!existsSync(join(worktreePath, ENV_FILE))) {
    const example = join(worktreePath, ENV_EXAMPLE_FILE)

    if (!existsSync(example)) fail(`${worktreePath} has no ${ENV_FILE} and no ${ENV_EXAMPLE_FILE}.`)

    copyFileSync(example, join(worktreePath, ENV_FILE))
    console.log(`wt: created ${ENV_FILE} from ${ENV_EXAMPLE_FILE} (placeholder values)`)
  }
  if (!isDockerAvailable()) fail('Docker is not running.')

  const result = runCompose(worktreePath, state.project, ['up', '--build', '-d', '--wait'])

  if (result.status !== 0) fail(`docker compose up failed for ${state.project}.`)
}

function startCommand(options) {
  const { worktreePath, state, name } = requireWorktree(options)

  requireStackState(name, state)
  startStack(worktreePath, state)
  console.log(`wt: ${state.project} is up: ${webUrl(state)}`)
}

function stopCommand(options) {
  const { worktreePath, state, name } = requireWorktree(options)

  requireStackState(name, state)
  if (!isDockerAvailable()) fail('Docker is not running.')

  // No --volumes: the worktree keeps its database for the next wt:up.
  const result = runCompose(worktreePath, state.project, ['down', '--remove-orphans'])

  if (result.status !== 0) fail(`docker compose down failed for ${state.project}.`)
  console.log(`wt: ${state.project} stopped (volumes kept).`)
}

function removeCommand(options) {
  const { mainRoot, worktreePath, state, name } = requireWorktree(options)
  const branch = state?.branch || git(['branch', '--show-current'], worktreePath).out
  const dirty = git(['status', '--porcelain'], worktreePath).out.length > 0

  // Checked first so a refusal leaves the stack and the database untouched.
  if (dirty && !options.force) {
    fail(`${worktreePath} has uncommitted changes. Commit them, or pass --force to discard them.`)
  }

  // Aborts when the stack cannot be removed, so no volumes are orphaned by removing the worktree.
  if (state?.project) removeStack(worktreePath, state.project)

  const removeArguments = ['worktree', 'remove', ...(options.force ? ['--force'] : []), worktreePath]
  const removed = git(removeArguments, mainRoot)

  if (!removed.ok) fail(`git worktree remove failed: ${removed.err}`)
  console.log(`wt: removed worktree ${name}`)
  releaseSlot(mainRoot, state?.slot)

  if (options['delete-branch'] && branch) deleteBranchIfMerged(mainRoot, branch, options.into)
}

/** Only this worktree's Compose project: never another project or the default stack. */
function removeStack(worktreePath, project) {
  if (!isDockerAvailable()) {
    fail(`Docker is not running, so ${project} cannot be removed. Start Docker and run wt:rm again.`)
  }

  const downArguments = ['down', '--volumes', '--remove-orphans', '--rmi', 'local']
  const withFiles = run('docker', composeArguments(worktreePath, project, downArguments), { cwd: worktreePath })

  if (withFiles.ok) {
    console.log(`wt: removed stack, volumes and built images of ${project}`)
    return
  }

  // The files can be unusable (missing or outdated .env, a new required variable); the project
  // name alone is enough for Compose to find the containers and volumes by their labels.
  const byName = run('docker', ['compose', '-p', project, ...downArguments], { cwd: tmpdir() })

  if (!byName.ok) {
    fail(`could not remove ${project}: ${byName.err || withFiles.err}\nThe worktree was kept.`)
  }

  console.log(`wt: removed stack, volumes and built images of ${project} (by project name)`)
}

function deleteBranchIfMerged(mainRoot, branch, into = 'origin/dev') {
  if (into.startsWith('origin/') && !git(['fetch', 'origin'], mainRoot).ok) {
    warn(`git fetch origin failed; the merge check uses the local ${into}.`)
  }

  // Squash-merged branches are not ancestors, so they are kept (the safe default).
  const merged = git(['merge-base', '--is-ancestor', branch, into], mainRoot).ok

  if (!merged) {
    console.log(`wt: kept branch ${branch}: not merged into ${into}.`)
    return
  }

  // -D is safe here: the ancestor check above is the merge test (-d only checks HEAD).
  const deleted = git(['branch', '-D', branch], mainRoot)

  console.log(deleted.ok ? `wt: deleted branch ${branch}` : `wt: could not delete ${branch}: ${deleted.err}`)
}

function listCommand() {
  const mainRoot = findMainRoot()
  const running = isDockerAvailable() ? runningComposeProjects() : new Set()

  for (const worktree of listWorktrees(mainRoot)) {
    const { state } = worktree
    const inside = worktree.path.startsWith(mainRoot + '/')
    const location = inside ? worktree.path.slice(mainRoot.length + 1) : worktree.path

    if (!state) {
      console.log(`${location}  [${worktree.branch}]  no stack (not made by wt:new)`)
      continue
    }

    const status = running.has(state.project) ? 'running' : 'stopped'

    console.log(
      `${location}  [${worktree.branch}]  slot ${state.slot}  ${webUrl(state)}  api ${state.ports.api}  ${state.project} ${status}`,
    )
  }
}

const [command, ...rest] = process.argv.slice(2)
const options = parseArguments(rest)

if (!command || command === 'help' || command === '--help' || options.help) {
  console.log(HELP)
} else if (command === 'new') {
  await createWorktree(options)
} else if (command === 'up') {
  startCommand(options)
} else if (command === 'down') {
  stopCommand(options)
} else if (command === 'rm') {
  removeCommand(options)
} else if (command === 'list') {
  listCommand()
} else {
  fail(`unknown command "${command}".\n\n${HELP}`)
}
