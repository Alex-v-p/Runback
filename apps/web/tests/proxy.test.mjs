// The development proxy: `node --test tests/*.test.mjs`.

import assert from 'node:assert/strict';
import { mkdtempSync, rmSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { test } from 'node:test';

import { createLogger, createServer } from 'vite';

import proxyConfiguration from '../proxy.conf.mjs';

test('an API that does not answer is logged without the query string', async () => {
  const root = mkdtempSync(join(tmpdir(), 'proxy-test-'));
  const logged = [];
  const customLogger = createLogger('info');

  customLogger.error = (message) => logged.push(message);

  // Port 1 refuses connections at once.
  const proxy = { '/api': { ...proxyConfiguration['/api'], target: 'http://127.0.0.1:1' } };
  const server = await createServer({
    root,
    configFile: false,
    customLogger,
    server: { host: '127.0.0.1', port: 0, ws: false, proxy },
  });

  try {
    await server.listen();

    const { port } = server.httpServer.address();
    const response = await fetch(`http://127.0.0.1:${port}/api/search?q=private-words`);

    assert.equal(response.status, 500);
    assert.match(logged.join('\n'), /\/api\/search/);
    assert.doesNotMatch(logged.join('\n'), /private-words/);
  } finally {
    await server.close();
    rmSync(root, { recursive: true, force: true });
  }
});
