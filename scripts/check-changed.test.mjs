// Tests for the blast-radius checks: `node --test scripts/check-changed.test.mjs`.

import assert from 'node:assert/strict'
import { spawnSync } from 'node:child_process'
import { chmodSync, mkdirSync, mkdtempSync, rmSync, writeFileSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { delimiter, dirname, join } from 'node:path'
import { test } from 'node:test'
import { fileURLToPath } from 'node:url'

const script = fileURLToPath(new URL('./check-changed.mjs', import.meta.url))

// Stands in for Docker: every command passes, except pytest, which ends as the test asks. With
// FAKE_EXPECT_LOCK it also fails when the build lock is free during a build or held at another time.
const FAKE_DOCKER = `#!/usr/bin/env node
const { spawnSync } = require('node:child_process')
const { writeFileSync } = require('node:fs')

const args = process.argv.slice(2)
const idFile = args[args.indexOf('--iidfile') + 1]

if (process.env.FAKE_EXPECT_LOCK) {
  const isLocked = spawnSync('flock', ['-n', process.env.FAKE_EXPECT_LOCK, 'true']).status !== 0

  if (isLocked !== (args[0] === 'build')) process.exit(1)
}
if (args[0] === 'build') writeFileSync(idFile, 'sha256:synthetic')
if (args.includes('pytest') && args.includes('-q') && args.some((item) => item.startsWith('tests/test_new'))) {
  console.log(process.env.FAKE_PYTEST_OUTPUT)
  process.exit(Number(process.env.FAKE_PYTEST_STATUS))
}
`

/** Runs the checks in a throwaway repo where only `files` (path to content) were added. */
function runWithNewFiles(files, environment, options) {
  const directory = mkdtempSync(join(tmpdir(), 'check-changed-'))
  const git = (...args) => {
    const result = spawnSync('git', ['-c', 'user.name=Test', '-c', 'user.email=test@example.test', ...args], {
      cwd: directory,
      encoding: 'utf8',
    })
    assert.equal(result.status, 0, result.stderr)
  }
  const write = (file, content) => {
    mkdirSync(dirname(join(directory, file)), { recursive: true })
    writeFileSync(join(directory, file), content)
  }

  try {
    git('init', '--quiet')
    write('.gitignore', 'bin/\n')
    write('.env.example', '')

    for (const [file, content] of Object.entries(files.existing ?? {})) write(file, content)

    git('add', '.')
    git('commit', '--quiet', '-m', 'base')

    write('bin/docker', FAKE_DOCKER)
    chmodSync(join(directory, 'bin/docker'), 0o755)

    for (const [file, content] of Object.entries(files.added)) write(file, content)

    return spawnSync(process.execPath, [script, '--base', 'HEAD', ...options], {
      cwd: directory,
      encoding: 'utf8',
      env: {
        ...process.env,
        RUNBACK_BUILD_LOCK: '',
        PATH: join(directory, 'bin') + delimiter + process.env.PATH,
        ...environment,
      },
    })
  } finally {
    rmSync(directory, { recursive: true, force: true })
  }
}

/** One new backend test file, for which pytest ends as given. */
function runWithNewTest({ status, output }, ...options) {
  const files = { added: { 'services/backend/tests/test_new.py': '' } }

  return runWithNewFiles(files, { FAKE_PYTEST_STATUS: String(status), FAKE_PYTEST_OUTPUT: output }, options)
}

const pytestLine = (result) => result.stdout.split('\n').find((line) => /^ {2}\S+ +\S+ +pytest \(/.test(line)) ?? ''

const ALL_DESELECTED = { status: 5, output: '7 deselected in 0.42s' }

test('a file with postgres tests only is nothing to run without --postgres', () => {
  const result = runWithNewTest(ALL_DESELECTED)

  assert.equal(result.status, 0, result.stdout)
  assert.match(pytestLine(result), /skipped .*nothing to run/)
})

test('a file with postgres tests only is covered by the postgres step', () => {
  const result = runWithNewTest(ALL_DESELECTED, '--postgres')

  assert.equal(result.status, 0, result.stdout)
  assert.match(pytestLine(result), /skipped .*covered by the postgres step/)
})

test('a failing test still fails the check', () => {
  const result = runWithNewTest({ status: 1, output: '1 failed, 7 deselected in 0.42s' })

  assert.equal(result.status, 1)
  assert.match(pytestLine(result), /FAIL/)
})

test('a file without any test still fails the check', () => {
  const result = runWithNewTest({ status: 5, output: 'no tests ran in 0.01s' })

  assert.equal(result.status, 1)
  assert.match(pytestLine(result), /FAIL/)
})

test('a file name that every feature has selects the tests of its own feature only', () => {
  const files = {
    existing: {
      'services/backend/tests/games/test_games_rules.py': '',
      'services/backend/tests/jobs/test_jobs_leases.py': '',
    },
    added: { 'services/backend/src/runback/games/jobs.py': '' },
  }

  const result = runWithNewFiles(files, {}, ['--dry-run'])
  const pytestCommand = result.stdout.split('\n').find((line) => line.includes(' pytest -q ')) ?? ''

  assert.match(pytestCommand, /test_games_rules\.py/)
  assert.doesNotMatch(pytestCommand, /test_jobs_leases\.py/)
})

test('changed models select the test that compares them with the migrations', () => {
  const files = {
    existing: { 'services/backend/tests/migrations/test_migrations_schema.py': '' },
    added: { 'services/backend/src/runback/library/models.py': '' },
  }

  const result = runWithNewFiles(files, {}, ['--dry-run', '--postgres'])

  assert.match(result.stdout, / pytest -q -m postgres .*test_migrations_schema\.py/)
})

test('the build lock is held during image builds only', () => {
  const directory = mkdtempSync(join(tmpdir(), 'build-lock-'))
  const lock = join(directory, 'lock')

  try {
    const files = { added: { 'services/backend/tests/test_other.py': '' } }
    const result = runWithNewFiles(files, { RUNBACK_BUILD_LOCK: lock, FAKE_EXPECT_LOCK: lock }, [])

    assert.equal(result.status, 0, result.stdout)
  } finally {
    rmSync(directory, { recursive: true, force: true })
  }
})
