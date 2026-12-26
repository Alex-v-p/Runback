// Blast-radius checks: runs only the checks for the areas you touched, with the same commands
// and the same development-target tooling images as .github/workflows/ci.yml, but scoped to
// the changed files. The full suite stays in CI.
//
// Usage: npm run check:changed -- [--base <ref>] [--dry-run] [--build] [--postgres] [--verbose]
//   --base <ref>  compare against <ref> (or env CHECK_BASE); default: merge-base of origin/dev and HEAD
//   --dry-run     print the plan, run nothing
//   --build       web: also run `npm run check` (prettier on everything, API check, ng build)
//   --postgres    also run the PostgreSQL-backed tests that apply, in a disposable Compose
//                 project (runback-check-<random>), removed with `down --volumes` afterwards
//   --verbose     show the output of passing steps too (failures always show their output)
//
// With RUNBACK_BUILD_LOCK=<file>, each image build waits for that lock (flock), so parallel checks
// do not build at the same time. Do not hold the lock yourself around this script.
//
// Test selection rules (never the full suite of a service or of the web app):
//   web      *.spec.ts changed, or a <stem>.spec.ts next to a changed <stem>.ts -> ng test --include;
//            tests/*.test.mjs changed -> node --test on exactly those files.
//   backend  changed tests/**/test_*.py, plus tests named after a changed src module or after its
//            feature package (test_<module>*.py, test_<feature>*.py). A changed models.py also
//            selects the migration tests, which compare the models with the schema. Nothing matches -> the pytest
//            step is skipped, said so. Files that hold PostgreSQL tests only are skipped too:
//            --postgres runs them.
import { spawnSync } from 'node:child_process'
import { existsSync, mkdtempSync, readFileSync, readdirSync, rmSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { basename, dirname, join } from 'node:path'

const BACKEND_DIR = 'services/backend'
const BACKEND_IMAGE = 'runback-backend-check'
const BACKEND_DOCKERFILE = `${BACKEND_DIR}/Dockerfile`
const OPENAPI_FILE = `${BACKEND_DIR}/openapi/runback-v1.json`
// File names that most feature packages have: only the package name says which tests belong to them.
const GENERIC_MODULES = new Set(['__init__', 'contracts', 'jobs', 'main', 'models', 'schemas', 'routes', 'service'])
// Shared modules that decide what the tables look like, next to every feature's models.py.
const SCHEMA_MODULES = new Set(['src/runback/core/db.py', 'src/runback/core/enums.py'])
const WEB_PRETTIER_PATTERN = /\.(ts|html|scss|css|json|md|mjs|js|ya?ml)$/
const WEB_PRETTIER_SKIP = /(^|\/)package-lock\.json$/

const options = parseArguments(process.argv.slice(2))
const results = []
// Image id per tooling tag. Steps run by id, so a parallel check:changed in another worktree
// that re-tags runback-*-check between our build and our run cannot swap the image under us.
const imageIds = new Map()
let dockerChecked = null
const repoRoot = git(['rev-parse', '--show-toplevel']).trim()

process.chdir(repoRoot)

function parseArguments(argv) {
  const parsed = { base: process.env.CHECK_BASE || '' }

  for (let index = 0; index < argv.length; index++) {
    const argument = argv[index]

    if (argument === '--base') parsed.base = argv[++index]
    else if (argument.startsWith('--base=')) parsed.base = argument.slice('--base='.length)
    else if (['--dry-run', '--build', '--postgres', '--verbose'].includes(argument)) {
      parsed[argument.slice(2).replace('-r', 'R')] = true
    } else {
      console.error(`check-changed: unknown argument ${argument}`)
      process.exit(2)
    }
  }

  return parsed
}

function git(args) {
  const result = spawnSync('git', args, { encoding: 'utf8' })

  return result.status === 0 ? result.stdout : ''
}

function lines(text) {
  return text
    .split('\n')
    .map((line) => line.trim())
    .filter(Boolean)
}

// ---------------------------------------------------------------- changed files

function findBase() {
  if (options.base) return options.base

  const mergeBase = lines(git(['merge-base', 'origin/dev', 'HEAD']))[0]

  if (mergeBase) return mergeBase

  console.warn('check-changed: origin/dev not found; comparing against HEAD only.')
  return 'HEAD'
}

/** Committed since the base, staged, unstaged and untracked (not ignored). Includes deletions. */
function collectChangedFiles(base) {
  const changed = new Set([
    ...lines(git(['diff', '--name-only', `${base}...HEAD`])),
    ...lines(git(['diff', '--name-only', 'HEAD'])),
    ...lines(git(['ls-files', '--others', '--exclude-standard'])),
  ])

  // Local worktree files are never part of a change, even where .gitignore is older.
  return [...changed].filter((file) => !['.worktree.json', 'compose.worktree.yaml'].includes(file)).sort()
}

// ---------------------------------------------------------------- running steps

function recordResult(area, check, status, startedAt, note = '') {
  results.push({ area, check, status, seconds: (Date.now() - startedAt) / 1000, note })
}

/**
 * Runs one command; output is shown only on failure (or with --verbose).
 *
 * `skipReason` may look at a failed command's exit status and output and say why there was nothing
 * to run; the step is then skipped instead of failed.
 */
function runStep(area, check, command, args, { skipReason, ...runOptions } = {}) {
  console.log(`> [${area}] ${check}`)

  if (options.dryRun) {
    console.log(`    ${[command, ...args].join(' ')}`)
    recordResult(area, check, 'planned', Date.now())
    return true
  }

  const startedAt = Date.now()
  const needsDaemon = [command, ...args].includes('docker') && !args.includes('config')

  if (needsDaemon && !isDockerRunning()) {
    console.log('  Docker is not running.')
    recordResult(area, check, 'FAIL', startedAt, 'Docker is not running')
    return false
  }

  const result = spawnSync(command, args, { encoding: 'utf8', maxBuffer: 64 * 1024 * 1024, ...runOptions })
  const output = `${result.stdout ?? ''}${result.stderr ?? ''}`.trimEnd()
  const ok = result.status === 0
  const reasonToSkip = ok ? null : skipReason?.(result.status, output)

  if (reasonToSkip) {
    skipStep(area, check, reasonToSkip)
    return true
  }

  if (!ok || options.verbose) console.log(output.split('\n').slice(-60).join('\n'))

  recordResult(area, check, ok ? 'pass' : 'FAIL', startedAt)
  return ok
}

function skipStep(area, check, reason) {
  console.log(`> [${area}] ${check}: skipped (${reason})`)
  recordResult(area, check, 'skipped', Date.now(), reason)
}

function buildImage(area, tag, dockerfile) {
  if (imageIds.has(tag)) return true

  const idDirectory = mkdtempSync(join(tmpdir(), 'check-image-'))
  const idFile = join(idDirectory, 'iid')

  // The CI tag is still applied (handy for manual docker run), but only the id is used below.
  const build = ['docker', 'build', '--target', 'development', '--iidfile', idFile, '-t', tag, '-f', dockerfile, '.']
  const lock = process.env.RUNBACK_BUILD_LOCK
  const [command, ...args] = lock ? ['flock', lock, ...build] : build
  const ok = runStep(area, `build ${tag}`, command, args)

  if (ok && !options.dryRun) imageIds.set(tag, readFileSync(idFile, 'utf8').trim())
  if (ok && options.dryRun) imageIds.set(tag, tag)

  rmSync(idDirectory, { recursive: true, force: true })
  return ok
}

function dockerRun(image, extraArguments, command) {
  return ['run', '--rm', ...extraArguments, imageIds.get(image) ?? image, ...command]
}

/** Docker is only needed by some steps, so it is checked when the first one wants it. */
function isDockerRunning() {
  if (dockerChecked === null) {
    dockerChecked = spawnSync('docker', ['info'], { stdio: 'ignore' }).status === 0
  }

  return dockerChecked
}

// ---------------------------------------------------------------- area helpers

const underPrefix = (files, prefix) => files.filter((file) => file.startsWith(prefix))
const relativeTo = (files, prefix) => files.map((file) => file.slice(prefix.length))
const isPython = (file) => file.endsWith('.py')
const exists = (file) => existsSync(file)

/** ng test needs spec paths relative to apps/web. */
function selectWebSpecs(existingWebFiles) {
  const specs = new Set()

  for (const file of existingWebFiles) {
    if (file.endsWith('.spec.ts')) {
      specs.add(file)
    } else if (file.endsWith('.ts')) {
      const sibling = file.replace(/\.ts$/, '.spec.ts')
      if (exists(join('apps/web', sibling))) specs.add(sibling)
    }
  }

  return [...specs]
}

/** Backend test files: changed ones plus those named after a changed module or its feature package. */
function selectBackendTests(existingFiles) {
  const testsDir = join(BACKEND_DIR, 'tests')
  const allTests = exists(testsDir)
    ? readdirSync(testsDir, { recursive: true }).filter((name) => /^test_.*\.py$/.test(basename(name)))
    : []
  const selected = new Set()
  const selectNamedAfter = (stem) => {
    for (const test of allTests) {
      const name = basename(test, '.py')
      if (name === `test_${stem}` || name.startsWith(`test_${stem}_`)) selected.add(test)
    }
  }

  for (const file of existingFiles) {
    const relative = file.slice(BACKEND_DIR.length + 1)

    if (!isPython(file) || !file.startsWith(`${BACKEND_DIR}/`)) continue

    const stem = basename(file, '.py')

    if (relative.startsWith('tests/')) {
      if (stem.startsWith('test_')) selected.add(relative.slice('tests/'.length))
    } else if (relative.startsWith('migrations/')) {
      selectNamedAfter('migrations')
    } else if (relative.startsWith('src/runback/')) {
      const parts = relative.split('/')

      if (!GENERIC_MODULES.has(stem)) selectNamedAfter(stem)
      if (parts.length > 3) selectNamedAfter(parts[2])
      // Models that differ from the migrations: only the migration tests notice.
      if (stem === 'models' || SCHEMA_MODULES.has(relative)) selectNamedAfter('migrations')
    }
  }

  return [...selected].sort().map((name) => `tests/${name}`)
}

// ---------------------------------------------------------------- web

function checkWeb(changed, existing) {
  const area = 'web'
  const image = 'runback-web-check'
  const webFiles = underPrefix(existing, 'apps/web/')
  const touchesOpenApi = changed.includes(OPENAPI_FILE)

  if (!changed.some((file) => file.startsWith('apps/web/')) && !touchesOpenApi) return
  if (!buildImage(area, image, 'apps/web/Dockerfile')) return

  const relative = relativeTo(webFiles, 'apps/web/')
  const prettierFiles = relative.filter((file) => WEB_PRETTIER_PATTERN.test(file) && !WEB_PRETTIER_SKIP.test(file))
  const touchesApiCode =
    touchesOpenApi || relative.some((file) => /^(scripts\/api-types\.mjs|src\/app\/core\/api\/)/.test(file))
  const legacyTests = relative.filter((file) => /^tests\/.*\.test\.mjs$/.test(file))
  const specs = selectWebSpecs(relative)

  if (prettierFiles.length) {
    runStep(area, 'prettier --check', 'docker', dockerRun(image, [], ['npx', 'prettier', '--check', ...prettierFiles]))
  }
  if (touchesApiCode) {
    runStep(area, 'api:check', 'docker', dockerRun(image, [], ['npm', 'run', 'api:check']))
  }
  if (legacyTests.length) {
    const nodeTest = ['node', '--disable-warning=ExperimentalWarning', '--experimental-strip-types', '--test']
    runStep(area, 'node tests', 'docker', dockerRun(image, [], [...nodeTest, ...legacyTests]))
  }
  if (specs.length) {
    const includes = specs.flatMap((spec) => ['--include', spec])
    runStep(area, 'ng test (changed specs)', 'docker', dockerRun(image, [], ['npx', 'ng', 'test', '--no-watch', '--no-progress', ...includes]))
  } else if (!legacyTests.length) {
    skipStep(area, 'unit tests', 'no spec or tests/*.test.mjs changed or next to a changed file')
  }
  if (options.build) {
    runStep(area, 'npm run check (prettier, api:check, ng build)', 'docker', dockerRun(image, [], ['npm', 'run', 'check']))
  }
}

// ---------------------------------------------------------------- backend

const PYTEST_NO_TESTS_RAN = 5

/** pytest exits with 5 when the marker leaves nothing of the selected files to run. */
function nothingToRun(reason) {
  return (status, output) =>
    status === PYTEST_NO_TESTS_RAN && /\b[1-9]\d* deselected\b/.test(output) ? reason : null
}

function checkBackend(changed, existing) {
  const area = 'backend'

  if (!changed.some((file) => file.startsWith(`${BACKEND_DIR}/`))) return
  if (!buildImage(area, BACKEND_IMAGE, BACKEND_DOCKERFILE)) return

  const pythonFiles = relativeTo(underPrefix(existing, `${BACKEND_DIR}/`).filter(isPython), `${BACKEND_DIR}/`)

  if (pythonFiles.length) {
    runStep(area, 'ruff format --check', 'docker', dockerRun(BACKEND_IMAGE, [], ['ruff', 'format', '--check', ...pythonFiles]))
    runStep(area, 'ruff check', 'docker', dockerRun(BACKEND_IMAGE, [], ['ruff', 'check', ...pythonFiles]))
  }

  runStep(area, 'mypy src tests', 'docker', dockerRun(BACKEND_IMAGE, [], ['mypy', 'src', 'tests']))

  const tests = selectBackendTests(existing)

  if (tests.length) {
    const reason = options.postgres
      ? 'PostgreSQL tests only: covered by the postgres step'
      : 'nothing to run: PostgreSQL tests only, add --postgres to run them'

    runStep(area, `pytest (${tests.length} file${tests.length === 1 ? '' : 's'})`, 'docker', dockerRun(BACKEND_IMAGE, [], ['pytest', '-q', '-m', 'not postgres', ...tests]), {
      skipReason: nothingToRun(reason),
    })
  } else {
    skipStep(area, 'pytest', 'no changed test and no test named after a changed module or feature')
  }

  if (changed.some((file) => file.startsWith(`${BACKEND_DIR}/migrations/`))) checkSingleAlembicHead(area)

  checkOpenApi(area, changed)
}

function checkOpenApi(area, changed) {
  const relevant = changed.some(
    (file) => file === OPENAPI_FILE || (file.startsWith(`${BACKEND_DIR}/src/`) && isPython(file)),
  )

  if (!relevant || !exists(OPENAPI_FILE)) return

  // The generator prints to stdout with `-`, so the committed file is never overwritten.
  const generate = dockerRun(BACKEND_IMAGE, [], ['python', 'scripts/generate_openapi.py', '-'])

  if (options.dryRun) {
    runStep(area, 'generate OpenAPI and compare with the committed file', 'docker', generate)
    return
  }

  const startedAt = Date.now()
  const result = spawnSync('docker', generate, { encoding: 'utf8', maxBuffer: 64 * 1024 * 1024 })
  const matches = result.status === 0 && result.stdout.trimEnd() === readFileSync(OPENAPI_FILE, 'utf8').trimEnd()

  console.log(`> [${area}] OpenAPI matches committed file`)
  if (result.status !== 0) console.log((result.stderr ?? '').trimEnd().split('\n').slice(-60).join('\n'))

  recordResult(area, 'OpenAPI matches committed file', matches ? 'pass' : 'FAIL', startedAt, matches ? '' : 'regenerate it with scripts/generate_openapi.py')
}

function checkSingleAlembicHead(area) {
  const command = dockerRun(BACKEND_IMAGE, [], ['alembic', 'heads'])

  if (options.dryRun) {
    runStep(area, 'alembic heads (exactly one head)', 'docker', command)
    return
  }

  const startedAt = Date.now()
  const result = spawnSync('docker', command, { encoding: 'utf8' })
  const heads = lines(`${result.stdout ?? ''}`).filter((line) => line.includes('(head)'))
  const ok = result.status === 0 && heads.length === 1

  console.log(`> [${area}] alembic heads`)
  if (!ok) console.log(`${result.stdout ?? ''}${result.stderr ?? ''}`.trim() || 'no output')

  recordResult(area, 'alembic heads (exactly one head)', ok ? 'pass' : 'FAIL', startedAt, ok ? '' : `${heads.length} heads`)
}

// ---------------------------------------------------------------- compose, hooks, scripts

function checkCompose(changed) {
  const touched = changed.some((file) => /^compose[^/]*\.ya?ml$/.test(file) || file === '.env.example')

  if (touched) {
    const area = 'compose'
    const envFile = ['--env-file', '.env.example']
    const variants = [
      [],
      ['-f', 'compose.yaml', '-f', 'compose.dev.yaml'],
      ['-f', 'compose.yaml', '-f', 'compose.real.yaml'],
    ]
    // compose.real.yaml refuses to work without a folder; `config` does not look for it.
    const env = { ...process.env, RUNBACK_SOURCES_PATH: '/synthetic/recordings' }

    for (const files of variants) {
      runStep(area, `config ${files.filter((part) => part !== '-f').join(' + ') || 'default'}`, 'docker', ['compose', ...envFile, ...files, 'config', '--quiet'], { env })
    }
  }
}

function checkHooksAndScripts(changed, existing) {
  const hookTests = exists('.claude/hooks') ? readdirSync('.claude/hooks').filter((name) => name.endsWith('.test.mjs')) : []

  if (changed.some((file) => file.startsWith('.claude/hooks/')) && hookTests.length) {
    runStep('hooks', 'node --test .claude/hooks', 'node', ['--test', ...hookTests.map((name) => `.claude/hooks/${name}`)])
  }

  const scripts = existing.filter((file) => /^scripts\/[^/]+\.mjs$/.test(file))

  for (const script of scripts) runStep('scripts', `node --check ${script}`, 'node', ['--check', script])

  if (scripts.some((script) => script.startsWith('scripts/check-changed.'))) {
    runStep('scripts', 'node --test scripts/check-changed.test.mjs', 'node', ['--test', 'scripts/check-changed.test.mjs'])
  }

  if (existing.some((file) => /^scripts\/(up|up-dev|up\.test\.mjs|sources-setting\.sh)$/.test(file))) {
    runStep('scripts', 'node --test scripts/up.test.mjs', 'node', ['--test', 'scripts/up.test.mjs'])
  }
}

// ---------------------------------------------------------------- PostgreSQL (opt-in)

function readEnvExample() {
  const values = {}

  for (const line of readFileSync('.env.example', 'utf8').split('\n')) {
    const match = line.match(/^([A-Za-z_][A-Za-z0-9_]*)=(.*)$/)
    if (match) values[match[1]] = match[2]
  }

  return values
}

/** A disposable database of its own, removed afterwards, for the selected `postgres` tests. */
function checkPostgres(changed, existing) {
  const area = 'postgres'
  const tests = selectBackendTests(existing)

  if (!changed.some((file) => file.startsWith(`${BACKEND_DIR}/`)) || !tests.length) {
    skipStep(area, 'PostgreSQL tests', 'no backend test selected')
    return
  }
  if (!buildImage(area, BACKEND_IMAGE, BACKEND_DOCKERFILE)) return

  const project = `runback-check-${Math.random().toString(36).slice(2, 8)}`
  const compose = ['compose', '-p', project, '--env-file', '.env.example', '-f', 'compose.yaml']
  const password = options.dryRun ? '<example>' : readEnvExample().POSTGRES_PASSWORD
  const databaseUrl = `postgresql+psycopg://runback:${password}@postgres:5432/runback`

  try {
    if (!runStep(area, `start postgres (${project})`, 'docker', [...compose, 'up', '-d', '--wait', 'postgres'])) return

    const arguments_ = ['--network', `${project}_default`, '--env', `RUNBACK_TEST_DATABASE_URL=${databaseUrl}`]

    runStep(area, 'pytest -m postgres', 'docker', dockerRun(BACKEND_IMAGE, arguments_, ['pytest', '-q', '-m', 'postgres', ...tests]), {
      skipReason: nothingToRun('no PostgreSQL tests in the selected files'),
    })
  } finally {
    if (!options.dryRun) runStep(area, `remove ${project}`, 'docker', [...compose, 'down', '--volumes'])
  }
}

// ---------------------------------------------------------------- main

function printSummary() {
  console.log('\nSummary')

  for (const result of results) {
    const note = result.note ? `  (${result.note})` : ''
    const time = result.status === 'planned' || result.status === 'skipped' ? '' : `  ${result.seconds.toFixed(1)}s`

    console.log(`  ${result.status.padEnd(7)} ${result.area.padEnd(18)} ${result.check}${time}${note}`)
  }

  const failed = results.filter((result) => result.status === 'FAIL').length
  const passed = results.filter((result) => result.status === 'pass').length
  const skipped = results.filter((result) => result.status === 'skipped').length

  console.log(`\n${passed} passed, ${failed} failed, ${skipped} skipped${options.dryRun ? ' (dry run: nothing executed)' : ''}`)

  return failed === 0
}

const base = findBase()
const changed = collectChangedFiles(base)
const existing = changed.filter(exists)

console.log(`Base: ${base}\nChanged files (${changed.length}):\n${changed.map((file) => `  ${file}`).join('\n') || '  none'}\n`)

if (!changed.length) {
  console.log('No changed files. Nothing to check.')
  process.exit(0)
}

checkWeb(changed, existing)

checkBackend(changed, existing)
checkCompose(changed)
checkHooksAndScripts(changed, existing)

if (options.postgres) checkPostgres(changed, existing)

if (!results.length) {
  const docsOnly = changed.every((file) => /\.md$/.test(file) || file.startsWith('docs/'))

  console.log(docsOnly ? 'docs only: nothing to run' : 'No check is mapped to the changed files: nothing to run.')
  process.exit(0)
}

process.exit(printSummary() ? 0 : 1)
