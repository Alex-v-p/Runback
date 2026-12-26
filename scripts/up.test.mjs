// `scripts/up` and `up-dev` against a stand-in for docker: what they refuse and which files they pass.

import { spawnSync } from 'node:child_process'
import { chmodSync, cpSync, mkdirSync, mkdtempSync, rmSync, writeFileSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { join, resolve } from 'node:path'
import { after, test } from 'node:test'
import assert from 'node:assert/strict'

const scripts = resolve(import.meta.dirname)
const root = mkdtempSync(join(tmpdir(), 'runback-up-'))

for (const name of ['up', 'up-dev', 'sources-setting.sh']) cpSync(join(scripts, name), join(root, 'scripts', name))

mkdirSync(join(root, 'bin'))
mkdirSync(join(root, 'recordings'))
writeFileSync(join(root, 'bin', 'docker'), '#!/bin/sh\necho "docker $*"\n')
chmodSync(join(root, 'bin', 'docker'), 0o755)

after(() => rmSync(root, { recursive: true, force: true }))

/** Runs one script with this .env, and without the settings of the developer's own shell. */
function start(script, envLines, shell = {}) {
  writeFileSync(join(root, '.env'), envLines.join('\n'))

  return spawnSync(join(root, 'scripts', script), {
    encoding: 'utf8',
    env: { PATH: `${join(root, 'bin')}:${process.env.PATH}`, HOME: root, ...shell },
  })
}

for (const script of ['up', 'up-dev']) {
  test(`${script} refuses real mode without a folder`, () => {
    for (const line of [[], ['RUNBACK_SOURCES_PATH='], ['RUNBACK_SOURCES_PATH=""'], ['RUNBACK_SOURCES_PATH= # later']]) {
      const result = start(script, ['RUNBACK_MODE=real', ...line])

      assert.equal(result.status, 1)
      assert.match(result.stderr, /RUNBACK_SOURCES_PATH is empty/)
      assert.equal(result.stdout, '')
    }
  })

  test(`${script} refuses real mode with a folder that is not there, without naming it`, () => {
    const result = start(script, ['RUNBACK_MODE=real', `RUNBACK_SOURCES_PATH=${join(root, 'gone')}`])

    assert.equal(result.status, 1)
    assert.match(result.stderr, /does not exist/)
    assert.ok(!result.stderr.includes(root))
    assert.equal(result.stdout, '')
  })

  test(`${script} starts real mode with a folder`, () => {
    for (const folder of [join(root, 'recordings'), `"${join(root, 'recordings')}"`, './recordings', '~/recordings']) {
      const result = start(script, ['RUNBACK_MODE=real', `RUNBACK_SOURCES_PATH=${folder}  # the NAS`])

      assert.equal(result.status, 0, result.stderr)
      assert.match(result.stdout, /compose\.real\.yaml/)
    }
  })

  test(`${script} starts the demo without a folder`, () => {
    const result = start(script, ['RUNBACK_MODE=demo', '#RUNBACK_SOURCES_PATH=/path/to/recordings'])

    assert.equal(result.status, 0, result.stderr)
    assert.doesNotMatch(result.stdout, /compose\.real\.yaml/)
  })
}

test("the shell's own setting wins over .env, as in Compose", () => {
  const result = start('up', ['RUNBACK_MODE=demo'], { RUNBACK_MODE: 'real' })

  assert.equal(result.status, 1)
})
