// Tests for the blast-radius checks: `node --test scripts/check-changed.test.mjs`.

import assert from 'node:assert/strict'
import { spawnSync } from 'node:child_process'
import { chmodSync, mkdirSync, mkdtempSync, rmSync, writeFileSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { delimiter, dirname, join } from 'node:path'
import { test } from 'node:test'
import { fileURLToPath } from 'node:url'

const script = fileURLToPath(new URL('./check-changed.mjs', import.meta.url))

// Stands in for Docker: every command passes, except pytest, which ends as the test asks.
const FAKE_DOCKER = `#!/usr/bin/env node
const { writeFileSync } = require('node:fs')

const args = process.argv.slice(2)
const idFile = args[args.indexOf('--iidfile') + 1]

if (args[0] === 'build') writeFileSync(idFile, 'sha256:synthetic')
if (args.includes('pytest') && args.includes('-q') && args.some((item) => item.startsWith('tests/test_new'))) {
  console.log(process.env.FAKE_PYTEST_OUTPUT)
  process.exit(Number(process.env.FAKE_PYTEST_STATUS))
}
`

/** Runs the checks in a throwaway repo where one new backend test file was added. */
function runWithNewTest({ status, output }, ...options) {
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
    git('add', '.')
    git('commit', '--quiet', '-m', 'base')

    write('bin/docker', FAKE_DOCKER)
    chmodSync(join(directory, 'bin/docker'), 0o755)
    write('services/backend/tests/test_new.py', '')

    return spawnSync(process.execPath, [script, '--base', 'HEAD', ...options], {
      cwd: directory,
      encoding: 'utf8',
      env: {
        ...process.env,
        PATH: join(directory, 'bin') + delimiter + process.env.PATH,
        FAKE_PYTEST_STATUS: String(status),
        FAKE_PYTEST_OUTPUT: output,
      },
    })
  } finally {
    rmSync(directory, { recursive: true, force: true })
  }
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
